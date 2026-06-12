"""
银行股专项数据获取 — 从 tushare 提取银行股估值+质量指标

获取指标：
  daily_basic   → pb, pe, dv_ratio (股息率), total_mv
  fina_indicator → roe_yearly, roa, debt_to_assets
  balancesheet  → total_equity, total_assets

用法:
  fetcher = BankDataFetcher()
  data = fetcher.get_bank_data("601398.SH")
  all_data = fetcher.get_all_banks()
"""

import time
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional, List, Any

logger = logging.getLogger(__name__)


class BankDataFetcher:
    """银行股专项数据获取器"""

    def __init__(self):
        self._pro = None
        self._init_tushare()

    def _init_tushare(self):
        try:
            from data_sources.cn_investor_fetcher import CNInvestorFetcher
            f = CNInvestorFetcher()
            self._pro = f.pro
            self._name_map = {}  # ts_code → 中文名缓存
        except Exception as e:
            logger.warning(f"tushare 初始化失败: {e}")
            self._pro = None

    @property
    def pro(self):
        return self._pro

    def is_available(self) -> bool:
        return self._pro is not None

    # ── 单只银行股 ──
    def get_bank_data(self, ts_code: str) -> Optional[Dict]:
        """
        获取单只银行股的完整估值数据

        Returns: {
            "pb": float, "pe": float, "dividend_yield": float,
            "roe": float, "roa": float, "total_mv": float,
            "debt_ratio": float, "national_team_held": bool,
        }
        """
        if not self._pro:
            return None

        try:
            # 往回找最近交易日（tushare daily_basic 有 T+1 延迟）
            check_date = datetime.now()
            db = None
            for _ in range(10):
                date_str = check_date.strftime("%Y%m%d")
                db = self._safe_call(
                    self._pro.daily_basic,
                    ts_code=ts_code, trade_date=date_str,
                    fields="ts_code,trade_date,close,pe,pb,total_mv,dv_ratio"
                )
                if db is not None and not db.empty:
                    break
                check_date -= timedelta(days=1)

            pb = pe = div_yield = total_mv = None
            if db is not None and not db.empty:
                row = db.iloc[0]
                pb = float(row.get("pb", 0) or 0)
                pe = float(row.get("pe", 0) or 0)
                div_yield = float(row.get("dv_ratio", 0) or 0)
                total_mv = float(row.get("total_mv", 0) or 0) / 1e8  # 转亿

            # 2. fina_indicator: roe_yearly, roa, debt_to_assets
            latest_q = self._latest_quarter()
            fi = self._safe_call(
                self._pro.fina_indicator,
                ts_code=ts_code, period=latest_q,
            )
            roe = roa = debt_ratio = None
            if fi is not None and not fi.empty:
                row = fi.iloc[0]
                roe = float(row.get("roe_yearly", 0) or 0)  # roe_yearly 已年化
                if roe == 0:
                    roe = float(row.get("roe", 0) or 0) * 4  # Q1 roe 需年化
                roa = float(row.get("roa", 0) or 0)
                debt_ratio = float(row.get("debt_to_assets", 0) or 0)

            # 3. 国家队持有判断
            national_team = self._check_national_team(ts_code)

            return {
                "pb": pb,
                "pe": pe,
                "dividend_yield": div_yield,
                "roe": roe,
                "roa": roa,
                "total_mv": total_mv,
                "debt_ratio": debt_ratio,
                "national_team_held": national_team,
                "interest_rate_env": "low",
                "style_env": "value",
            }
        except Exception as e:
            logger.warning(f"获取 {ts_code} 银行数据失败: {e}")
            return None

    # ── 批量获取 ──
    def get_all_banks(self, symbols: List[str] = None) -> Dict[str, Dict]:
        """
        批量获取银行股数据

        Args:
            symbols: 股票代码列表，默认使用 BANK_STOCKS 全部

        Returns: {ts_code: bank_data_dict, ...}
        """
        from .bank_evaluator import BANK_STOCKS

        if symbols is None:
            symbols = list(BANK_STOCKS.keys())

        result = {}
        for i, ts_code in enumerate(symbols):
            if i > 0:
                time.sleep(0.2)  # tushare 限流
            data = self.get_bank_data(ts_code)
            if data:
                result[ts_code] = data
                logger.info(f"[Bank] {ts_code}: PB={data['pb']:.2f} PE={data['pe']:.1f} 股息率={data['dividend_yield']:.1f}% ROE={data['roe']:.1f}%")

        logger.info(f"[Bank] 获取完成: {len(result)}/{len(symbols)} 只")
        return result

    # ── 辅助 ──
    def _safe_call(self, func, **kwargs):
        try:
            return func(**kwargs)
        except Exception as e:
            logger.debug(f"tushare call failed: {e}")
            return None

    def _latest_quarter(self) -> str:
        now = datetime.now()
        q = (now.month - 1) // 3
        last_q_end = datetime(now.year, q * 3 + 1, 1) - timedelta(days=1)
        return last_q_end.strftime("%Y%m%d")

    def _check_national_team(self, ts_code: str) -> bool:
        """检查是否有国家队持仓"""
        try:
            from data_sources.cn_investor_fetcher import CNInvestorFetcher
            f = CNInvestorFetcher()
            holders = f.get_top10_holders(ts_code)
            nt_keywords = ["汇金", "证金", "社保基金", "国新"]
            for h in holders:
                name = h.get("holder_name", "")
                for kw in nt_keywords:
                    if kw in name:
                        return True
        except Exception:
            pass
        return False
