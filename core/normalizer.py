"""
core/normalizer.py — 数据标准化层
==================================
职责: 将各数据源的异构输出统一转换为 Holding 模型。

输入:
  - SEC 13F fetcher → 标准 Holding
  - tushare fetcher → 标准 Holding
  - fallback data → 标准 Holding

输出: 统一 Holding 列表，兼容旧 dict 格式
"""

import logging
from typing import Dict, List, Any, Optional

from core.models import Holding

logger = logging.getLogger(__name__)


class HoldingNormalizer:
    """持仓数据标准化器"""

    @staticmethod
    def normalize_sec_13f(raw_holdings: List[Dict], investor: str,
                           fund_name: str = "", filing_date: str = "",
                           quarter_end: str = "") -> List[Holding]:
        """
        标准化 SEC 13F 输出

        SEC 13F fetcher 输出格式:
        {
            "stock_symbol": str,   # CUSIP 或 ticker
            "stock_name": str,
            "shares": int,
            "value_usd": int,      # 已 *1000
            "change_type": "hold",
            "change_pct": 0.0,
            "source": "sec_edgar",
            "cusip": str,
        }
        """
        result = []
        for h in raw_holdings:
            cusip = h.get("cusip", "")
            symbol = h.get("stock_symbol", "")

            # SEC 13F 数据源无持仓比例，用市值估算
            total_value = 0

            holding = Holding(
                investor=investor,
                stock_symbol=symbol,
                stock_name=h.get("stock_name", ""),
                market="US",
                cusip=cusip,
                shares=h.get("shares", 0),
                value_usd=h.get("value_usd", 0),
                portfolio_pct=h.get("portfolio_pct", 0.0),
                change_type=h.get("change_type", "hold"),
                change_pct=h.get("change_pct", 0.0),
                filing_date=filing_date,
                quarter_end=quarter_end,
                source="sec_edgar",
                confidence="high" if symbol and not _is_cusip(symbol) else "medium",
            )
            result.append(holding)
        return result

    @staticmethod
    def normalize_tushare(raw_holdings: List[Dict], investor: str) -> List[Holding]:
        """
        标准化 tushare 输出

        tushare fetcher 输出格式:
        {
            "stock_symbol": "600519.SH",
            "stock_name": "贵州茅台",
            "shares": int,
            "value_cny": int,
            "portfolio_pct": float,
            "change_type": "increase",
            "source": "tushare_top10",
            "filing_date": "2026-03-31",
        }
        """
        result = []
        for h in raw_holdings:
            # CNY → USD 估算汇率
            value_cny = h.get("value_cny", h.get("value_usd", 0))
            value_usd = int(value_cny / 7.2) if value_cny else 0

            holding = Holding(
                investor=investor,
                stock_symbol=h.get("stock_symbol", ""),
                stock_name=h.get("stock_name", ""),
                market="CN",
                shares=h.get("shares", 0),
                value_usd=value_usd,
                portfolio_pct=h.get("portfolio_pct", 0.0),
                change_type=h.get("change_type", "hold"),
                change_pct=h.get("change_pct", 0.0),
                filing_date=h.get("filing_date", ""),
                quarter_end=h.get("quarter_end", ""),
                source=h.get("source", "tushare"),
                confidence="high",
            )
            result.append(holding)
        return result

    @staticmethod
    def normalize_fallback(raw_holdings: List[Dict], investor: str) -> List[Holding]:
        """标准化 fallback 数据"""
        result = []
        for h in raw_holdings:
            holding = Holding(
                investor=investor,
                stock_symbol=h.get("stock_symbol", ""),
                stock_name=h.get("stock_name", ""),
                market=h.get("market", "US"),
                cusip=h.get("cusip", ""),
                shares=h.get("shares", 0),
                value_usd=h.get("value_usd", 0),
                portfolio_pct=h.get("portfolio_pct", 0.0),
                change_type=h.get("change_type", "hold"),
                change_pct=h.get("change_pct", 0.0),
                filing_date=h.get("filing_date", ""),
                quarter_end=h.get("quarter_end", ""),
                source="fallback",
                confidence="low",
                avg_cost=h.get("avg_cost"),
                current_price=h.get("current_price"),
            )
            result.append(holding)
        return result

    @staticmethod
    def to_dict_list(holdings: List[Holding]) -> List[Dict]:
        """Holding → dict（兼容旧代码）"""
        return [h.to_dict() for h in holdings]

    @staticmethod
    def from_any(data: Any, investor: str, source_type: str = "unknown") -> List[Holding]:
        """
        自动识别数据源类型并标准化

        Args:
            data: 原始数据（dict 列表或 Holding 列表）
            investor: 投资者名称
            source_type: 数据源类型提示
        """
        if not data:
            return []

        # 已经是 Holding 列表
        if data and isinstance(data[0], Holding):
            return data

        # 从 source 字段推断
        sample = data[0] if isinstance(data[0], dict) else {}
        actual_source = sample.get("source", source_type)

        if "sec_edgar" in actual_source:
            return HoldingNormalizer.normalize_sec_13f(data, investor)
        elif "tushare" in actual_source:
            return HoldingNormalizer.normalize_tushare(data, investor)
        elif "fallback" in actual_source:
            return HoldingNormalizer.normalize_fallback(data, investor)
        else:
            # 通用标准化：直接用 Holding.from_dict
            return [Holding.from_dict(
                {**h, "investor": investor, "source": h.get("source", source_type)}
            ) for h in data]


def _is_cusip(symbol: str) -> bool:
    """判断是否是 CUSIP（9位字母数字混合）"""
    return bool(
        symbol and len(symbol) == 9
        and any(c.isalpha() for c in symbol)
        and any(c.isdigit() for c in symbol)
    )


def normalize_all_holdings(
    raw_holdings: Dict[str, List[Dict]],
    source_hints: Optional[Dict[str, str]] = None,
) -> Dict[str, List[Holding]]:
    """
    批量标准化所有投资者的持仓

    Args:
        raw_holdings: {investor_name: [holding dict, ...]}
        source_hints: {investor_name: "sec_edgar"|"tushare"|"fallback"}

    Returns:
        {investor_name: [Holding, ...]}
    """
    normalizer = HoldingNormalizer()
    result = {}

    for investor, holdings in raw_holdings.items():
        source = (source_hints or {}).get(investor, "unknown")
        result[investor] = normalizer.from_any(holdings, investor, source)

    return result
