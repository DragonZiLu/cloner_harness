"""
validator.py — Phase 3: 数据质量校验器
=====================================
参考 weekly_harness/validator.py 设计

职责（5层校验）：
1. L1 范围检查：D1-D5 各维度得分是否在合理范围
2. L2 交叉验证：同只股票在不同数据源的持仓数据是否一致
3. L3 新鲜度检测：13F 披露日期是否过旧
4. L4 合理性检查：总分>=80 但 D1<12（高评分但低共识，可能异常）
5. L5 数据完整性：是否所有投资者都成功获取到数据
"""

import json
import logging
from datetime import datetime, date
from pathlib import Path
from typing import Dict, List, Any

logger = logging.getLogger(__name__)


class WeeklyValidator:
    """Phase 3: 数据质量校验器"""

    def __init__(self, raw_scores: Dict, plan: Dict):
        self.raw_scores = raw_scores
        self.plan = plan
        self.scores = raw_scores.get("scores", {})
        self.week = raw_scores.get("week", "")

        # 评分维度范围
        self.dim_ranges = {
            "d1_consensus": (0, 25),
            "d2_position_change": (0, 25),
            "d3_concentration": (0, 20),
            "d4_time_decay": (0, 15),
            "d5_valuation": (0, 15),
            "d6_cannibal": (0, 5),
        }

    def _l1_range_check(self) -> List[Dict]:
        """L1: 范围检查"""
        alerts = []
        for symbol, score_data in self.scores.items():
            for dim, (lo, hi) in self.dim_ranges.items():
                val = score_data.get(dim, 0)
                if val < lo or val > hi:
                    alerts.append({
                        "symbol": symbol,
                        "name": score_data.get("name", ""),
                        "field": dim,
                        "value": val,
                        "issue": f"评分超出合理范围 [{lo}, {hi}]",
                        "severity": "error",
                    })
        return alerts

    def _l2_cross_source_check(self) -> List[Dict]:
        """L2: 交叉验证（检查同一股票在持仓数据中的信息一致性）"""
        alerts = []
        holdings = self.raw_scores.get("holdings_by_investor", {})

        # 按 symbol 汇总所有来源的持仓
        symbol_sources = {}
        for investor, inv_holdings in holdings.items():
            for h in inv_holdings:
                sym = h.get("stock_symbol", "")
                if sym not in symbol_sources:
                    symbol_sources[sym] = []
                symbol_sources[sym].append({
                    "investor": investor,
                    "source": h.get("source", "unknown"),
                    "shares": h.get("shares", 0),
                    "portfolio_pct": h.get("portfolio_pct", 0),
                })

        # 对有多来源的股票进行交叉验证
        for sym, sources in symbol_sources.items():
            if len(sources) <= 1:
                continue

            # 检查同一投资者是否出现多次（数据源冲突）
            investors = [s["investor"] for s in sources]
            if len(investors) != len(set(investors)):
                alerts.append({
                    "symbol": sym,
                    "name": "",
                    "field": "cross_source",
                    "value": len(investors) - len(set(investors)),
                    "issue": "同一投资者出现多次，可能存在数据源冲突",
                    "severity": "warning",
                })

        return alerts

    def _l3_freshness_check(self) -> List[Dict]:
        """L3: 新鲜度检测"""
        alerts = []
        today = date.today()
        holdings = self.raw_scores.get("holdings_by_investor", {})

        # 检查每只股票最近披露日期
        for symbol, score_data in self.scores.items():
            d4 = score_data.get("d4_time_decay", 0)

            # 从持仓数据中获取实际披露日期
            latest_filing = ""
            for investor, inv_holdings in holdings.items():
                for h in inv_holdings:
                    if h.get("stock_symbol") == symbol:
                        fd = h.get("filing_date", "")
                        if fd > latest_filing:
                            latest_filing = fd

            if latest_filing:
                try:
                    filing_date = datetime.strptime(str(latest_filing), "%Y-%m-%d").date()
                    delay_days = (today - filing_date).days

                    if delay_days > 90:
                        alerts.append({
                            "symbol": symbol,
                            "name": score_data.get("name", ""),
                            "field": "filing_date",
                            "value": delay_days,
                            "issue": f"13F披露已过{delay_days}天，数据严重过时",
                            "severity": "warning",
                        })
                    elif delay_days > 60:
                        alerts.append({
                            "symbol": symbol,
                            "name": score_data.get("name", ""),
                            "field": "filing_date",
                            "value": delay_days,
                            "issue": f"13F披露已过{delay_days}天，数据较旧",
                            "severity": "info",
                        })
                except ValueError:
                    pass

        return alerts

    def _l4_sanity_check(self) -> List[Dict]:
        """L4: 合理性检查"""
        alerts = []
        for symbol, score_data in self.scores.items():
            total = score_data.get("total_score", 0)
            d1 = score_data.get("d1_consensus", 0)

            # 高分但低共识
            if total >= 80 and d1 < 12:
                alerts.append({
                    "symbol": symbol,
                    "name": score_data.get("name", ""),
                    "field": "total_score",
                    "value": total,
                    "issue": f"高分({total})但低共识(D1={d1})，可能评分异常",
                    "severity": "warning",
                })

            # 低分但高共识
            if total < 50 and d1 >= 18:
                alerts.append({
                    "symbol": symbol,
                    "name": score_data.get("name", ""),
                    "field": "total_score",
                    "value": total,
                    "issue": f"低分({total})但高共识(D1={d1})，可能是时间衰减或估值拖累",
                    "severity": "info",
                })

        return alerts

    def _l5_completeness_check(self) -> List[Dict]:
        """L5: 数据完整性检查"""
        alerts = []

        expected_us = self.plan.get("investors", {}).get("US", [])
        expected_cn = self.plan.get("investors", {}).get("CN", [])

        actual_us = set()
        actual_cn = set()
        holdings = self.raw_scores.get("holdings_by_investor", {})

        # 简化：检查有持仓数据的投资者数量
        us_count = sum(1 for inv in holdings if inv in expected_us)
        cn_count = sum(1 for inv in holdings if inv in expected_cn)

        if us_count < len(expected_us):
            missing = len(expected_us) - us_count
            alerts.append({
                "symbol": "",
                "name": "",
                "field": "data_completeness",
                "value": missing,
                "issue": f"US 投资者数据缺失 {missing} 位",
                "severity": "warning",
            })

        if cn_count < len(expected_cn):
            missing = len(expected_cn) - cn_count
            alerts.append({
                "symbol": "",
                "name": "",
                "field": "data_completeness",
                "value": missing,
                "issue": f"CN 投资者数据缺失 {missing} 位",
                "severity": "warning",
            })

        return alerts

    def _determine_confidence(self, symbol: str, score_data: Dict) -> str:
        """确定单只股票的置信度"""
        # 来自 evaluator 的置信度
        base_confidence = score_data.get("confidence", "medium")

        # 检查是否有告警降低置信度
        for alert in self._all_alerts:
            if alert.get("symbol") == symbol and alert.get("severity") == "warning":
                if base_confidence == "high":
                    base_confidence = "medium"
                elif base_confidence == "medium":
                    base_confidence = "low"

        return base_confidence

    def validate(self) -> Dict[str, Any]:
        """
        执行全部5层校验

        Returns: validation_report 字典
        """
        logger.info(f"[Phase 3] 校验器启动 — 周期: {self.week}")

        # 执行各层校验
        l1_alerts = self._l1_range_check()
        l2_alerts = self._l2_cross_source_check()
        l3_alerts = self._l3_freshness_check()
        l4_alerts = self._l4_sanity_check()
        l5_alerts = self._l5_completeness_check()

        self._all_alerts = l1_alerts + l2_alerts + l3_alerts + l4_alerts + l5_alerts

        # 汇总告警
        all_alerts = self._all_alerts
        error_count = sum(1 for a in all_alerts if a.get("severity") == "error")
        warning_count = sum(1 for a in all_alerts if a.get("severity") == "warning")
        info_count = sum(1 for a in all_alerts if a.get("severity") == "info")

        # 计算置信度
        confidence = {}
        for symbol in self.scores:
            confidence[symbol] = self._determine_confidence(symbol, self.scores[symbol])

        # 置信度统计
        high_count = sum(1 for v in confidence.values() if v == "high")
        medium_count = sum(1 for v in confidence.values() if v == "medium")
        low_count = sum(1 for v in confidence.values() if v == "low")

        # 自验证统计
        self_validation = {
            "cross_source_conflict_count": len(l2_alerts),
            "stale_data_count": len(l3_alerts),
            "missing_valuation_count": sum(
                1 for s in self.scores.values()
                if s.get("d5_valuation", 0) <= 0
            ),
        }

        report = {
            "week": self.week,
            "timestamp": datetime.now().isoformat(),
            "alerts": all_alerts,
            "confidence": confidence,
            "confidence_summary": {
                "high": high_count,
                "medium": medium_count,
                "low": low_count,
            },
            "self_validation": self_validation,
            "alert_summary": {
                "error": error_count,
                "warning": warning_count,
                "info": info_count,
                "total": len(all_alerts),
            },
        }

        logger.info(f"[Phase 3] 校验完成 — 告警: {len(all_alerts)}条 "
                     f"(error={error_count}, warning={warning_count}, info={info_count})")
        logger.info(f"[Phase 3] 置信度: high={high_count}, medium={medium_count}, low={low_count}")

        return report

    def save_validation(self, report: Dict, output_dir: Path):
        """保存 validation_report.json"""
        artifacts_dir = output_dir / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        report_path = artifacts_dir / "validation_report.json"
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        logger.info(f"[Phase 3] 保存 validation_report.json → {report_path}")
        return report_path


# 延迟导入（避免循环依赖）
from investor_evaluator import INVESTORS
