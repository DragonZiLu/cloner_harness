"""
jobs/weekly.py — 周度评估任务
==============================
统一入口，编排完整的 7 步管线。

使用:
  python jobs/weekly.py              # 完整运行
  python jobs/weekly.py --skip-fetch  # 跳过数据获取（使用缓存）
  python jobs/weekly.py --notify      # 运行后发送提醒

Cron:
  0 10 * * 6 cd /path/to/project && python jobs/weekly.py >> logs/cloner.log 2>&1
"""

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Any, Optional

# 项目根目录
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import DATA_DIR, LOG_DIR
from core.repository import Repository
from core.normalizer import normalize_all_holdings
from core.models import SignalChange

logger = logging.getLogger("weekly_job")


def setup_logging() -> Path:
    """配置双输出日志"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = LOG_DIR / f"cloner_{timestamp}.log"

    handlers = [logging.StreamHandler(sys.stdout)]
    try:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    except PermissionError:
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )
    return log_file


def get_iso_week() -> str:
    """获取本周 ISO 周号"""
    today = date.today()
    year, week_num, _ = today.isocalendar()
    return f"{year}-W{week_num:02d}"


def step1_plan():
    """Phase 1: 规划"""
    logger.info("=" * 50)
    logger.info("Phase 1: Planner — 评估规划")
    logger.info("=" * 50)

    from cloner_harness.planner import WeeklyPlanner
    planner = WeeklyPlanner()
    plan = planner.plan()
    return plan


def step2_fetch(plan: Dict) -> Dict[str, List[Dict]]:
    """Phase 2: 数据获取（调用各 fetcher）"""
    logger.info("=" * 50)
    logger.info("Phase 2: Fetcher — 数据获取")
    logger.info("=" * 50)

    availability = plan.get("data_availability", {})
    all_holdings = {}

    # US: SEC 13F
    if availability.get("sec_edgar"):
        try:
            from data_sources.us_13f_fetcher import US13FFetcher
            fetcher = US13FFetcher()
            us_holdings = fetcher.fetch_all_us_holdings()
            if us_holdings:
                all_holdings.update(us_holdings)
                logger.info(f"[Phase 2] SEC EDGAR: {len(us_holdings)}位投资者")
        except Exception as e:
            logger.warning(f"[Phase 2] SEC EDGAR 失败: {e}")

    # CN: tushare
    if availability.get("tushare"):
        try:
            from data_sources.cn_investor_fetcher import CNInvestorFetcher
            fetcher = CNInvestorFetcher()
            cn_holdings = fetcher.fetch_all_cn_holdings()
            if cn_holdings:
                all_holdings.update(cn_holdings)
                logger.info(f"[Phase 2] tushare: {len(cn_holdings)}位投资者")
        except Exception as e:
            logger.warning(f"[Phase 2] tushare 失败: {e}")

    # 补充 fallback
    from data_sources.fallback_data import FALLBACK_HOLDINGS
    us_expected = plan.get("investors", {}).get("US", [])
    cn_expected = plan.get("investors", {}).get("CN", [])

    for name in us_expected + cn_expected:
        if name not in all_holdings and name in FALLBACK_HOLDINGS:
            all_holdings[name] = FALLBACK_HOLDINGS[name]

    logger.info(f"[Phase 2] 持仓汇总: {len(all_holdings)}位投资者")
    return all_holdings


def step3_normalize(holdings: Dict[str, List], repo: Repository):
    """标准化 + 持久化"""
    logger.info("=" * 50)
    logger.info("Phase 2b: Normalizer — 数据标准化 + 持久化")
    logger.info("=" * 50)

    # 标准化（兼容旧 dict 格式）
    normalized = normalize_all_holdings(holdings)

    # 转回 dict 用于评分（兼容旧 ClonerEvaluator）
    dict_holdings = {
        inv: [h.to_dict() for h in h_list]
        for inv, h_list in normalized.items()
    }

    return dict_holdings


def step4_score(holdings: Dict[str, List], week: str) -> Dict:
    """Phase 3: 评分"""
    logger.info("=" * 50)
    logger.info("Phase 3: Scorer — 五维评分")
    logger.info("=" * 50)

    from investor_evaluator import ClonerEvaluator

    evaluator = ClonerEvaluator(holdings)
    result = evaluator.evaluate_all({})  # 价格在 evaluator 内部获取

    scores = result.get("scores", {})
    summary = result.get("summary", {})
    consensus = result.get("consensus_stocks", 0)

    logger.info(f"[Phase 3] 评分完成: {result.get('total_unique_stocks', 0)}只, "
                f"共识 {consensus}只")
    for signal, symbols in summary.items():
        logger.info(f"[Phase 3]   {signal}: {len(symbols)}只")

    return {"scores": scores, "summary": summary, **result}


def step5_validate(raw_scores: Dict, plan: Dict) -> Dict:
    """Phase 4: 数据质量校验"""
    logger.info("=" * 50)
    logger.info("Phase 4: Validator — 数据质量校验")
    logger.info("=" * 50)

    from cloner_harness.validator import WeeklyValidator

    validator = WeeklyValidator(raw_scores, plan)
    report = validator.validate()
    return report


def step6_detect_signals(week: str, scores: Dict,
                         holdings: Dict[str, List],
                         repo: Repository) -> SignalChange:
    """Phase 5: 信号变化检测"""
    logger.info("=" * 50)
    logger.info("Phase 5: Signal Detector — 信号变化检测")
    logger.info("=" * 50)

    from engine.signal_detector import SignalDetector

    detector = SignalDetector(repo)
    signals = detector.detect(week, scores, holdings)
    return signals


def step7_report(raw_scores: Dict, validation_report: Dict,
                 plan: Dict, week: str, week_dir: Path):
    """Phase 6: 周报生成"""
    logger.info("=" * 50)
    logger.info("Phase 6: Reporter — 周报生成")
    logger.info("=" * 50)

    from cloner_harness.reporter import WeeklyReporter

    reporter = WeeklyReporter(raw_scores, validation_report, plan)
    signals = reporter.report(week_dir, DATA_DIR)
    return signals


def step8_notify(week: str, signals: SignalChange, week_dir: Path):
    """Phase 7: 提醒推送"""
    logger.info("=" * 50)
    logger.info("Phase 7: Notifier — 提醒推送")
    logger.info("=" * 50)

    from engine.notifier import Notifier

    notifier = Notifier()
    if notifier.has_any_channel:
        report_path = week_dir / "report.md"
        notifier.notify_weekly(week, signals, report_path)
    else:
        logger.info("[Phase 7] 无提醒渠道配置，跳过")


def run_weekly_task(skip_fetch: bool = False, do_notify: bool = False):
    """
    执行完整的周度评估任务

    Args:
        skip_fetch: 跳过数据获取（调试用）
        do_notify: 运行后发送提醒
    """
    log_file = setup_logging()
    repo = Repository()

    week = get_iso_week()
    week_dir = DATA_DIR / "weekly_reports" / week
    week_dir.mkdir(parents=True, exist_ok=True)

    logger.info("=" * 60)
    logger.info(f"Pabrai Cloner — 周度评估任务启动 — {week}")
    logger.info("=" * 60)

    try:
        # Phase 1: 规划
        plan = step1_plan()

        # Phase 2: 数据获取
        holdings = step2_fetch(plan) if not skip_fetch else {}

        # 标准化 + SQLite 持久化
        raw_scores = {
            "week": week,
            "holdings_by_investor": holdings,
        }
        repo.save_holdings(week, holdings)

        # Phase 3: 评分
        if holdings:
            score_result = step4_score(holdings, week)
            raw_scores.update(score_result)
        else:
            logger.error("无持仓数据，终止")
            return

        # 持久化评分
        repo.save_scores(week, raw_scores.get("scores", {}))

        # Phase 4: 校验
        validation = step5_validate(raw_scores, plan)

        # Phase 5: 信号检测
        signals = step6_detect_signals(week, raw_scores.get("scores", {}),
                                        holdings, repo)
        repo.save_signals(week, signals)

        # Phase 6: 周报
        reporter_signals = step7_report(raw_scores, validation, plan, week, week_dir)

        # Phase 7: 提醒
        if do_notify:
            step8_notify(week, signals, week_dir)

        # ── 完成 ──
        logger.info("=" * 60)
        logger.info(f"Pabrai Cloner — 周度评估完成! ({week})")
        logger.info(f"报告: {week_dir / 'report.md'}")
        logger.info(f"日志: {log_file}")
        logger.info("=" * 60)

        # 控制台摘要
        summary = raw_scores.get("summary", {})
        print("\n" + "=" * 60)
        print(f"Pabrai Cloner — {week} 评估结果")
        print("=" * 60)
        from investor_evaluator import SIGNAL_THRESHOLDS
        for signal_key in ["strong_clone", "active_follow", "watch_wait", "defer"]:
            symbols = summary.get(signal_key, [])
            label = SIGNAL_THRESHOLDS.get(signal_key, {}).get("label", signal_key)
            print(f"  {label}: {len(symbols)}只 — {', '.join(symbols[:5])}")
        print(f"\n信号变化: 升级 {len(signals.signal_upgrade)}, "
              f"降级 {len(signals.signal_downgrade)}, "
              f"新强力 {len(signals.new_strong_clone)}")
        print(f"报告: {week_dir / 'report.md'}")
        print("=" * 60)

    except Exception as e:
        logger.error(f"周度任务失败: {e}", exc_info=True)
        raise

    finally:
        repo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pabrai Cloner 周度评估")
    parser.add_argument("--skip-fetch", action="store_true",
                        help="跳过数据获取（使用已有缓存）")
    parser.add_argument("--notify", action="store_true",
                        help="运行后发送提醒通知")
    args = parser.parse_args()

    run_weekly_task(skip_fetch=args.skip_fetch, do_notify=args.notify)
