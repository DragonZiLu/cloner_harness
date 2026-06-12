"""
engine/signal_detector.py — 变化检测引擎
=========================================
从 Reporter 中独立出来，负责周度对比和信号变化识别。

检测维度:
  1. 信号级别变化（升级/降级/新进强力克隆）
  2. 评分显著变化（±10分）
  3. 多位大师共同增持（3+ 位投资者同时增持同一股票）
  4. 清仓信号（某大师清仓某股票）
  5. 数据置信度变化
"""

import logging
from typing import Dict, List, Optional, Any

from core.models import SignalChange, StockScore
from core.repository import Repository

logger = logging.getLogger(__name__)

SIGNAL_ORDER = ["待机", "困境雷达", "复利机器", "隐藏PE=1"]


class SignalDetector:
    """周度信号变化检测引擎"""

    def __init__(self, repo: Optional[Repository] = None):
        self.repo = repo or Repository()

    def detect(self, week: str, scores: Dict[str, Dict],
               holdings_by_investor: Optional[Dict[str, List]] = None,
               ) -> SignalChange:
        """
        检测本周的信号变化

        Args:
            week: 本周 ISO 周号
            scores: {symbol: score_dict} 本周评分
            holdings_by_investor: {investor: [holding dict]} 本周持仓

        Returns:
            SignalChange 对象
        """
        prev_weeks = self.repo.get_previous_weeks(week, n=1)
        prev_week = prev_weeks[0] if prev_weeks else ""
        result = SignalChange(week=week, prev_week=prev_week)

        if not prev_week:
            logger.info("[SignalDetector] 无历史数据，跳过变化检测")
            return result

        prev_scores = {s["symbol"]: s for s in self.repo.get_scores(prev_week)}

        if not prev_scores:
            logger.info(f"[SignalDetector] 上周 ({prev_week}) 无评分数据")
            return result

        logger.info(f"[SignalDetector] 对比: {week} vs {prev_week} "
                     f"(本周 {len(scores)} 只, 上周 {len(prev_scores)} 只)")

        # 1. 信号级别变化检测
        self._detect_signal_changes(scores, prev_scores, result)

        # 2. 评分显著变化检测
        self._detect_score_changes(scores, prev_scores, result)

        # 3. 多位大师共同增持
        if holdings_by_investor:
            self._detect_multi_increase(holdings_by_investor, result)

        # 4. 清仓检测
        if holdings_by_investor and prev_week:
            self._detect_exits(holdings_by_investor, result)

        # 日志摘要
        self._log_summary(result)

        return result

    def _detect_signal_changes(self, scores: Dict, prev_scores: Dict,
                                result: SignalChange):
        """检测信号级别变化"""
        for symbol, score_data in scores.items():
            curr_signal = score_data.get("signal", "")
            if symbol not in prev_scores:
                continue

            prev_signal = prev_scores[symbol].get("signal", "")
            curr_score = score_data.get("total_score", 0)
            name = score_data.get("name", "")

            # 新进入隐藏PE=1
            if curr_signal == "隐藏PE=1" and prev_signal != "隐藏PE=1":
                result.new_strong_clone.append({
                    "symbol": symbol,
                    "name": name,
                    "score": curr_score,
                    "prev_score": prev_scores[symbol].get("total_score", 0),
                })

            # 信号升级/降级
            if curr_signal != prev_signal:
                curr_idx = SIGNAL_ORDER.index(curr_signal) if curr_signal in SIGNAL_ORDER else 0
                prev_idx = SIGNAL_ORDER.index(prev_signal) if prev_signal in SIGNAL_ORDER else 0

                if curr_idx > prev_idx:
                    result.signal_upgrade.append({
                        "symbol": symbol, "name": name,
                        "from": prev_signal, "to": curr_signal,
                        "score": curr_score,
                    })
                elif curr_idx < prev_idx:
                    result.signal_downgrade.append({
                        "symbol": symbol, "name": name,
                        "from": prev_signal, "to": curr_signal,
                        "score": curr_score,
                    })

    def _detect_score_changes(self, scores: Dict, prev_scores: Dict,
                               result: SignalChange):
        """检测评分显著变化（±10分）"""
        for symbol, score_data in scores.items():
            if symbol not in prev_scores:
                continue

            curr_score = score_data.get("total_score", 0)
            prev_score = prev_scores[symbol].get("total_score", 0)
            delta = curr_score - prev_score

            if abs(delta) >= 10:
                result.score_change_major.append({
                    "symbol": symbol,
                    "name": score_data.get("name", ""),
                    "delta": delta,
                    "score": curr_score,
                    "prev_score": prev_score,
                })

    def _detect_multi_increase(self, holdings_by_investor: Dict[str, List],
                                result: SignalChange):
        """检测多位大师共同增持"""
        # 统计每只股票被增持的投资者数量
        symbol_increasers: Dict[str, List[str]] = {}

        for investor, holdings in holdings_by_investor.items():
            for h in holdings:
                if isinstance(h, dict):
                    change_type = h.get("change_type", "")
                    symbol = h.get("stock_symbol", "")
                else:
                    change_type = h.change_type
                    symbol = h.stock_symbol

                if change_type in ("new_buy", "increase"):
                    symbol_increasers.setdefault(symbol, []).append(investor)

        for symbol, investors in symbol_increasers.items():
            if len(investors) >= 3:
                result.multi_investor_increase.append({
                    "symbol": symbol,
                    "investors": investors,
                    "count": len(investors),
                })

    def _detect_exits(self, holdings_by_investor: Dict[str, List],
                       result: SignalChange):
        """检测清仓信号"""
        for investor, holdings in holdings_by_investor.items():
            for h in holdings:
                if isinstance(h, dict):
                    if h.get("change_type") == "exit":
                        result.exits.append({
                            "investor": investor,
                            "symbol": h.get("stock_symbol", ""),
                            "name": h.get("stock_name", ""),
                        })
                else:
                    if h.change_type == "exit":
                        result.exits.append({
                            "investor": investor,
                            "symbol": h.stock_symbol,
                            "name": h.stock_name,
                        })

    def _log_summary(self, result: SignalChange):
        """日志摘要"""
        logger.info(f"[SignalDetector] 变化检测完成:")
        logger.info(f"  新进隐藏PE=1: {len(result.new_strong_clone)}")
        logger.info(f"  信号升级: {len(result.signal_upgrade)}")
        logger.info(f"  信号降级: {len(result.signal_downgrade)}")
        logger.info(f"  评分大变动: {len(result.score_change_major)}")
        logger.info(f"  多位增持: {len(result.multi_investor_increase)}")
        logger.info(f"  清仓: {len(result.exits)}")

    def get_weekly_brief(self, week: str) -> str:
        """
        生成周度变化摘要文本（用于提醒）

        Returns:
            简短的 Markdown 摘要
        """
        signals_list = self.repo.get_signals(week)
        if not signals_list:
            return f"## Pabrai Cloner — {week}\n\n本周无显著信号变化。"

        lines = [f"## Pabrai Cloner — {week} 信号变化\n"]

        # 按类型分组
        by_type: Dict[str, List] = {}
        for s in signals_list:
            by_type.setdefault(s["change_type"], []).append(s)

        type_labels = {
            "new_strong_clone": "新进入隐藏PE=1",
            "signal_upgrade": "信号升级",
            "signal_downgrade": "信号降级",
            "score_change_major": "评分显著变化",
            "multi_investor_increase": "多位大师共同增持",
            "exit": "清仓信号",
        }

        for ct, label in type_labels.items():
            items = by_type.get(ct, [])
            if not items:
                continue
            lines.append(f"### {label} ({len(items)})")
            for item in items:
                data = item.get("data", {})
                if ct == "new_strong_clone":
                    lines.append(f"- **{data.get('symbol', '')}** "
                                 f"{data.get('prev_score', 0)}→{data.get('score', 0)}")
                elif ct in ("signal_upgrade", "signal_downgrade"):
                    lines.append(f"- **{data.get('symbol', '')}** "
                                 f"{data.get('from', '')}→{data.get('to', '')}")
                elif ct == "score_change_major":
                    delta = data.get("delta", 0)
                    arrow = "+" if delta > 0 else ""
                    lines.append(f"- **{data.get('symbol', '')}** {arrow}{delta}分")
                elif ct == "multi_investor_increase":
                    investors = ", ".join(data.get("investors", []))
                    lines.append(f"- **{data.get('symbol', '')}** — {investors}")
                elif ct == "exit":
                    lines.append(f"- **{data.get('symbol', '')}** — {data.get('investor', '')} 清仓")
            lines.append("")

        lines.append(f"*共 {len(signals_list)} 条变化*")
        return "\n".join(lines)
