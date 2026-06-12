"""
cn_investor_fetcher.py — A 股机构持仓数据获取器
=================================================
数据源降级链：
  Primary   → tushare Pro API (fund_portfolio + top10_holders + hk_hold + daily_basic)
  Secondary → 东方财富数据中心（待接入）
  Fallback  → fallback_data.py

注意：tushare 接口权限限制
  - fund_portfolio: 可用（公募基金前十大重仓股）
  - top10_holders: 可用（个股前十大股东，反向查找机构）
  - hk_hold: 可用（北向资金持仓，外资共识信号）
  - daily_basic: 可用（价格/市值数据）
  - fund_hold: 不可用（积分不足）
  - institution_detail: 不可用（积分不足）
"""

import time
import logging
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import tushare as ts

from config.settings import tushare_cfg
from investor_evaluator import INVESTORS

logger = logging.getLogger(__name__)

# ── 财务报表 TTM 期间计算 ──────────────────────────
def _get_ttm_periods() -> List[str]:
    """
    返回最近 4 个季度报告的期间码（用于现金流 TTM 汇总）
    
    规则：按当前日期推断最新可获取的报告期，往前推 3 个季度
    返回格式: ["20260331", "20251231", "20250930", "20250630"]
    """
    today = date.today()
    year = today.year
    month = today.month
    
    # 确定最新可获取的季度末日期（假设报告已披露完成）
    if month <= 4:
        latest_year = year - 1
        latest_q = 4
    elif month <= 8:
        latest_year = year
        latest_q = 1
    elif month <= 10:
        latest_year = year
        latest_q = 2
    else:
        latest_year = year
        latest_q = 3
    
    # 季度末月日 → period 格式 (MMDD)
    q_end_month = {1: 331, 2: 630, 3: 930, 4: 1231}
    
    periods = []
    y, q = latest_year, latest_q
    for _ in range(4):
        end_day = q_end_month[q]
        if q == 4:
            periods.append(f"{y}{end_day}")  # 1231
        else:
            periods.append(f"{y}0{end_day}" if end_day < 1000 else f"{y}{end_day}")
        # 往前推一个季度
        q -= 1
        if q == 0:
            q = 4
            y -= 1
    
    return periods

def _get_latest_period() -> str:
    """返回最新可获取的报告期"""
    periods = _get_ttm_periods()
    return periods[0] if periods else ""


# ═══════════════════════════════════════════════════════════
# A 股投资者 → tushare 基金代码映射
# ═══════════════════════════════════════════════════════════
# 只有公募基金才能通过 tushare 查询，私募基金需用 top10_holders 反向查找

CN_FUND_CODES = {
    "睿远基金-傅鹏博": {
        "fund_codes": ["007119.OF"],  # 睿远成长价值A
        "manager": "傅鹏博",
    },
    "睿远基金-赵枫": {
        "fund_codes": ["007159.OF"],  # 睿远均衡3年
        "manager": "赵枫",
    },
    "易方达-张坤": {
        "fund_codes": ["005827.OF", "110011.OF", "009342.OF"],
        "manager": "张坤",
    },
    "中欧-葛兰": {
        "fund_codes": ["003095.OF", "006228.OF"],
        "manager": "葛兰",
    },
    "兴全-谢治宇": {
        "fund_codes": ["011338.OF"],
        "manager": "谢治宇",
    },
    # 以下为私募/外资，无 tushare 基金代码，通过 top10_holders 反向查找
    # "高瓴资本": 私募，无公募代码
    # "淡水泉": 私募，无公募代码
    # "高毅资产-邓晓峰": 私募，无公募代码
    # "高毅资产-冯柳": 私募，无公募代码
    # "景林资产": 私募，无公募代码
    # "东方港湾": 私募，无公募代码
}


# ═══════════════════════════════════════════════════════════
# 需要通过 top10_holders 反向查找的 A 股蓝筹股
# ═══════════════════════════════════════════════════════════
# 这些是 fallback_data 中出现的 A 股标的，用于反向查找哪些机构持有

REVERSE_LOOKUP_STOCKS = [
    # 白酒消费
    "600519.SH",  # 贵州茅台
    "000858.SZ",  # 五粮液
    # 银行
    "600036.SH",  # 招商银行
    "601398.SH",  # 工商银行
    "601288.SH",  # 农业银行
    "601939.SH",  # 建设银行
    "601988.SH",  # 中国银行
    # 保险
    "601318.SH",  # 中国平安
    "601628.SH",  # 中国人寿
    # 央企/能源
    "600028.SH",  # 中国石化
    "601857.SH",  # 中国石油
    "600900.SH",  # 长江电力
    # 制造/科技
    "000333.SZ",  # 美的集团
    "600276.SH",  # 恒瑞医药
    "002415.SZ",  # 海康威视
    # 券商
    "600030.SH",  # 中信证券
]


class CNInvestorFetcher:
    """A 股机构持仓数据获取器"""

    def __init__(self):
        self.pro = None
        self._init_tushare()

    def _init_tushare(self):
        """初始化 tushare Pro API"""
        if tushare_cfg.token:
            try:
                ts.set_token(tushare_cfg.token)
                self.pro = ts.pro_api()
                logger.info("tushare Pro API 初始化成功")
            except Exception as e:
                logger.warning(f"tushare 初始化失败: {e}")
                self.pro = None
        else:
            logger.warning("未设置 TUSHARE_TOKEN，A 股数据将使用 fallback")

    # ── tushare 接口封装 ───────────────────────────
    def _safe_call(self, func, **kwargs) -> Optional[object]:
        """安全的 tushare API 调用，含重试"""
        if not self.pro:
            return None

        for attempt in range(tushare_cfg.max_retries):
            try:
                time.sleep(0.3)
                result = func(**kwargs)
                return result
            except Exception as e:
                wait = tushare_cfg.retry_delay * (attempt + 1)
                logger.warning(f"tushare 调用失败(第{attempt+1}次): {e}, 等待{wait}s")
                time.sleep(wait)

        return None

    # ── 1. 公募基金持仓（fund_portfolio）──────────
    def get_fund_portfolio(self, ts_code: str) -> List[Dict]:
        """
        获取公募基金前十大重仓股

        Args:
            ts_code: 基金代码，如 "007119.OF"

        Returns: [Holding, ...]
        """
        if not self.pro:
            return []

        df = self._safe_call(self.pro.fund_portfolio, ts_code=ts_code)
        if df is None or df.empty:
            return []

        # 取最新一期
        latest_end = df["end_date"].max()
        latest_hold = df[df["end_date"] == latest_end]

        # 同时取上一期用于变动检测
        all_ends = sorted(df["end_date"].unique(), reverse=True)
        prev_end = all_ends[1] if len(all_ends) > 1 else None
        prev_hold = df[df["end_date"] == prev_end] if prev_end else None

        # 构建上期持仓索引 {symbol: (amount, stk_mkv_ratio)}
        prev_index = {}
        if prev_hold is not None and not prev_hold.empty:
            for _, r in prev_hold.iterrows():
                sym = r.get("symbol", "")
                if sym:
                    prev_index[sym] = (r.get("amount", 0), r.get("stk_mkv_ratio", 0))

        # 查基金名
        fund_name = ts_code
        try:
            df_basic = self._safe_call(self.pro.fund_basic, ts_code=ts_code)
            if df_basic is not None and not df_basic.empty:
                fund_name = df_basic.iloc[0].get("name", ts_code)
        except Exception:
            pass

        holdings = []
        for _, row in latest_hold.iterrows():
            symbol = row.get("symbol", "")
            amount = row.get("amount", 0)
            stk_mkv_ratio = row.get("stk_mkv_ratio", 0)

            # 变动检测
            change_type = "hold"
            change_pct = 0.0
            if symbol in prev_index:
                prev_amount, _ = prev_index[symbol]
                if prev_amount > 0:
                    change_pct = ((amount - prev_amount) / prev_amount) * 100
                    if change_pct > 10:
                        change_type = "increase"
                    elif change_pct < -10:
                        change_type = "decrease"
                    else:
                        change_type = "hold"
            else:
                # 上期没有，可能是新买
                change_type = "new_buy"

            # 补全 ts_code 格式（symbol 是6位数字，需要加后缀）
            full_symbol = self._ensure_ts_code(symbol)

            holdings.append({
                "investor": fund_name,
                "stock_symbol": full_symbol,
                "stock_name": "",  # 后续通过 daily_basic 补充
                "market": "CN",
                "shares": int(amount * 100) if amount else 0,  # 股数
                "value_usd": float(row.get("mkv", 0)),  # 市值（人民币）
                "portfolio_pct": round(float(stk_mkv_ratio), 1),
                "change_type": change_type,
                "change_pct": round(change_pct, 1),
                "filing_date": latest_end,
                "quarter_end": latest_end,
                "source": "tushare_fund_portfolio",
            })

        return holdings

    def _ensure_ts_code(self, symbol: str) -> str:
        """确保 symbol 是完整的 ts_code 格式"""
        if "." in symbol:
            return symbol

        # 根据代码规则判断后缀
        if symbol.startswith("6"):
            return f"{symbol}.SH"
        elif symbol.startswith("0") or symbol.startswith("3"):
            return f"{symbol}.SZ"
        elif symbol.startswith("4") or symbol.startswith("8"):
            return f"{symbol}.BJ"
        elif symbol.startswith("1") or symbol.startswith("5"):
            return f"{symbol}.SZ"  # ETF/基金
        else:
            return f"{symbol}.SZ"

    # ── 2. 个股前十大股东（top10_holders）──────────
    def get_top10_holders(self, ts_code: str) -> List[Dict]:
        """
        获取前十大股东（反向视角：哪些机构持有某只股票）

        Args:
            ts_code: 股票代码

        Returns: [holder_info, ...]
        """
        if not self.pro:
            return []

        df = self._safe_call(self.pro.top10_holders, ts_code=ts_code)
        if df is None or df.empty:
            return []

        # 取最新一期
        latest_end = df["end_date"].max()
        latest = df[df["end_date"] == latest_end]

        holders = []
        for _, row in latest.iterrows():
            holders.append({
                "holder_name": row.get("holder_name", ""),
                "hold_ratio": float(row.get("hold_ratio", 0)),
                "hold_change": row.get("hold_change", 0),
                "ann_date": str(row.get("ann_date", "")),
                "end_date": str(latest_end),
            })

        return holders

    # ── 3. 北向资金持仓（hk_hold）──────────────────
    def get_hk_hold(self, ts_code: str = None) -> List[Dict]:
        """
        获取北向资金持仓数据（外资共识信号）

        Args:
            ts_code: 股票代码（可选，为空则返回全部）

        Returns: [hk_hold_info, ...]
        """
        if not self.pro:
            return []

        kwargs = {}
        if ts_code:
            kwargs["ts_code"] = ts_code
        else:
            # 限制返回条数，取最新数据
            kwargs["trade_date"] = date.today().strftime("%Y%m%d")

        df = self._safe_call(self.pro.hk_hold, **kwargs)
        if df is None or df.empty:
            return []

        holdings = []
        for _, row in df.head(50).iterrows():  # 限制50条
            holdings.append({
                "ts_code": row.get("ts_code", ""),
                "vol": row.get("vol", 0),
                "ratio": row.get("ratio", 0),
                "trade_date": str(row.get("trade_date", "")),
            })

        return holdings

    # ── 4. 价格/市值数据（daily_basic）────────────
    def get_stock_price(self, ts_code: str) -> Optional[float]:
        """获取 A 股最新收盘价"""
        if not self.pro:
            return None

        df = self._safe_call(
            self.pro.daily_basic,
            ts_code=ts_code,
            fields="ts_code,close,total_mv"
        )
        if df is not None and not df.empty:
            return float(df.iloc[0]["close"])
        return None

    def get_stock_info(self, ts_code: str) -> Optional[Dict]:
        """获取 A 股价格+市值信息"""
        if not self.pro:
            return None

        df = self._safe_call(
            self.pro.daily_basic,
            ts_code=ts_code,
            fields="ts_code,close,total_mv,turnover_rate,pe,pb"
        )
        if df is not None and not df.empty:
            row = df.iloc[0]
            return {
                "ts_code": row.get("ts_code", ""),
                "close": float(row.get("close", 0)),
                "total_mv": float(row.get("total_mv", 0)),
                "turnover_rate": float(row.get("turnover_rate", 0)) if row.get("turnover_rate") else None,
                "pe": float(row.get("pe", 0)) if row.get("pe") else None,
                "pb": float(row.get("pb", 0)) if row.get("pb") else None,
            }
        return None

    # ── 5. A 股财务数据获取（D5 回本年数估值）──
    def get_stock_financials(self, ts_code: str) -> Optional[Dict]:
        """
        获取 A 股财务数据：EV, FCF_TTM, MarketCap（用于 D5 回本年数估值）

        tushare 数据源与计算逻辑：
          daily_basic → total_mv（万元）→ ×10000 转为元
          balancesheet → total_liab（负债合计）, money_cap（货币资金）
          cashflow → n_cashflow_act（经营CF）, c_pay_acq_const_fiolta（购建固定资产支出）

          帕伯莱公式:
            EV = Market_Cap + Total_Liabilities - Cash
            FCF_TTM = SUM(最近4季度 经营CF - Capex)

        Args:
            ts_code: 股票代码，如 "600519.SH"

        Returns:
            {"ev", "fcf_ttm", "market_cap", "total_cash", "total_debt"} or None
            所有金额统一为 元（RMB）
        """
        if not self.pro:
            return None

        # ── 步骤1: 市值 (daily_basic, 单位: 万元 → 转为元) ──
        info = self.get_stock_info(ts_code)
        if not info:
            logger.debug(f"[tushare fin] {ts_code}: 无法获取 basic_info")
            return None
        market_cap_wan = info.get("total_mv", 0)
        if market_cap_wan <= 0:
            logger.debug(f"[tushare fin] {ts_code}: 市值为0或缺失")
            return None
        market_cap = market_cap_wan * 1_0000  # 万元 → 元

        # ── 步骤2: 资产负债表 (最新季度, 单位: 元) ──
        latest_period = _get_latest_period()
        bs = self._safe_call(
            self.pro.balancesheet,
            ts_code=ts_code,
            period=latest_period,
            fields="ts_code,total_liab,money_cap,total_cur_assets,"
                   "goodwill,accounts_receiv,total_hldr_eqy_exc_min_int,"
                   "total_assets,total_cur_liab"
        )
        if bs is None or bs.empty:
            logger.debug(f"[tushare fin] {ts_code}: 无法获取资产负债表 (period={latest_period})")
            return None

        total_liab = float(bs.iloc[0].get("total_liab", 0) or 0)
        money_cap = float(bs.iloc[0].get("money_cap", 0) or 0)
        current_assets = float(bs.iloc[0].get("total_cur_assets", 0) or 0)
        goodwill = float(bs.iloc[0].get("goodwill", 0) or 0)
        accounts_receivable = float(bs.iloc[0].get("accounts_receiv", 0) or 0)
        total_equity = float(bs.iloc[0].get("total_hldr_eqy_exc_min_int", 0) or 0)
        total_assets = float(bs.iloc[0].get("total_assets", 0) or 0)
        total_cur_liab = float(bs.iloc[0].get("total_cur_liab", 0) or 0)

        # ── 步骤3: 企业价值 EV（统一为元）─
        ev = market_cap + total_liab - money_cap
        if ev <= 0:
            logger.debug(f"[tushare fin] {ts_code}: EV ≤ 0, 跳过")
            return None

        # ── 步骤4: 自由现金流 TTM（最近4季度汇总）─
        # tushare cashflow 中各字段均为正数绝对值，FCF = 经营CF - Capex
        ttm_periods = _get_ttm_periods()
        fcf_ttm = 0.0
        oper_cf_ttm = 0.0
        cf_success = 0

        for period in ttm_periods:
            cf = self._safe_call(
                self.pro.cashflow,
                ts_code=ts_code,
                period=period,
                fields="ts_code,n_cashflow_act,c_pay_acq_const_fiolta"
            )
            if cf is not None and not cf.empty:
                row = cf.iloc[0]
                ocf = float(row.get("n_cashflow_act", 0) or 0)
                # tushare 中 c_pay_acq_const_fiolta 为正数（支出的绝对值）
                capex = float(row.get("c_pay_acq_const_fiolta", 0) or 0)
                fcf_ttm += (ocf - capex)
                oper_cf_ttm += ocf
                cf_success += 1

        if cf_success == 0:
            logger.debug(f"[tushare fin] {ts_code}: 无法获取任何季度现金流数据")
            return None

        if fcf_ttm <= 0:
            logger.debug(f"[tushare fin] {ts_code}: FCF_TTM ≤ 0 ({fcf_ttm/1e8:.1f}亿)，不参与回本年数估值")
            return None

        # ── 步骤5: 利润表 TTM（净利润 + 营收 + 成本）─
        net_income_ttm = 0.0
        revenue_ttm = 0.0
        total_cogs_ttm = 0.0
        inc_success = 0

        for period in ttm_periods:
            inc = self._safe_call(
                self.pro.income,
                ts_code=ts_code,
                period=period,
                fields="ts_code,n_income,revenue,total_cogs"
            )
            if inc is not None and not inc.empty:
                row = inc.iloc[0]
                net_income_ttm += float(row.get("n_income", 0) or 0)
                revenue_ttm += float(row.get("revenue", 0) or 0)
                total_cogs_ttm += float(row.get("total_cogs", 0) or 0)
                inc_success += 1

        logger.debug(f"[tushare fin] {ts_code}: EV={(ev/1e8):.1f}亿, "
                     f"FCF_TTM={(fcf_ttm/1e8):.1f}亿, "
                     f"payback={(ev/fcf_ttm):.1f}年 "
                     f"(市值{(market_cap/1e8):.1f}亿, 负债{(total_liab/1e8):.1f}亿, "
                     f"现金{(money_cap/1e8):.1f}亿, 现金流{cf_success}/4季度, "
                     f"营收{(revenue_ttm/1e8):.1f}亿, 净利{(net_income_ttm/1e8):.1f}亿)")

        return {
            "ev": ev,
            "fcf_ttm": fcf_ttm,
            "market_cap": market_cap,
            "total_cash": money_cap,
            "total_debt": total_liab,
            "total_current_assets": current_assets,
            # 风控字段
            "oper_cf_ttm": oper_cf_ttm,
            "net_income_ttm": net_income_ttm,
            "goodwill": goodwill,
            "accounts_receivable": accounts_receivable,
            "total_equity": total_equity,
            "total_assets": total_assets,
            "total_cur_liab": total_cur_liab,
            # 盈利质量
            "revenue_ttm": revenue_ttm,
            "total_cogs_ttm": total_cogs_ttm,
        }

    def get_stock_name(self, ts_code: str) -> str:
        """通过 tushare 获取股票名称"""
        if not self.pro:
            return ""

        try:
            df = self._safe_call(self.pro.stock_basic, ts_code=ts_code, fields="ts_code,name")
            if df is not None and not df.empty:
                return df.iloc[0].get("name", "")
        except Exception:
            pass
        return ""

    def get_stock_industry(self, ts_code: str) -> str:
        """通过 tushare 获取行业分类"""
        if not self.pro:
            return ""
        try:
            df = self._safe_call(self.pro.stock_basic, ts_code=ts_code,
                                 fields="ts_code,industry")
            if df is not None and not df.empty:
                return df.iloc[0].get("industry", "") or ""
        except Exception:
            pass
        return ""

    def get_buyback_3yr(self, ts_code: str) -> Optional[Dict]:
        """
        获取近3年回购数据，计算回购率

        tushare 回购数据:
          repurchase(ts_code, start_date, end_date) → vol(股), amount(元)

        Returns: {buyback_3yr_pct, total_buyback_amount, total_buyback_vol} or None
        """
        if not self.pro:
            return None

        from datetime import timedelta
        today = date.today()
        three_years_ago = (today - timedelta(days=365 * 3)).strftime("%Y%m%d")
        today_str = today.strftime("%Y%m%d")

        try:
            df = self._safe_call(
                self.pro.repurchase,
                ts_code=ts_code,
                start_date=three_years_ago,
                end_date=today_str,
                fields="ts_code,vol,amount"
            )
            if df is None or df.empty:
                return {"buyback_3yr_pct": 0, "total_buyback_amount": 0, "total_buyback_vol": 0}

            total_vol = float(df["vol"].sum())
            total_amount = float(df["amount"].sum())

            if total_vol <= 0:
                return {"buyback_3yr_pct": 0, "total_buyback_amount": 0, "total_buyback_vol": 0}

            # 获取总股本（daily_basic 单位: 万股 → 转为股）
            try:
                df_info = self._safe_call(
                    self.pro.daily_basic,
                    ts_code=ts_code,
                    fields="ts_code,total_share"
                )
                if df_info is not None and not df_info.empty:
                    total_shares_wan = float(df_info.iloc[0].get("total_share", 0))
                    total_shares = total_shares_wan * 1_0000  # 万股 → 股
                else:
                    total_shares = 0
            except Exception:
                total_shares = 0

            if total_shares > 0:
                buyback_pct = (total_vol / total_shares) * 100
            else:
                # 回落：从 latest daily_basic 推断（不精确但可参考）
                buyback_pct = 0

            return {
                "buyback_3yr_pct": round(buyback_pct, 2),
                "total_buyback_amount": round(total_amount, 2),
                "total_buyback_vol": round(total_vol, 0),
            }
        except Exception as e:
            logger.debug(f"[tushare buyback] {ts_code}: {e}")
            return None

    def get_earnings_cagr_3yr(self, ts_code: str) -> Optional[Dict]:
        """
        获取近3年盈利 CAGR

        tushare income 表: n_income（净利润）
        取最新可获取年报 vs 3年前年报，计算 CAGR = (latest/oldest)^(1/3) - 1

        规则: 最新年报 = (当前年-1)1231（全年报需次年4月后才披露完全）
              3年前 = 最新年报年 - 3

        Returns: {earnings_cagr_3yr, latest_ni, oldest_ni} or None
        """
        if not self.pro:
            return None

        today = date.today()
        current_year = today.year
        # 最新可获取的年报始终是上一年的 Q4（当前年报尚未披露）
        latest_year = current_year - 1
        oldest_year = latest_year - 3

        periods = [f"{latest_year}1231", f"{oldest_year}1231"]

        incomes = {}
        for period in periods:
            try:
                df = self._safe_call(
                    self.pro.income,
                    ts_code=ts_code,
                    period=period,
                    fields="ts_code,n_income"
                )
                if df is not None and not df.empty:
                    incomes[period] = float(df.iloc[0].get("n_income", 0) or 0)
            except Exception:
                pass

        latest_ni = incomes.get(periods[0], 0)
        oldest_ni = incomes.get(periods[1], 0)

        if latest_ni <= 0 or oldest_ni <= 0:
            return {"earnings_cagr_3yr": 0, "latest_ni": latest_ni, "oldest_ni": oldest_ni}

        cagr = (latest_ni / oldest_ni) ** (1.0 / 3.0) - 1.0

        return {
            "earnings_cagr_3yr": round(cagr * 100, 1),  # 转为百分比
            "latest_ni": round(latest_ni, 2),
            "oldest_ni": round(oldest_ni, 2),
        }

    # ── 综合获取 ──────────────────────────────────
    def fetch_cn_investor_holdings(self, investor_name: str) -> List[Dict]:
        """
        获取单个 A 股投资者的持仓数据

        策略：
        1. 如果是公募基金（有 fund_codes），用 fund_portfolio 直接查
        2. 如果是私募/外资，用 top10_holders 反向查找（在 REVERSE_LOOKUP_STOCKS 中搜索）

        Args:
            investor_name: 投资者名称

        Returns: [Holding, ...]
        """
        # 策略1: 公募基金直接查
        if investor_name in CN_FUND_CODES:
            fund_codes = CN_FUND_CODES[investor_name]["fund_codes"]
            all_holdings = []
            for code in fund_codes:
                holdings = self.get_fund_portfolio(code)
                for h in holdings:
                    h["investor"] = investor_name
                all_holdings.extend(holdings)
            return all_holdings

        # 策略2: 私募/外资，通过 top10_holders 反向查找
        # 在 REVERSE_LOOKUP_STOCKS 的前十大股东中搜索匹配名称
        investor_info = INVESTORS.get("CN", {}).get(investor_name, {})
        if not investor_info:
            logger.warning(f"未找到投资者: {investor_name}")
            return []

        # 搜索关键词（如 "高瓴"、"淡水泉"、"高毅" 等）
        search_keywords = self._get_search_keywords(investor_name)

        found_holdings = []
        for ts_code in REVERSE_LOOKUP_STOCKS:
            holders = self.get_top10_holders(ts_code)
            for h in holders:
                holder_name = h.get("holder_name", "")
                # 检查是否有匹配关键词
                for kw in search_keywords:
                    if kw in holder_name:
                        # 构造持仓记录
                        stock_name = self.get_stock_name(ts_code)
                        found_holdings.append({
                            "investor": investor_name,
                            "stock_symbol": ts_code,
                            "stock_name": stock_name,
                            "market": "CN",
                            "shares": 0,  # top10_holders 不提供精确持股数
                            "value_usd": 0,
                            "portfolio_pct": round(h.get("hold_ratio", 0), 1),
                            "change_type": "hold",  # 无法判断变动
                            "change_pct": 0.0,
                            "filing_date": h.get("ann_date", ""),
                            "quarter_end": h.get("end_date", ""),
                            "source": "tushare_top10_holders",
                        })
                        break

        return found_holdings

    def _get_search_keywords(self, investor_name: str) -> List[str]:
        """获取投资者名称的搜索关键词"""
        keyword_map = {
            "高瓴资本": ["高瓴", "Hillhouse"],
            "淡水泉": ["淡水泉", "Freshspring"],
            "高毅资产-邓晓峰": ["高毅", "邓晓峰"],
            "高毅资产-冯柳": ["高毅", "冯柳"],
            "景林资产": ["景林", "Greenwoods"],
            "东方港湾": ["东方港湾", "但斌"],
            "段永平": ["段永平", "步步高", "Duan Yongping"],
            # ── 国家队 ──
            "中央汇金": ["中央汇金"],
            "中国证金": ["证金", "中证金融"],
            "社保基金": ["社保基金", "社会保障基金"],
            "国新投资": ["国新"],
            "易方达-张坤": ["易方达", "张坤"],
            "中欧-葛兰": ["中欧", "葛兰"],
            "兴全-谢治宇": ["兴全", "兴证全球", "谢治宇"],
        }
        return keyword_map.get(investor_name, [investor_name])

    def fetch_all_cn_holdings(self) -> Dict[str, List[Dict]]:
        """
        获取所有 A 股投资者的持仓

        Returns: {investor_name: [Holding, ...]}
        """
        result = {}
        for investor_name in INVESTORS.get("CN", {}):
            holdings = self.fetch_cn_investor_holdings(investor_name)
            if holdings:
                result[investor_name] = holdings
            else:
                logger.warning(f"CN 投资者 {investor_name} 数据获取失败，将使用 fallback")
        return result

    def fetch_all_fund_portfolios(self) -> Dict[str, List[Dict]]:
        """
        获取所有公募基金的持仓（仅 CN_FUND_CODES 中的基金）

        Returns: {investor_name: [Holding, ...]}
        """
        result = {}
        for investor_name, info in CN_FUND_CODES.items():
            all_holdings = []
            for code in info["fund_codes"]:
                holdings = self.get_fund_portfolio(code)
                for h in holdings:
                    h["investor"] = investor_name
                all_holdings.extend(holdings)
            if all_holdings:
                result[investor_name] = all_holdings
        return result

    def fetch_hk_hold_for_stocks(self, ts_codes: List[str]) -> Dict[str, Dict]:
        """
        获取指定股票的北向资金持仓

        Returns: {ts_code: {vol, ratio, trade_date}}
        """
        result = {}
        for ts_code in ts_codes:
            holdings = self.get_hk_hold(ts_code)
            if holdings:
                result[ts_code] = holdings[0]
        return result


# ═══════════════════════════════════════════════════════════
# 独立运行入口（调试用）
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    fetcher = CNInvestorFetcher()

    if not fetcher.pro:
        print("tushare 未初始化，退出")
        sys.exit(1)

    # 测试1: 公募基金持仓
    print("=" * 60)
    print("测试1: 公募基金持仓 (fund_portfolio)")
    print("=" * 60)
    for inv_name, info in CN_FUND_CODES.items():
        for code in info["fund_codes"]:
            holdings = fetcher.get_fund_portfolio(code)
            print(f"\n{inv_name} ({code}): {len(holdings)} holdings")
            for h in holdings[:3]:
                print(f"  {h['stock_symbol']} | pct={h['portfolio_pct']}% | change={h['change_type']}")

    # 测试2: 北向资金
    print("\n" + "=" * 60)
    print("测试2: 北向资金持仓 (hk_hold)")
    print("=" * 60)
    hk = fetcher.get_hk_hold(ts_code="600519.SH")
    print(f"600519.SH hk_hold: {hk}")

    # 测试3: 价格数据
    print("\n" + "=" * 60)
    print("测试3: 价格数据 (daily_basic)")
    print("=" * 60)
    info = fetcher.get_stock_info("600519.SH")
    print(f"600519.SH: {info}")
