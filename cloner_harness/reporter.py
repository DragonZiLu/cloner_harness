"""
reporter.py — Phase 4: 周报生成器
================================
参考 weekly_harness/reporter.py 设计

职责：
1. 历史对比 + 信号变化检测
2. Markdown 周报生成
3. 可视化图表生成
4. CSV 历史追加
5. 输出 signals.json
"""

import json
import csv
import logging
from datetime import datetime, date
from pathlib import Path
from typing import Dict, List, Any, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
import pandas as pd

from investor_evaluator import SIGNAL_THRESHOLDS

logger = logging.getLogger(__name__)

# 中文字体支持
plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei", "PingFang SC", "STHeiti"]
plt.rcParams["axes.unicode_minus"] = False


class WeeklyReporter:
    """Phase 4: 周报生成器"""

    def __init__(self, raw_scores: Dict, validation_report: Dict, plan: Dict):
        self.raw_scores = raw_scores
        self.validation = validation_report
        self.plan = plan
        self.week = raw_scores.get("week", "")
        self.scores = raw_scores.get("scores", {})
        self.summary = raw_scores.get("summary", {})
        self.confidence = validation_report.get("confidence", {})

    # ── 信号变化检测 ────────────────────────────
    def _detect_signals(self, history_csv: Path) -> Dict[str, Any]:
        """对比上周数据，检测信号变化"""
        signals = {
            "new_strong_clone": [],
            "signal_upgrade": [],
            "signal_downgrade": [],
            "score_change_major": [],
        }

        if not history_csv.exists():
            logger.info("[Phase 4] 无历史数据，跳过信号变化检测")
            return signals

        try:
            df = pd.read_csv(history_csv)
            # 获取上周数据（排除 self.week，避免重复运行时把自己当"上周"）
            weeks = sorted(w for w in df["week"].unique() if w != self.week)
            if not weeks:
                logger.info("[Phase 4] 无上周数据（排除本周后为空），跳过信号变化检测")
                return signals

            prev_week = weeks[-1]
            prev_df = df[df["week"] == prev_week]
            # 去重：同一 (week, symbol) 取最后一条
            prev_data = prev_df.drop_duplicates(subset=["symbol"], keep="last").set_index("symbol")

            for symbol, score_data in self.scores.items():
                if symbol in prev_data.index:
                    prev_score = prev_data.loc[symbol, "total_score"]
                    prev_signal = prev_data.loc[symbol, "signal"]
                    curr_score = score_data["total_score"]
                    curr_signal = score_data["signal"]

                    # 新进入隐藏PE=1
                    if curr_signal == "隐藏PE=1" and prev_signal != "隐藏PE=1":
                        signals["new_strong_clone"].append({
                            "symbol": symbol,
                            "name": score_data.get("name", ""),
                            "score": curr_score,
                            "prev_score": int(prev_score),
                        })

                    # 信号升级
                    signal_order = ["待机", "困境雷达", "复利机器", "隐藏PE=1"]
                    if curr_signal != prev_signal:
                        curr_idx = signal_order.index(curr_signal) if curr_signal in signal_order else 0
                        prev_idx = signal_order.index(prev_signal) if prev_signal in signal_order else 0
                        if curr_idx > prev_idx:
                            signals["signal_upgrade"].append({
                                "symbol": symbol,
                                "name": score_data.get("name", ""),
                                "from": prev_signal,
                                "to": curr_signal,
                                "score": curr_score,
                            })
                        elif curr_idx < prev_idx:
                            signals["signal_downgrade"].append({
                                "symbol": symbol,
                                "name": score_data.get("name", ""),
                                "from": prev_signal,
                                "to": curr_signal,
                                "score": curr_score,
                            })

                    # 评分显著变化
                    delta = curr_score - int(prev_score)
                    if abs(delta) >= 10:
                        signals["score_change_major"].append({
                            "symbol": symbol,
                            "name": score_data.get("name", ""),
                            "delta": delta,
                            "score": curr_score,
                            "prev_score": int(prev_score),
                        })

        except Exception as e:
            logger.warning(f"[Phase 4] 信号变化检测失败: {e}")

        return signals

    # ── Markdown 报告生成 ────────────────────────
    def _generate_markdown(self, signals: Dict) -> str:
        """生成 Markdown 周报"""
        lines = []

        lines.append(f"# Pabrai Cloner — 超级投资者追踪周报 {self.week}")
        lines.append("")
        lines.append(f"> 评估周期: {self.week} | "
                     f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')} | "
                     f"追踪投资者: {self.raw_scores.get('total_investors', 0)}位 | "
                     f"共识股票(3+大师): {self.raw_scores.get('consensus_stocks', 0)}只")
        lines.append("")

        # 1. 信号摘要
        lines.append("## 本周信号摘要")
        lines.append("")
        lines.append("| 信号级别 | 数量 | 股票 |")
        lines.append("|---------|------|------|")
        for signal_key in ["strong_clone", "active_follow", "watch_wait", "defer"]:
            symbols = self.summary.get(signal_key, [])
            label = SIGNAL_THRESHOLDS.get(signal_key, {}).get("label", signal_key)
            sym_str = ", ".join(symbols[:8])
            if len(symbols) > 8:
                sym_str += f" ...({len(symbols)}只)"
            lines.append(f"| {label} | {len(symbols)} | {sym_str} |")
        lines.append("")

        # 2. 信号变化
        lines.append("## 信号变化（vs 上周）")
        lines.append("")

        new_sc = signals.get("new_strong_clone", [])
        if new_sc:
            lines.append("### 🔥 新进入「隐藏PE=1」")
            lines.append("")
            for item in new_sc:
                lines.append(f"- **{item['symbol']}** ({item['name']}) — {item['prev_score']} -> {item['score']}")
            lines.append("")

        upgrades = signals.get("signal_upgrade", [])
        if upgrades:
            lines.append("### 📈 信号升级")
            lines.append("")
            for item in upgrades:
                lines.append(f"- **{item['symbol']}** ({item['name']}) — {item['from']} -> {item['to']}")
            lines.append("")

        downgrades = signals.get("signal_downgrade", [])
        if downgrades:
            lines.append("### 📉 信号下调")
            lines.append("")
            for item in downgrades:
                lines.append(f"- **{item['symbol']}** ({item['name']}) — {item['from']} -> {item['to']}")
            lines.append("")

        major_changes = signals.get("score_change_major", [])
        if major_changes:
            lines.append("### 评分显著变化（+/-10分）")
            lines.append("")
            for item in sorted(major_changes, key=lambda x: abs(x["delta"]), reverse=True):
                arrow = "+" if item["delta"] > 0 else ""
                lines.append(f"- **{item['symbol']}** ({item['name']}) — {arrow}{item['delta']}分 "
                             f"({item['prev_score']} -> {item['score']})")
            lines.append("")

        if not any([new_sc, upgrades, downgrades, major_changes]):
            lines.append("*本周无显著信号变化*")
            lines.append("")

        # 2b. Hidden PE 检测（新增板块）
        hidden_pe_stocks = self.raw_scores.get("hidden_pe_stocks", [])
        if hidden_pe_stocks:
            lines.append("## 💎 潜在PE=1 — 帕伯莱'Never Use Excel'信号")
            lines.append("")
            lines.append("> 帕伯莱核心测试: 3年FCF能否覆盖当前市值？如果能，这就是一个不需要Excel就能判断的投资。")
            lines.append("")
            lines.append("| 股票 | 名称 | 级别 | 回本年数 | Cloner评分 |")
            lines.append("|------|------|------|----------|-----------|")
            for stock in hidden_pe_stocks[:15]:
                lines.append(f"| {stock['symbol']} | {stock.get('name', '')} | "
                             f"{stock.get('level', '')} | {stock.get('payback_years', '-')}年 | "
                             f"{stock.get('score', '-')} |")
            lines.append("")

        # 2c. 食人族指数（D6 Cannibal Score）
        cannibal_stocks = self.raw_scores.get("cannibal_stocks", [])
        if cannibal_stocks:
            lines.append("## 🍖 食人族指数 — 回购驱动百倍回报")
            lines.append("")
            lines.append("> 帕伯莱公式: 回购率% × 盈利增长CAGR × 10 → 回购80%→5×, 90%→10×, 99%→100×")
            lines.append("")
            lines.append("| 股票 | 名称 | 级别 | 回购率 | 盈利CAGR | Cloner评分 |")
            lines.append("|------|------|------|--------|----------|-----------|")
            for stock in cannibal_stocks[:10]:
                lines.append(f"| {stock['symbol']} | {stock.get('name', '')} | "
                             f"{stock.get('level', '')} | {stock.get('buyback_pct', '-')}% | "
                             f"{stock.get('earnings_cagr', '-')}% | {stock.get('score', '-')} |")
            lines.append("")

        # 2d. 克隆链追踪（Clone Chain Detection）
        clone_chains = self.raw_scores.get("clone_chains", [])
        if clone_chains:
            lines.append("## 🔗 克隆链追踪 — A买入→B跟随（<90天）")
            lines.append("")
            lines.append("> 帕伯莱: 当一位我尊重的投资者买入后，另一位跟进，信号更强")
            lines.append("")
            lines.append("| 股票 | 领导者 | 跟随者 | 置信度 |")
            lines.append("|------|--------|--------|--------|")
            for cc in clone_chains[:10]:
                leader = cc.get("leader", {})
                chain = cc.get("chain", [])
                followers_str = ", ".join(
                    f"{f['investor']}(+{f['delay_days']}d)" for f in chain[:3]
                )
                if len(chain) > 3:
                    followers_str += f" +{len(chain)-3}位"
                lines.append(f"| {cc['symbol']} | {leader.get('investor', '')}(T{leader.get('tier', '')}) | "
                             f"{followers_str} | {cc.get('confidence', '')} |")
            lines.append("")

        # 2e. Barbell 分类（深度价值 vs 复利机器）
        deep_value_stocks = self.raw_scores.get("deep_value_stocks", [])
        compounder_stocks = self.raw_scores.get("compounder_stocks", [])
        if deep_value_stocks or compounder_stocks:
            lines.append("## 🏋️ Barbell 分类 — 深度价值 vs 复利机器")
            lines.append("")
            lines.append("> 帕伯莱: 55% P/E of ones + 10% cash + 45% enduring moats")
            lines.append("")

            if deep_value_stocks:
                lines.append("### 深度价值 (P/E of ones / NCAV / 困境反转)")
                lines.append("")
                lines.append("| 股票 | 名称 | 置信度 | 分类理由 |")
                lines.append("|------|------|--------|----------|")
                for dv in deep_value_stocks[:10]:
                    lines.append(f"| {dv['symbol']} | {dv.get('name', '')} | "
                                 f"{dv.get('confidence', '-')}/5 | "
                                 f"{'; '.join(dv.get('reasons', [])[:2])} |")
                lines.append("")

            if compounder_stocks:
                lines.append("### 复利机器 (持久护城河 + 回购活跃)")
                lines.append("")
                lines.append("| 股票 | 名称 | 置信度 | 分类理由 |")
                lines.append("|------|------|--------|----------|")
                for cp in compounder_stocks[:10]:
                    lines.append(f"| {cp['symbol']} | {cp.get('name', '')} | "
                                 f"{cp.get('confidence', '-')}/5 | "
                                 f"{'; '.join(cp.get('reasons', [])[:2])} |")
                lines.append("")

        # 2f. 欺诈风险警示（中国市场）
        fraud_risk_stocks = self.raw_scores.get("fraud_risk_stocks", [])
        if fraud_risk_stocks:
            lines.append("## ⚠️ 欺诈风险警示 — A股现金流/商誉检测")
            lines.append("")
            lines.append("> 帕伯莱: \"In India/China, much higher risk of fraud... I follow the cash\"")
            lines.append("")
            lines.append("| 股票 | 名称 | 风险级别 | 红旗详情 | 扣分 |")
            lines.append("|------|------|----------|----------|------|")
            for fr in fraud_risk_stocks[:10]:
                lines.append(f"| {fr['symbol']} | {fr.get('name', '')} | "
                             f"{fr.get('risk_level', '')} | "
                             f"{'; '.join(fr.get('flags', []))} | "
                             f"{fr.get('deduction', 0)} |")
            lines.append("")

        # 2g. 逆向机会检测
        contrarian_stocks = self.raw_scores.get("contrarian_stocks", [])
        if contrarian_stocks:
            lines.append("## 🦅 逆向机会 — 市场最厌恶处 = 最大安全边际")
            lines.append("")
            lines.append("> 帕伯莱: \"75% Turkey + 20% Coal + offshore drillers\" — 在破产重组行业找钻石")
            lines.append("")
            lines.append("| 股票 | 名称 | 信号强度 | 理由 |")
            lines.append("|------|------|----------|------|")
            for ct in contrarian_stocks[:10]:
                lines.append(f"| {ct['symbol']} | {ct.get('name', '')} | "
                             f"{ct.get('strength', 0)}/5 | "
                             f"{'; '.join(ct.get('reasons', [])[:2])} |")
            lines.append("")

        # 2h. 快速排除不通过
        quick_pass_fails = self.raw_scores.get("quick_pass_fails", [])
        if quick_pass_fails:
            lines.append("## ⏱️ 5分钟快速排除 — 不通过的股票")
            lines.append("")
            lines.append("> 帕伯莱: \"Most stocks I spend less than 5 minutes on\"")
            lines.append("")
            lines.append("| 股票 | 名称 | 失败原因 |")
            lines.append("|------|------|----------|")
            for qp in quick_pass_fails[:10]:
                lines.append(f"| {qp['symbol']} | {qp.get('name', '')} | "
                             f"{'; '.join(qp.get('failures', []))} |")
            lines.append("")

        # 3. 隐藏PE=1详情
        strong_symbols = self.summary.get("strong_clone", [])
        if strong_symbols:
            lines.append("## 隐藏PE=1 — 核心标的详情")
            lines.append("")
            for sym in strong_symbols:
                sd = self.scores.get(sym, {})
                lines.append(f"### {sym} — {sd.get('name', '')}")
                lines.append(f"- **总分**: {sd.get('total_score', 0)} | **信号**: {sd.get('signal', '')} | **置信度**: {sd.get('confidence', '')}")
                lines.append(f"- D1共识={sd.get('d1_consensus', 0)} D2变动={sd.get('d2_position_change', 0)} "
                             f"D3集中度={sd.get('d3_concentration', 0)} D4新鲜度={sd.get('d4_time_decay', 0)} "
                             f"D5估值={sd.get('d5_valuation', 0)} D6食人族={sd.get('d6_cannibal', 0)}")
                # 估值详情
                d5_detail = sd.get("d5_detail", {})
                if d5_detail.get("payback_years"):
                    lines.append(f"- 回本年数: {d5_detail['payback_years']}年")
                hidden_pe = sd.get("hidden_pe", {})
                if hidden_pe.get("hidden_pe"):
                    lines.append(f"- 💎 {hidden_pe.get('description', '')}")
                lines.append(f"- 评分理由: {sd.get('r1', '')} | {sd.get('r2', '')} | {sd.get('r3', '')}")
                holders = sd.get("holders", [])
                if holders:
                    lines.append(f"- 持有者: {', '.join(holders)}")
                new_buyers = sd.get("new_buyers", [])
                if new_buyers:
                    lines.append(f"- 新买: {', '.join(new_buyers)}")
                increasers = sd.get("increasers", [])
                if increasers:
                    lines.append(f"- 增持: {', '.join(increasers)}")
                lines.append("")

        # 4. 复利机器详情
        active_symbols = self.summary.get("active_follow", [])
        if active_symbols:
            lines.append("## 复利机器 — 次优标的详情")
            lines.append("")
            lines.append("| 股票 | 名称 | 总分 | D1 | D2 | D3 | D4 | D5 | 持有者 |")
            lines.append("|------|------|------|----|----|----|----|----|--------|")
            for sym in active_symbols:
                sd = self.scores.get(sym, {})
                holders_str = ", ".join(sd.get("holders", [])[:3])
                if len(sd.get("holders", [])) > 3:
                    holders_str += f" +{len(sd['holders'])-3}"
                lines.append(f"| {sym} | {sd.get('name', '')} | {sd.get('total_score', 0)} | "
                             f"{sd.get('d1_consensus', 0)} | {sd.get('d2_position_change', 0)} | "
                             f"{sd.get('d3_concentration', 0)} | {sd.get('d4_time_decay', 0)} | "
                             f"{sd.get('d5_valuation', 0)} | {sd.get('d6_cannibal', 0)} | {holders_str} |")
            lines.append("")

        # 5. 大师持仓变动汇总
        lines.append("## 大师持仓变动汇总")
        lines.append("")
        lines.append("| 大师 | 新买 | 增持 | 减持 | 清仓 |")
        lines.append("|------|------|------|------|------|")

        holdings = self.raw_scores.get("holdings_by_investor", {})
        for investor, inv_holdings in holdings.items():
            new_buys = [h["stock_symbol"] for h in inv_holdings if h.get("change_type") == "new_buy"]
            increases = [h["stock_symbol"] for h in inv_holdings if h.get("change_type") == "increase"]
            decreases = [h["stock_symbol"] for h in inv_holdings if h.get("change_type") == "decrease"]
            exits = [h["stock_symbol"] for h in inv_holdings if h.get("change_type") == "exit"]

            lines.append(f"| {investor} | {', '.join(new_buys) or '-'} | "
                         f"{', '.join(increases) or '-'} | {', '.join(decreases) or '-'} | "
                         f"{', '.join(exits) or '-'} |")
        lines.append("")

        # 6. 数据质量摘要
        lines.append("## 数据质量摘要")
        lines.append("")
        conf_summary = self.validation.get("confidence_summary", {})
        lines.append(f"| 置信度 | 数量 |")
        lines.append(f"|--------|------|")
        lines.append(f"| 高 | {conf_summary.get('high', 0)} |")
        lines.append(f"| 中 | {conf_summary.get('medium', 0)} |")
        lines.append(f"| 低 | {conf_summary.get('low', 0)} |")
        lines.append("")

        # 自验证告警
        alerts = self.validation.get("alerts", [])
        if alerts:
            lines.append("### 自验证告警")
            lines.append("")
            for alert in alerts:
                severity = alert.get("severity", "info")
                symbol = alert.get("symbol", "")
                issue = alert.get("issue", "")
                lines.append(f"- [{severity.upper()}] {symbol}: {issue}")
            lines.append("")

        # 7. 免责声明
        lines.append("---")
        lines.append("")
        lines.append("*免责声明：本报告仅供学习研究使用，不构成任何投资建议。"
                     "克隆策略存在时间滞后、数据不完整等风险，请独立判断后做出投资决策。*")

        return "\n".join(lines)

    # ── 图表生成 ────────────────────────────────
    def _generate_chart(self) -> plt.Figure:
        """生成可视化图表（7张子图）"""
        if not self.scores:
            fig, ax = plt.subplots(figsize=(12, 8))
            ax.text(0.5, 0.5, "No data available", ha="center", va="center", fontsize=20)
            return fig

        # 准备数据
        sorted_scores = sorted(self.scores.values(), key=lambda x: x["total_score"], reverse=True)
        top_n = min(20, len(sorted_scores))
        top_stocks = sorted_scores[:top_n]

        # 创建大图
        fig = plt.figure(figsize=(22, 24), facecolor="#1a1a2e")

        # ── 子图1: 综合评分排行 ──
        ax1 = fig.add_subplot(4, 2, 1)
        ax1.set_facecolor("#16213e")
        symbols = [s["symbol"] for s in top_stocks]
        totals = [s["total_score"] for s in top_stocks]
        colors = []
        for t in totals:
            if t >= 80:
                colors.append("#e74c3c")  # 红色-强力克隆
            elif t >= 65:
                colors.append("#f39c12")  # 橙色-积极跟随
            elif t >= 50:
                colors.append("#3498db")  # 蓝色-观察等待
            else:
                colors.append("#7f8c8d")  # 灰色-暂缓
        ax1.barh(range(len(symbols)), totals, color=colors)
        ax1.set_yticks(range(len(symbols)))
        ax1.set_yticklabels(symbols, fontsize=8)
        ax1.set_xlabel("Total Score", color="white")
        ax1.set_title("Comprehensive Score Ranking", color="white", fontsize=12)
        ax1.invert_yaxis()
        ax1.tick_params(colors="white")

        # ── 子图2: 5维雷达图 (TOP1) ──
        ax2 = fig.add_subplot(4, 2, 2, polar=True)
        ax2.set_facecolor("#16213e")
        if top_stocks:
            top1 = top_stocks[0]
            categories = ["D1\nConsensus", "D2\nChange", "D3\nConcen.", "D4\nFresh", "D5\nValuation", "D6\nCannibal"]
            max_vals = [25, 25, 20, 15, 15, 5]
            values = [top1["d1_consensus"], top1["d2_position_change"],
                      top1["d3_concentration"], top1["d4_time_decay"], top1["d5_valuation"],
                      top1.get("d6_cannibal", 0)]
            # 归一化到0-1
            norm_values = [v / m for v, m in zip(values, max_vals)]
            norm_values.append(norm_values[0])  # 闭合

            angles = np.linspace(0, 2 * np.pi, len(categories), endpoint=False).tolist()
            angles.append(angles[0])

            ax2.fill(angles, norm_values, color="#e74c3c", alpha=0.3)
            ax2.plot(angles, norm_values, color="#e74c3c", linewidth=2)
            ax2.set_xticks(angles[:-1])
            ax2.set_xticklabels(categories, fontsize=8, color="white")
            ax2.set_title(f"TOP1: {top1['symbol']} (Score={top1['total_score']})",
                          color="white", fontsize=11, pad=20)
            ax2.set_ylim(0, 1)
            ax2.tick_params(colors="white")

        # ── 子图3: 共识热力图 ──
        ax3 = fig.add_subplot(4, 2, 3)
        ax3.set_facecolor("#16213e")
        # 取TOP10股票 x 所有关联投资者
        top10_syms = [s["symbol"] for s in top_stocks[:10]]
        all_investors = sorted(set(inv for s in top_stocks[:10] for inv in s.get("holders", [])))
        if top10_syms and all_investors:
            matrix = np.zeros((len(top10_syms), len(all_investors)))
            for i, sym in enumerate(top10_syms):
                sd = self.scores.get(sym, {})
                for inv in sd.get("holders", []):
                    if inv in all_investors:
                        j = all_investors.index(inv)
                        # 用权重作为热力值
                        from investor_evaluator import INVESTORS
                        weight = 0.5
                        for market_investors in INVESTORS.values():
                            if inv in market_investors:
                                weight = market_investors[inv].get("weight", 0.5)
                                break
                        matrix[i][j] = weight

            im = ax3.imshow(matrix, cmap="YlOrRd", aspect="auto")
            ax3.set_xticks(range(len(all_investors)))
            ax3.set_xticklabels([inv[:8] for inv in all_investors], rotation=45,
                                ha="right", fontsize=7, color="white")
            ax3.set_yticks(range(len(top10_syms)))
            ax3.set_yticklabels(top10_syms, fontsize=8, color="white")
            ax3.set_title("Consensus Heatmap (Weight)", color="white", fontsize=12)
            plt.colorbar(im, ax=ax3, shrink=0.6)

        # ── 子图4: 持仓变动气泡图 ──
        ax4 = fig.add_subplot(4, 2, 4)
        ax4.set_facecolor("#16213e")
        for sd in top_stocks:
            x = sd.get("holder_count", 0)
            y = sd.get("d2_position_change", 0)
            size = sd.get("d3_concentration", 0) * 20
            color = "#e74c3c" if sd["total_score"] >= 80 else "#f39c12" if sd["total_score"] >= 65 else "#3498db"
            ax4.scatter(x, y, s=size, c=color, alpha=0.7, edgecolors="white", linewidth=0.5)
            ax4.annotate(sd["symbol"], (x, y), fontsize=7, color="white",
                         textcoords="offset points", xytext=(5, 5))
        ax4.set_xlabel("Holder Count", color="white")
        ax4.set_ylabel("D2 Position Change Score", color="white")
        ax4.set_title("Position Change vs Consensus", color="white", fontsize=12)
        ax4.tick_params(colors="white")

        # ── 子图5: 5维评分堆叠柱状图 ──
        ax5 = fig.add_subplot(4, 2, 5)
        ax5.set_facecolor("#16213e")
        top10 = top_stocks[:10]
        if top10:
            x_pos = range(len(top10))
            d1_vals = [s["d1_consensus"] for s in top10]
            d2_vals = [s["d2_position_change"] for s in top10]
            d3_vals = [s["d3_concentration"] for s in top10]
            d4_vals = [s["d4_time_decay"] for s in top10]
            d5_vals = [s["d5_valuation"] for s in top10]
            d6_vals = [s.get("d6_cannibal", 0) for s in top10]

            width = 0.6
            ax5.bar(x_pos, d1_vals, width, label="D1 Consensus", color="#e74c3c")
            ax5.bar(x_pos, d2_vals, width, bottom=d1_vals, label="D2 Change", color="#f39c12")
            bottom2 = [a + b for a, b in zip(d1_vals, d2_vals)]
            ax5.bar(x_pos, d3_vals, width, bottom=bottom2, label="D3 Concentration", color="#2ecc71")
            bottom3 = [a + b for a, b in zip(bottom2, d3_vals)]
            ax5.bar(x_pos, d4_vals, width, bottom=bottom3, label="D4 Freshness", color="#3498db")
            bottom4 = [a + b for a, b in zip(bottom3, d4_vals)]
            ax5.bar(x_pos, d5_vals, width, bottom=bottom4, label="D5 Valuation", color="#9b59b6")
            bottom5 = [a + b for a, b in zip(bottom4, d5_vals)]
            ax5.bar(x_pos, d6_vals, width, bottom=bottom5, label="D6 Cannibal", color="#1abc9c")

            ax5.set_xticks(x_pos)
            ax5.set_xticklabels([s["symbol"] for s in top10], rotation=45, ha="right",
                                fontsize=7, color="white")
            ax5.set_ylabel("Score", color="white")
            ax5.set_title("6-Dimension Score Breakdown (TOP10)", color="white", fontsize=12)
            ax5.legend(fontsize=7, loc="upper right")
            ax5.tick_params(colors="white")

        # ── 子图6: 大师持仓变动汇总 ──
        ax6 = fig.add_subplot(4, 2, 6)
        ax6.set_facecolor("#16213e")
        holdings = self.raw_scores.get("holdings_by_investor", {})
        inv_names = list(holdings.keys())[:16]  # 最多16位
        new_counts = []
        inc_counts = []
        dec_counts = []
        for inv in inv_names:
            inv_h = holdings[inv]
            new_counts.append(sum(1 for h in inv_h if h.get("change_type") == "new_buy"))
            inc_counts.append(sum(1 for h in inv_h if h.get("change_type") == "increase"))
            dec_counts.append(sum(1 for h in inv_h if h.get("change_type") == "decrease"))

        y_pos = range(len(inv_names))
        ax6.barh(y_pos, new_counts, color="#e74c3c", label="New Buy")
        ax6.barh(y_pos, inc_counts, left=new_counts, color="#2ecc71", label="Increase")
        left2 = [a + b for a, b in zip(new_counts, inc_counts)]
        ax6.barh(y_pos, dec_counts, left=left2, color="#3498db", label="Decrease")

        ax6.set_yticks(y_pos)
        ax6.set_yticklabels([n[:10] for n in inv_names], fontsize=7, color="white")
        ax6.set_xlabel("Count", color="white")
        ax6.set_title("Investor Position Changes", color="white", fontsize=12)
        ax6.invert_yaxis()
        ax6.legend(fontsize=7)
        ax6.tick_params(colors="white")

        # ── 子图7: 信号分布饼图 ──
        ax7 = fig.add_subplot(4, 2, 7)
        ax7.set_facecolor("#16213e")
        signal_counts = []
        signal_labels = []
        signal_colors = ["#e74c3c", "#f39c12", "#3498db", "#7f8c8d"]
        for i, key in enumerate(["strong_clone", "active_follow", "watch_wait", "defer"]):
            cnt = len(self.summary.get(key, []))
            if cnt > 0:
                signal_counts.append(cnt)
                signal_labels.append(SIGNAL_THRESHOLDS.get(key, {}).get("label", key))

        if signal_counts:
            wedges, texts, autotexts = ax7.pie(
                signal_counts, labels=signal_labels, colors=signal_colors[:len(signal_counts)],
                autopct="%1.1f%%", textprops={"color": "white", "fontsize": 9}
            )
            ax7.set_title("Signal Distribution", color="white", fontsize=12)

        fig.patch.set_facecolor("#1a1a2e")
        plt.tight_layout(pad=3.0)
        return fig

    # ── CSV 历史追加 ────────────────────────────
    def _append_history_csv(self, history_csv: Path):
        """追加到 weekly_history.csv"""
        rows = []
        for symbol, sd in self.scores.items():
            d5_detail = sd.get("d5_detail", {})
            hidden_pe = sd.get("hidden_pe", {})
            rows.append({
                "week": self.week,
                "date": str(date.today()),
                "symbol": symbol,
                "name": sd.get("name", ""),
                "market": sd.get("market", ""),
                "total_score": sd.get("total_score", 0),
                "d1_consensus": sd.get("d1_consensus", 0),
                "d2_position_change": sd.get("d2_position_change", 0),
                "d3_concentration": sd.get("d3_concentration", 0),
                "d4_time_decay": sd.get("d4_time_decay", 0),
                "d5_valuation": sd.get("d5_valuation", 0),
                "d6_cannibal": sd.get("d6_cannibal", 0),
                "d5_method": d5_detail.get("method", ""),
                "payback_years": d5_detail.get("payback_years", ""),
                "hidden_pe": hidden_pe.get("hidden_pe", False),
                "hidden_pe_level": hidden_pe.get("level", ""),
                "signal": sd.get("signal", ""),
                "confidence": sd.get("confidence", ""),
                "holder_count": sd.get("holder_count", 0),
                "source": sd.get("source", ""),
            })

        df = pd.DataFrame(rows)

        if history_csv.exists():
            existing = pd.read_csv(history_csv)
            # 为新字段补 NaN（兼容旧 CSV）
            for col in ["d5_method", "payback_years", "hidden_pe", "hidden_pe_level"]:
                if col not in existing.columns:
                    existing[col] = ""
            # 删除同一 week 的旧记录（upsert）
            existing = existing[existing["week"] != self.week]
            df = pd.concat([existing, df], ignore_index=True)

        # 同一 (week, symbol) 去重保留最后一条
        df = df.drop_duplicates(subset=["week", "symbol"], keep="last")
        df.to_csv(history_csv, index=False, encoding="utf-8")
        logger.info(f"[Phase 4] 历史CSV追加 {len(rows)} 条记录 → {history_csv}")

    # ── 主方法 ────────────────────────────────
    def report(self, output_dir: Path, data_dir: Path) -> Dict[str, Any]:
        """
        执行报告生成

        Args:
            output_dir: 周报输出目录 (data/weekly_reports/{week}/)
            data_dir: data/ 目录

        Returns: signals.json 内容
        """
        logger.info(f"[Phase 4] 报告器启动 — 周期: {self.week}")

        # 1. 信号变化检测
        history_csv = data_dir / "weekly_history.csv"
        signals = self._detect_signals(history_csv)

        # 2. 生成 Markdown
        md_content = self._generate_markdown(signals)
        report_path = output_dir / "report.md"
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(md_content)
        logger.info(f"[Phase 4] Markdown 周报 → {report_path}")

        # 兼容旧路径
        compat_report = data_dir / "cloner_report.md"
        with open(compat_report, "w", encoding="utf-8") as f:
            f.write(md_content)

        # 3. 生成图表
        fig = self._generate_chart()
        chart_path = output_dir / "chart.png"
        fig.savefig(chart_path, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
        plt.close(fig)
        logger.info(f"[Phase 4] 可视化图表 → {chart_path}")

        # 兼容旧路径（复用已生成的图表对象）
        compat_chart = data_dir / "cloner_chart.png"
        fig.savefig(compat_chart, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())

        # 4. 追加 CSV 历史
        self._append_history_csv(history_csv)

        # 5. 保存 signals.json
        signals_json = {
            "week": self.week,
            "timestamp": datetime.now().isoformat(),
            "new_strong_clone": signals.get("new_strong_clone", []),
            "signal_upgrade": signals.get("signal_upgrade", []),
            "signal_downgrade": signals.get("signal_downgrade", []),
            "score_change_major": signals.get("score_change_major", []),
            "summary": self.summary,
        }
        signals_path = output_dir / "artifacts" / "signals.json"
        signals_path.parent.mkdir(parents=True, exist_ok=True)
        with open(signals_path, "w", encoding="utf-8") as f:
            json.dump(signals_json, f, ensure_ascii=False, indent=2)
        logger.info(f"[Phase 4] signals.json → {signals_path}")

        # 摘要日志
        logger.info(f"[Phase 4] 报告生成完成")
        logger.info(f"[Phase 4]   隐藏PE=1: {len(self.summary.get('strong_clone', []))}只")
        logger.info(f"[Phase 4]   复利机器: {len(self.summary.get('active_follow', []))}只")
        logger.info(f"[Phase 4]   困境雷达: {len(self.summary.get('watch_wait', []))}只")
        logger.info(f"[Phase 4]   待机: {len(self.summary.get('defer', []))}只")

        return signals_json
