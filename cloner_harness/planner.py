"""
planner.py — Phase 1: 评估规划器
================================
参考 weekly_harness/planner.py 设计

职责：
1. 加载 criteria.json 配置
2. 确定 INVESTORS 列表
3. 检查各数据源可用性
4. 确定本周评估范围
5. 输出 weekly_plan.json
"""

import json
import logging
from datetime import datetime, date
from pathlib import Path
from typing import Dict, Any

import requests

from config.settings import CRITERIA_PATH, sec_cfg
from investor_evaluator import INVESTORS

logger = logging.getLogger(__name__)


class WeeklyPlanner:
    """Phase 1: 评估规划器"""

    def __init__(self):
        self.criteria = self._load_criteria()
        self.today = date.today()

    def _load_criteria(self) -> Dict:
        """加载评分标准配置"""
        try:
            with open(CRITERIA_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"criteria.json 加载失败: {e}")
            return {}

    def _check_data_sources(self) -> Dict[str, bool]:
        """检查各数据源可用性"""
        availability = {
            "sec_edgar": False,
            "dataroma": False,
            "whalewisdom": False,
            "tushare": False,
            "eastmoney": False,
        }

        # 检查 SEC EDGAR
        try:
            resp = requests.get(
                f"{sec_cfg.base_url}/submissions/CIK0001067983.json",
                headers={"User-Agent": sec_cfg.user_agent},
                timeout=10,
            )
            availability["sec_edgar"] = resp.status_code == 200
        except Exception:
            pass

        # 检查 tushare
        try:
            from config.settings import tushare_cfg
            availability["tushare"] = bool(tushare_cfg.token)
        except Exception:
            pass

        # 其他数据源默认不可用（需具体 API key）
        availability["dataroma"] = False
        availability["whalewisdom"] = False
        availability["eastmoney"] = False

        return availability

    def _determine_iso_week(self) -> str:
        """确定 ISO 周号"""
        return self.today.isocalendar()[0], self.today.isocalendar()[1]

    def plan(self) -> Dict[str, Any]:
        """
        执行规划，生成 weekly_plan

        Returns: weekly_plan 字典
        """
        year, week = self._determine_iso_week()
        iso_week = f"{year}-W{week:02d}"

        logger.info(f"[Phase 1] 规划器启动 — 评估周期: {iso_week}")

        # 检查数据源
        availability = self._check_data_sources()
        available_sources = [k for k, v in availability.items() if v]
        logger.info(f"[Phase 1] 可用数据源: {', '.join(available_sources) or '无(将使用fallback)'}")

        # 确定投资者列表
        us_investors = list(INVESTORS.get("US", {}).keys())
        cn_investors = list(INVESTORS.get("CN", {}).keys())

        logger.info(f"[Phase 1] US 投资者: {len(us_investors)}位")
        logger.info(f"[Phase 1] CN 投资者: {len(cn_investors)}位")

        # 生成计划
        plan = {
            "week": iso_week,
            "date": str(self.today),
            "investors": {
                "US": us_investors,
                "CN": cn_investors,
            },
            "data_sources": {
                "US": ["sec_edgar", "dataroma", "whalewisdom", "fallback"],
                "CN": ["tushare", "eastmoney", "fallback"],
            },
            "data_availability": availability,
            "evaluation_config": {
                "scoring_version": self.criteria.get("version", "1.0"),
                "consensus_threshold": self.criteria.get("consensus_rules", {}).get(
                    "min_investors_for_clone", 3
                ),
                "filing_freshness_days": 90,
                "validation_enabled": True,
            },
            "timestamp": datetime.now().isoformat(),
        }

        logger.info(f"[Phase 1] 规划完成 — 周期 {iso_week}")
        return plan

    def save_plan(self, plan: Dict, output_dir: Path):
        """保存 weekly_plan.json"""
        artifacts_dir = output_dir / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        plan_path = artifacts_dir / "weekly_plan.json"
        with open(plan_path, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)

        logger.info(f"[Phase 1] 保存 weekly_plan.json → {plan_path}")
        return plan_path
