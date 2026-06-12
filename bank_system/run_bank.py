#!/usr/bin/env python3
"""
银行股定投系统 — 基于丁昶《买入银行股》(2023)

一键运行：
    python3 bank_system/run_bank.py           # 实时评估 + 定投信号
    python3 bank_system/run_bank.py --report  # 生成 Markdown 报告
    python3 bank_system/run_bank.py --dca     # 运行定投策略
    python3 bank_system/run_bank.py --csv     # 导出 CSV

章节对应（丁昶原书结构）：
  第1章 底层逻辑    → bank_evaluator.py L1 系统重要性
  第2章 估值推演    → bank_evaluator.py L2 估值安全边际
  第3章 偏见拆解    → bank_evaluator.py (四误解内嵌于阈值)
  第4章 宏观视角    → bank_evaluator.py L4 宏观环境
  第5章 实操指南    → bank_dca_strategy.py 定投交易
"""

import sys
import os
import json
import logging
import argparse
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))

logging.basicConfig(level=logging.INFO, format='%(levelname)s | %(message)s')
logger = logging.getLogger(__name__)


def fetch_bank_data():
    """获取所有银行股实时数据"""
    from bank_system.bank_data_fetcher import BankDataFetcher
    from bank_system.bank_evaluator import BANK_STOCKS

    fetcher = BankDataFetcher()
    if not fetcher.is_available():
        logger.error("tushare 不可用，无法获取实时数据")
        return None

    logger.info(f"正在获取 {len(BANK_STOCKS)} 只银行股数据...")
    data = fetcher.get_all_banks()
    logger.info(f"成功获取 {len(data)} 只")
    return data


def evaluate(data):
    """运行五层评估"""
    from bank_system.bank_evaluator import BankEvaluator

    evaluator = BankEvaluator()
    scores = evaluator.evaluate_all(data)

    print("\n" + "=" * 70)
    print("🏦 银行股评估 — 丁昶《买入银行股》五层体系")
    print("=" * 70)
    print(f"{'排名':<4} {'代码':<14} {'名称':<10} {'PB':>6} {'PE':>6} {'股息%':>6} {'ROE%':>6} "
          f"{'L1':>4} {'L2':>4} {'L3':>4} {'L4':>4} {'L5':>4} {'总分':>5} 信号")
    print("-" * 105)

    for i, s in enumerate(scores, 1):
        e = {"STRONG_BUY": "🔥", "BUY": "✅", "ACCUMULATE": "➕",
             "HOLD": "⏸️", "REDUCE": "⚠️", "SELL": "❌"}
        print(f"{i:<4} {s.symbol:<14} {s.name:<10} {s.pb:>6.2f} {s.pe:>6.1f} "
              f"{s.dividend_yield:>6.1f} {s.roe:>6.1f} "
              f"{s.l1_sys_importance:>4.0f} {s.l2_valuation:>4.0f} "
              f"{s.l3_quality:>4.0f} {s.l4_macro:>4.0f} {s.l5_timing:>4.0f} "
              f"{s.total_score:>5.0f}  {e.get(s.signal,'')}{s.signal}")

    # 信号汇总
    print(f"\n{'='*70}")
    print("📊 信号分布")
    for sig, emoji in [("STRONG_BUY", "🔥"), ("BUY", "✅"), ("ACCUMULATE", "➕"),
                        ("HOLD", "⏸️"), ("REDUCE", "⚠️"), ("SELL", "❌")]:
        cnt = sum(1 for s in scores if s.signal == sig)
        if cnt:
            bar = "█" * min(cnt, 15)
            print(f"  {emoji} {sig:<14} {cnt:>2}只  {bar}")

    # 操作建议
    strong = [s for s in scores if s.signal == "STRONG_BUY"]
    buys = [s for s in scores if s.signal == "BUY"]
    if strong:
        print(f"\n🔥 强烈买入: {', '.join(s.name for s in strong)}")
        for s in strong:
            print(f"   {s.symbol} {s.name}: {s.signal_detail}")
            print(f"   → {s.dca_advice}")
    if buys:
        print(f"\n✅ 买入建议: {', '.join(s.name for s in buys)}")

    return scores


def run_dca(data):
    """运行定投策略"""
    from bank_system.bank_dca_strategy import BankDCAStrategy, DCAConfig

    # 用平衡型配置
    strategy = BankDCAStrategy(DCAConfig.balanced())

    # 提取当前价格
    prices = {}
    for symbol, d in data.items():
        if d.get("pb") and d.get("total_mv"):
            # 从 PB 和 市值推导股价: price = PB * BVPS = PB * total_equity / total_shares
            # 简化: 直接用 daily_basic 中 close 推导
            from bank_system.bank_data_fetcher import BankDataFetcher
            pass

    # 简化版：直接模拟一次定投
    logger.info("\n📊 定投策略分析 (平衡型)")
    logger.info(f"   初始资金: ¥100,000 | 月定投: ¥5,000 | 最多5只")

    scores = sorted(data.items(),
                    key=lambda x: BankEvaluator().evaluate(x[0], **x[1]).total_score,
                    reverse=True)

    print(f"\n{'='*70}")
    print("📈 当前定投建议")
    print(f"{'='*70}")
    for sym, d in scores:
        evaluator = BankEvaluator()
        sc = evaluator.evaluate(sym, **d)
        if sc.total_score >= 45:
            alloc = 5  # 每次5%
            if sc.total_score >= 75:
                alloc = 15
            elif sc.total_score >= 60:
                alloc = 10
            print(f"  {sc.symbol} {sc.name}: {sc.signal} (评分{sc.total_score:.0f})")
            print(f"    PB={sc.pb:.2f} 股息率={sc.dividend_yield:.1f}% ROE={sc.roe:.1f}%")
            print(f"    建议: 每次投入¥{100000*alloc/100:,.0f} ({alloc}%仓位)")
            if sc.risk_flags:
                print(f"    ⚠️ 风险: {'; '.join(sc.risk_flags)}")

    return strategy


def generate_report(data):
    """生成完整 Markdown 报告"""
    from bank_system.bank_evaluator import BankEvaluator

    evaluator = BankEvaluator()
    report = evaluator.generate_report(data)

    out_dir = Path("data/weekly_reports/bank_reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y%m%d")
    out_path = out_dir / f"bank_report_{today}.md"
    out_path.write_text(report, encoding="utf-8")
    logger.info(f"报告已保存: {out_path}")
    return report


def main():
    parser = argparse.ArgumentParser(description="银行股定投系统")
    parser.add_argument("--report", action="store_true", help="生成 Markdown 报告")
    parser.add_argument("--dca", action="store_true", help="运行定投策略")
    parser.add_argument("--csv", action="store_true", help="导出 CSV")
    args = parser.parse_args()

    # 获取数据
    data = fetch_bank_data()
    if not data:
        logger.error("获取数据失败")
        return

    # 评估
    scores = evaluate(data)

    # 报告
    if args.report:
        report = generate_report(data)
        print("\n--- 报告预览 (前30行) ---")
        print("\n".join(report.split("\n")[:30]))

    # 定投
    if args.dca:
        run_dca(data)

    # CSV 导出
    if args.csv:
        out_dir = Path("data/weekly_reports/bank_reports")
        out_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now().strftime("%Y%m%d")
        out_path = out_dir / f"bank_scores_{today}.csv"
        with open(out_path, "w") as f:
            f.write("symbol,name,type,pb,pe,div_yield,roe,roa,mv,total_score,L1,L2,L3,L4,L5,signal\n")
            for s in scores:
                f.write(f"{s.symbol},{s.name},{s.bank_type},{s.pb},{s.pe},"
                        f"{s.dividend_yield},{s.roe},{s.roa},{s.total_mv},"
                        f"{s.total_score:.0f},{s.l1_sys_importance:.0f},"
                        f"{s.l2_valuation:.0f},{s.l3_quality:.0f},"
                        f"{s.l4_macro:.0f},{s.l5_timing:.0f},{s.signal}\n")
        logger.info(f"CSV 已保存: {out_path}")


if __name__ == "__main__":
    main()
