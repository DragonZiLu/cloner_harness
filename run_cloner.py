"""
run_cloner.py — Pabrai Cloner 超级投资者追踪周度评估入口
=====================================================
Harness 框架: Planner -> Generator -> Validator -> Reporter
              + SQLite 持久化 + 信号变化检测 + 通知（新增）

使用方法:
  cd /Users/luzilong/Work/cloner_harness
  python run_cloner.py                     # 完整运行
  python run_cloner.py --notify            # 运行 + 通知
  python jobs/weekly.py                    # 新版统一入口

  # cron 自动化（每周六 10:00 运行）
  0 10 * * 6 cd /Users/luzilong/Work/cloner_harness && python run_cloner.py >> logs/cloner.log 2>&1
"""

import argparse
import sys
import logging
from datetime import datetime
from pathlib import Path

# 项目根目录
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import DATA_DIR, LOG_DIR


def setup_logging():
    """配置日志"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = LOG_DIR / f"cloner_{timestamp}.log"

    # 控制台 + 文件双输出（文件写入失败时仅用控制台）
    handlers = [logging.StreamHandler(sys.stdout)]
    try:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    except PermissionError:
        pass  # sandbox 环境可能无写入权限

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )

    return log_file


def run_cloner_evaluation(do_notify: bool = False):
    """执行完整的 Harness 管线（含 SQLite 持久化 + 信号检测）"""

    log_file = setup_logging()
    logger = logging.getLogger(__name__)

    logger.info("=" * 60)
    logger.info("Pabrai Cloner — 超级投资者追踪周度评估")
    logger.info("=" * 60)

    # 确定输出目录
    from datetime import date
    today = date.today()
    iso_year, iso_week, _ = today.isocalendar()
    week_str = f"{iso_year}-W{iso_week:02d}"

    output_dir = DATA_DIR / "weekly_reports" / week_str
    output_dir.mkdir(parents=True, exist_ok=True)

    logger.info(f"评估周期: {week_str}")
    logger.info(f"输出目录: {output_dir}")
    logger.info("")

    # ── Phase 1: Planner ──
    logger.info("=" * 40)
    logger.info("Phase 1: Planner — 评估规划")
    logger.info("=" * 40)

    from cloner_harness.planner import WeeklyPlanner
    planner = WeeklyPlanner()
    plan = planner.plan()
    planner.save_plan(plan, output_dir)
    logger.info("")

    # ── Phase 2: Generator ──
    logger.info("=" * 40)
    logger.info("Phase 2: Generator — 数据获取 + 评分")
    logger.info("=" * 40)

    from cloner_harness.generator import WeeklyGenerator
    generator = WeeklyGenerator(plan)
    raw_scores = generator.generate()
    generator.save_scores(raw_scores, output_dir)
    logger.info("")

    # ── 新增: SQLite 持久化 ──
    logger.info("=" * 40)
    logger.info("Phase 2b: Repository — SQLite 持久化")
    logger.info("=" * 40)

    from core.repository import Repository

    repo = Repository()
    holdings = raw_scores.get("holdings_by_investor", {})
    repo.save_holdings(week_str, holdings)
    repo.save_scores(week_str, raw_scores.get("scores", {}))
    logger.info(f"[Phase 2b] 持仓和评分已写入 SQLite (week={week_str})")
    logger.info("")

    # ── Phase 3: Validator ──
    logger.info("=" * 40)
    logger.info("Phase 3: Validator — 数据质量校验")
    logger.info("=" * 40)

    from cloner_harness.validator import WeeklyValidator
    validator = WeeklyValidator(raw_scores, plan)
    validation_report = validator.validate()
    validator.save_validation(validation_report, output_dir)
    logger.info("")

    # ── 新增: 信号变化检测 ──
    logger.info("=" * 40)
    logger.info("Phase 3b: Signal Detector — 信号变化检测")
    logger.info("=" * 40)

    from engine.signal_detector import SignalDetector
    detector = SignalDetector(repo)
    signal_change = detector.detect(
        week_str,
        raw_scores.get("scores", {}),
        holdings,
    )
    repo.save_signals(week_str, signal_change)
    logger.info("")

    # ── Phase 4: Reporter ──
    logger.info("=" * 40)
    logger.info("Phase 4: Reporter — 周报生成")
    logger.info("=" * 40)

    from cloner_harness.reporter import WeeklyReporter
    reporter = WeeklyReporter(raw_scores, validation_report, plan)
    signals = reporter.report(output_dir, DATA_DIR)
    logger.info("")

    # ── 新增: 通知 ──
    if do_notify:
        logger.info("=" * 40)
        logger.info("Phase 5: Notifier — 提醒推送")
        logger.info("=" * 40)

        from engine.notifier import Notifier
        notifier = Notifier()
        if notifier.has_any_channel:
            notifier.notify_weekly(week_str, signal_change, output_dir / "report.md")
        else:
            logger.info("[Phase 5] 无提醒渠道配置，跳过（设置 FEISHU_WEBHOOK_URL 等环境变量启用）")
        logger.info("")

    # ── 完成 ──
    from investor_evaluator import SIGNAL_THRESHOLDS

    logger.info("=" * 60)
    logger.info("Pabrai Cloner — 周度评估完成!")
    logger.info("=" * 60)
    logger.info(f"报告: {output_dir / 'report.md'}")
    logger.info(f"图表: {output_dir / 'chart.png'}")
    logger.info(f"日志: {log_file}")
    logger.info(f"数据库: {DATA_DIR / 'cloner.db'}")

    # 打印摘要
    print("\n" + "=" * 60)
    print("Pabrai Cloner — 评估结果摘要")
    print("=" * 60)
    for signal_key in ["strong_clone", "active_follow", "watch_wait", "defer"]:
        symbols = raw_scores.get("summary", {}).get(signal_key, [])
        label = SIGNAL_THRESHOLDS.get(signal_key, {}).get("label", signal_key)
        print(f"  {label}: {len(symbols)}只 — {', '.join(symbols[:5])}")
    print("")
    if signal_change.has_changes:
        print(f"信号变化: 升级 {len(signal_change.signal_upgrade)}  |  "
              f"降级 {len(signal_change.signal_downgrade)}  |  "
              f"新强力 {len(signal_change.new_strong_clone)}")
    else:
        print("信号变化: 无（首次运行或与上周一致）")
    print(f"\n报告: {output_dir / 'report.md'}")
    print(f"图表: {output_dir / 'chart.png'}")
    print(f"数据库: {DATA_DIR / 'cloner.db'}")
    print("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pabrai Cloner 周度评估")
    parser.add_argument("--notify", action="store_true",
                        help="运行后发送提醒通知（需配置环境变量）")
    args = parser.parse_args()
    run_cloner_evaluation(do_notify=args.notify)
