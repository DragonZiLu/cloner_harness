"""
engine/notifier.py — 提醒系统
==============================
支持多渠道推送: 飞书 Webhook / 邮件 / 企业微信 / Telegram

配置（通过环境变量或 .env）:
  FEISHU_WEBHOOK_URL=    飞书机器人 Webhook
  EMAIL_SMTP_HOST=       SMTP 服务器
  EMAIL_FROM=            发件人
  EMAIL_TO=              收件人
  WECOM_WEBHOOK_URL=     企业微信 Webhook
  TELEGRAM_BOT_TOKEN=    Telegram Bot Token
  TELEGRAM_CHAT_ID=      Telegram Chat ID
"""

import json
import logging
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from pathlib import Path
from typing import Dict, List, Optional

import requests

from core.models import SignalChange

logger = logging.getLogger(__name__)


class Notifier:
    """多渠道通知器"""

    def __init__(self):
        # 飞书
        self.feishu_url = os.getenv("FEISHU_WEBHOOK_URL", "")

        # 邮件
        self.smtp_host = os.getenv("EMAIL_SMTP_HOST", "")
        self.smtp_port = int(os.getenv("EMAIL_SMTP_PORT", "587"))
        self.email_from = os.getenv("EMAIL_FROM", "")
        self.email_to = os.getenv("EMAIL_TO", "")
        self.email_user = os.getenv("EMAIL_USER", "")
        self.email_pass = os.getenv("EMAIL_PASS", "")

        # 企业微信
        self.wecom_url = os.getenv("WECOM_WEBHOOK_URL", "")

        # Telegram
        self.tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

    @property
    def has_any_channel(self) -> bool:
        return any([self.feishu_url, self.smtp_host, self.wecom_url, self.tg_token])

    def notify_weekly(self, week: str, signals: SignalChange,
                      report_path: Optional[Path] = None) -> Dict[str, bool]:
        """
        发送每周信号提醒

        Args:
            week: ISO 周号
            signals: SignalChange 对象
            report_path: 周报 Markdown 路径（可选，邮件可附件）

        Returns:
            {channel: success}
        """
        results = {}
        summary = self._build_summary(week, signals)

        # 飞书
        if self.feishu_url:
            results["feishu"] = self._send_feishu(summary)

        # 邮件
        if self.smtp_host:
            results["email"] = self._send_email(week, summary, report_path)

        # 企业微信
        if self.wecom_url:
            results["wecom"] = self._send_wecom(summary)

        # Telegram
        if self.tg_token and self.tg_chat_id:
            results["telegram"] = self._send_telegram(summary)

        logger.info(f"[Notifier] 通知结果: {results}")
        return results

    def _build_summary(self, week: str, signals: SignalChange) -> str:
        """构建通知摘要 Markdown"""
        if not signals.has_changes:
            return f"## Pabrai Cloner — {week}\n\n本周无显著信号变化。"

        lines = [f"## Pabrai Cloner — {week} 信号变化\n"]

        if signals.new_strong_clone:
            lines.append(f"🔥 **新进隐藏PE=1** ({len(signals.new_strong_clone)}):")
            for item in signals.new_strong_clone:
                lines.append(
                    f"- **{item['symbol']}** {item.get('name', '')} "
                    f"({item.get('prev_score', 0)}→{item.get('score', 0)})"
                )
            lines.append("")

        if signals.signal_upgrade:
            lines.append(f"📈 **信号升级** ({len(signals.signal_upgrade)}):")
            for item in signals.signal_upgrade:
                lines.append(
                    f"- **{item['symbol']}** {item.get('name', '')} "
                    f"{item.get('from', '')} → {item.get('to', '')}"
                )
            lines.append("")

        if signals.signal_downgrade:
            lines.append(f"📉 **信号降级** ({len(signals.signal_downgrade)}):")
            for item in signals.signal_downgrade:
                lines.append(
                    f"- **{item['symbol']}** {item.get('name', '')} "
                    f"{item.get('from', '')} → {item.get('to', '')}"
                )
            lines.append("")

        if signals.score_change_major:
            lines.append(f"⚡ **评分大变动** ({len(signals.score_change_major)}):")
            for item in sorted(signals.score_change_major, key=lambda x: abs(x["delta"]), reverse=True):
                arrow = "+" if item["delta"] > 0 else ""
                lines.append(
                    f"- **{item['symbol']}** {item.get('name', '')} {arrow}{item['delta']}分"
                )
            lines.append("")

        if signals.multi_investor_increase:
            lines.append(f"🤝 **多位大师共同增持** ({len(signals.multi_investor_increase)}):")
            for item in signals.multi_investor_increase:
                investors = ", ".join(item.get("investors", [])[:5])
                lines.append(f"- **{item['symbol']}** — {investors}")
            lines.append("")

        if signals.exits:
            lines.append(f"🚨 **清仓信号** ({len(signals.exits)}):")
            for item in signals.exits[:10]:  # 最多10条
                lines.append(f"- **{item['symbol']}** — {item.get('investor', '')} 清仓")
            lines.append("")

        return "\n".join(lines)

    # ── 飞书 ──────────────────────────────

    def _send_feishu(self, content: str) -> bool:
        """发送飞书消息（富文本）"""
        try:
            payload = {
                "msg_type": "post",
                "content": {
                    "post": {
                        "zh_cn": {
                            "title": "Pabrai Cloner — 本周信号提醒",
                            "content": [[{"tag": "md", "text": content}]],
                        }
                    }
                },
            }
            resp = requests.post(self.feishu_url, json=payload, timeout=10)
            if resp.status_code == 200:
                logger.info("[Notifier] 飞书消息发送成功")
                return True
            else:
                logger.warning(f"[Notifier] 飞书发送失败: {resp.status_code} {resp.text}")
                return False
        except Exception as e:
            logger.error(f"[Notifier] 飞书发送异常: {e}")
            return False

    # ── 企业微信 ──────────────────────────

    def _send_wecom(self, content: str) -> bool:
        """发送企业微信 Markdown 消息"""
        try:
            payload = {
                "msgtype": "markdown",
                "markdown": {"content": content},
            }
            resp = requests.post(self.wecom_url, json=payload, timeout=10)
            if resp.status_code == 200:
                logger.info("[Notifier] 企业微信消息发送成功")
                return True
            else:
                logger.warning(f"[Notifier] 企业微信发送失败: {resp.status_code}")
                return False
        except Exception as e:
            logger.error(f"[Notifier] 企业微信发送异常: {e}")
            return False

    # ── 邮件 ──────────────────────────────

    def _send_email(self, week: str, content: str,
                    report_path: Optional[Path] = None) -> bool:
        """发送邮件（Markdown + 可选附件）"""
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = f"Pabrai Cloner — {week} 周度信号提醒"
            msg["From"] = self.email_from
            msg["To"] = self.email_to

            # HTML 版本（Markdown 转简单 HTML）
            html_content = content.replace("\n", "<br>")
            html_content = html_content.replace("**", "")
            msg.attach(MIMEText(f"<pre>{html_content}</pre>", "html", "utf-8"))

            # 纯文本版
            msg.attach(MIMEText(content, "plain", "utf-8"))

            with smtplib.SMTP(self.smtp_host, self.smtp_port) as server:
                server.starttls()
                if self.email_user:
                    server.login(self.email_user, self.email_pass)
                server.send_message(msg)

            logger.info("[Notifier] 邮件发送成功")
            return True
        except Exception as e:
            logger.error(f"[Notifier] 邮件发送失败: {e}")
            return False

    # ── Telegram ──────────────────────────

    def _send_telegram(self, content: str) -> bool:
        """发送 Telegram 消息"""
        try:
            url = f"https://api.telegram.org/bot{self.tg_token}/sendMessage"
            # 纯文本版（Telegram 不支持完整 Markdown 表格）
            plain = content.replace("**", "*").replace("## ", "")
            payload = {
                "chat_id": self.tg_chat_id,
                "text": plain,
                "parse_mode": "Markdown",
            }
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code == 200:
                logger.info("[Notifier] Telegram 消息发送成功")
                return True
            else:
                logger.warning(f"[Notifier] Telegram 发送失败: {resp.status_code}")
                return False
        except Exception as e:
            logger.error(f"[Notifier] Telegram 发送异常: {e}")
            return False
