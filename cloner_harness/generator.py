"""
generator.py — Phase 2: 数据获取 + 评分生成器
===========================================
参考 weekly_harness/generator.py 设计

职责：
1. 遍历 INVESTORS，调用对应数据源获取最新持仓
2. 合并所有持仓，识别共识股票
3. 对每只股票计算五维评分
4. 输出 raw_scores.json
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any

from investor_evaluator import ClonerEvaluator, INVESTORS
from data_sources.fallback_data import FALLBACK_HOLDINGS, FALLBACK_PRICES

logger = logging.getLogger(__name__)


class WeeklyGenerator:
    """Phase 2: 数据获取 + 评分生成器"""

    def __init__(self, plan: Dict):
        self.plan = plan
        self.week = plan.get("week", "")
        self.availability = plan.get("data_availability", {})

    def _fetch_us_holdings(self) -> Dict[str, List[Dict]]:
        """获取 US 投资者持仓 — 按投资者粒度合并 live + fallback"""
        us_investors = self.plan.get("investors", {}).get("US", [])
        result = {}

        # 先尝试 live (SEC EDGAR)
        live_holdings = {}
        if self.availability.get("sec_edgar"):
            try:
                from data_sources.us_13f_fetcher import US13FFetcher
                fetcher = US13FFetcher()
                live_holdings = fetcher.fetch_all_us_holdings()
                if live_holdings:
                    logger.info(f"[Phase 2] SEC EDGAR 获取 US 持仓: {len(live_holdings)}位投资者")
            except Exception as e:
                logger.warning(f"[Phase 2] SEC EDGAR 获取失败: {e}")

        # 按投资者补 fallback：live 成功用 live，失败用 fallback
        live_count = 0
        fallback_count = 0
        for name in us_investors:
            if name in live_holdings:
                result[name] = live_holdings[name]
                live_count += 1
            elif name in FALLBACK_HOLDINGS:
                result[name] = FALLBACK_HOLDINGS[name]
                fallback_count += 1

        logger.info(f"[Phase 2] US 持仓汇总: {live_count}位 live + {fallback_count}位 fallback "
                     f"= {len(result)}/{len(us_investors)}位")
        return result

    def _fetch_cn_holdings(self) -> Dict[str, List[Dict]]:
        """获取 A 股投资者持仓 — 按投资者粒度合并 live + fallback"""
        cn_investors = self.plan.get("investors", {}).get("CN", [])
        result = {}

        # 先尝试 live (tushare)
        live_holdings = {}
        if self.availability.get("tushare"):
            try:
                from data_sources.cn_investor_fetcher import CNInvestorFetcher
                fetcher = CNInvestorFetcher()
                live_holdings = fetcher.fetch_all_cn_holdings()
                if live_holdings:
                    logger.info(f"[Phase 2] tushare 获取 CN 持仓: {len(live_holdings)}位投资者")
            except Exception as e:
                logger.warning(f"[Phase 2] tushare 获取失败: {e}")

        # 按投资者补 fallback
        live_count = 0
        fallback_count = 0
        for name in cn_investors:
            if name in live_holdings:
                result[name] = live_holdings[name]
                live_count += 1
            elif name in FALLBACK_HOLDINGS:
                result[name] = FALLBACK_HOLDINGS[name]
                fallback_count += 1

        logger.info(f"[Phase 2] CN 持仓汇总: {live_count}位 live + {fallback_count}位 fallback "
                     f"= {len(result)}/{len(cn_investors)}位")
        return result

    def _fetch_current_prices(self, symbols: List[str]) -> Dict[str, float]:
        """
        获取当前价格
        只获取有有效 ticker 的股票（跳过 CUSIP-only 和无效格式）
        """
        import re
        prices = {}

        # 有效 US ticker 正则: 1-5 位大写字母，可含 "." 或 "-"
        _TICKER_RE = re.compile(r'^[A-Z]{1,5}([.-][A-Z]{1,3})?$')

        valid_tickers = []
        cusip_only = []
        invalid = []

        for sym in symbols:
            if not sym:
                continue
            # 判断是否是 CUSIP（9 位，包含字母和数字）
            if len(sym) == 9 and any(c.isalpha() for c in sym) and any(c.isdigit() for c in sym):
                cusip_only.append(sym)
            elif sym.endswith((".SH", ".SZ", ".BJ", ".HK")):
                valid_tickers.append(sym)  # A/H 股代码直接通过
            elif _TICKER_RE.match(sym):
                valid_tickers.append(sym)  # 合法 US ticker
            else:
                invalid.append(sym)

        if cusip_only:
            logger.info(f"跳过 {len(cusip_only)} 个 CUSIP-only 股票的价格获取")
        if invalid:
            logger.debug(f"跳过 {len(invalid)} 个无效 ticker: {invalid[:5]}...")

        # 尝试 yfinance（US）和 tushare（CN）
        us_symbols = [s for s in valid_tickers if not s.endswith((".SH", ".SZ"))]
        cn_symbols = [s for s in valid_tickers if s.endswith((".SH", ".SZ"))]

        # US: yfinance 批量查询（替代逐股 Ticker() 调用）
        if us_symbols:
            try:
                import yfinance as yf
                # 用 download() 批量获取，大幅减少网络请求
                tickers_str = " ".join(us_symbols[:50])
                data = yf.download(tickers_str, period="5d", group_by="ticker",
                                   progress=False, auto_adjust=True)
                for sym in us_symbols[:50]:
                    try:
                        if len(us_symbols[:50]) == 1:
                            hist = data
                        else:
                            hist = data.get(sym, None)
                        if hist is not None and not hist.empty and "Close" in hist.columns:
                            prices[sym] = round(float(hist["Close"].iloc[-1]), 2)
                    except Exception:
                        pass
            except ImportError:
                logger.warning("yfinance 未安装，US 价格将使用 fallback")

        # CN: tushare
        if cn_symbols and self.availability.get("tushare"):
            try:
                from data_sources.cn_investor_fetcher import CNInvestorFetcher
                fetcher = CNInvestorFetcher()
                for sym in cn_symbols[:50]:
                    price = fetcher.get_stock_price(sym)
                    if price:
                        prices[sym] = price
            except Exception:
                pass

        # Fallback 价格（仅对有效 ticker）
        for sym in valid_tickers:
            if sym not in prices and sym in FALLBACK_PRICES:
                prices[sym] = FALLBACK_PRICES[sym]

        return prices

    def _fetch_financial_data(self, symbols: List[str]) -> Dict[str, Dict[str, float]]:
        """
        获取 US 股票财务数据: EV, FCF_TTM, Market Cap（通过 yfinance）
        """
        import re
        import time
        
        fin_data = {}
        _TICKER_RE = re.compile(r'^[A-Z]{1,5}([.-][A-Z]{1,3})?$')
        
        valid_tickers = [s for s in symbols if _TICKER_RE.match(s) and not s.endswith((".SH", ".SZ"))]
        
        if not valid_tickers:
            logger.info("[Phase 2] 无 US ticker 可获取财务数据")
            return fin_data
        
        try:
            import yfinance as yf
        except ImportError:
            logger.warning("yfinance 未安装，跳过 US 财务数据获取")
            return fin_data
        
        logger.info(f"[Phase 2] 获取 {min(len(valid_tickers), 30)} 只 US 股票的财务数据 (EV/FCF/MCap)...")
        count = 0
        for sym in valid_tickers[:30]:
            try:
                ticker = yf.Ticker(sym)
                info = ticker.info or {}
                
                ev = info.get("enterpriseValue", 0)
                fcf = info.get("freeCashflow", 0)
                mcap = info.get("marketCap", 0)
                
                if ev and fcf and fcf > 0:
                    fin_data[sym] = {
                        "ev": ev,
                        "fcf_ttm": fcf,
                        "market_cap": mcap,
                        "total_cash": info.get("totalCash", 0),
                        "total_debt": info.get("totalDebt", 0),
                        "total_current_assets": info.get("totalCurrentAssets", 0),
                    }
                    count += 1
                
                if count % 10 == 0:
                    time.sleep(0.5)
            except Exception:
                pass
        
        logger.info(f"[Phase 2] US 财务数据: {len(fin_data)}/{len(valid_tickers[:30])} 只")
        return fin_data

    def _fetch_cn_financial_data(self, symbols: List[str]) -> Dict[str, Dict[str, float]]:
        """
        获取 A 股财务数据: EV, FCF_TTM + 回购率 + 盈利CAGR + 行业分类

        调用 CNInvestorFetcher 逐股获取：
          - get_stock_financials() → ev, fcf_ttm, market_cap, total_debt, total_cash, total_current_assets
          - get_buyback_3yr() → buyback_3yr_pct
          - get_earnings_cagr_3yr() → earnings_cagr_3yr
          - get_stock_industry() → industry（用于金融股过滤）
        """
        import re
        import time
        
        fin_data = {}
        cn_symbols = [s for s in symbols if s.endswith((".SH", ".SZ", ".BJ"))]
        
        if not cn_symbols:
            return fin_data
        
        if not self.availability.get("tushare"):
            logger.info("[Phase 2] tushare 不可用，跳过 A 股财务数据获取")
            return fin_data
        
        try:
            from data_sources.cn_investor_fetcher import CNInvestorFetcher
            fetcher = CNInvestorFetcher()
            if not fetcher.pro:
                logger.warning("[Phase 2] tushare 未初始化，跳过 A 股财务数据")
                return fin_data
        except Exception as e:
            logger.warning(f"[Phase 2] CNInvestorFetcher 加载失败: {e}")
            return fin_data
        
        logger.info(f"[Phase 2] 获取 {len(cn_symbols)} 只 A 股的财务数据 (EV/FCF/MCap + 回购/盈利)...")
        success = 0
        buyback_success = 0
        for i, sym in enumerate(cn_symbols):
            try:
                # 核心财务数据
                fd = fetcher.get_stock_financials(sym)
                if fd:
                    # 回购率 (D6 Cannibal)
                    bb_data = fetcher.get_buyback_3yr(sym)
                    if bb_data:
                        fd["buyback_3yr_pct"] = bb_data.get("buyback_3yr_pct", 0)
                        if bb_data.get("buyback_3yr_pct", 0) > 0:
                            buyback_success += 1
                    else:
                        fd["buyback_3yr_pct"] = 0

                    # 盈利 CAGR (D6 Cannibal)
                    earnings = fetcher.get_earnings_cagr_3yr(sym)
                    if earnings:
                        fd["earnings_cagr_3yr"] = earnings.get("earnings_cagr_3yr", 0)
                    else:
                        fd["earnings_cagr_3yr"] = 0

                    # 行业分类（金融股过滤）
                    industry = fetcher.get_stock_industry(sym)
                    fd["industry"] = industry

                    fin_data[sym] = fd
                    success += 1
                
                if (i + 1) % 5 == 0:
                    time.sleep(0.3)
            except Exception as e:
                logger.debug(f"[Phase 2] {sym} 扩展财务数据获取失败: {e}")
        
        logger.info(f"[Phase 2] A 股财务: {success}/{len(cn_symbols)} 只 | 有回购数据: {buyback_success} 只")
        return fin_data

    def _load_history_holdings(self) -> Dict[str, Dict[str, List[str]]]:
        """
        从 SQLite 加载历史持仓数据，用于 D2 持有时长和克隆链检测

        格式: {investor_name: {symbol: [quarter_end_date, ...]}}

        查找最近 5 周的数据，汇总每个投资者 → 股票的历史持仓季度
        """
        history = {}

        try:
            from core.repository import Repository
            repo = Repository()

            # 获取前几周的列表
            prev_weeks = repo.get_previous_weeks(self.week, n=8)
            if not prev_weeks:
                logger.debug("[Phase 2] 无历史周数据，D2持有时长/克隆链将跳过")
                return history

            # 汇总历史持仓
            for week in prev_weeks:
                week_holdings = repo.get_holdings(week)
                for h in week_holdings:
                    investor = h.get("investor", "")
                    symbol = h.get("symbol", "")
                    quarter = h.get("quarter_end", h.get("filing_date", ""))
                    if not investor or not symbol:
                        continue
                    if investor not in history:
                        history[investor] = {}
                    if symbol not in history[investor]:
                        history[investor][symbol] = []
                    if quarter and quarter not in history[investor][symbol]:
                        history[investor][symbol].append(quarter)

            total_entries = sum(
                len(symbols) for inv_data in history.values() for symbols in inv_data.values()
            )
            logger.info(f"[Phase 2] 历史持仓加载: {len(prev_weeks)}周, "
                        f"{len(history)}位投资者, {total_entries}条记录")
        except Exception as e:
            logger.warning(f"[Phase 2] 历史持仓加载失败: {e}")

        return history

    def _fetch_dataroma_data(self) -> Dict[str, Any]:
        """
        从 Dataroma 补充大师持仓数据:
          - 仓位占比 (% of portfolio)
          - 近期操作 (buy/sell)
          - 52 周高低点

        Returns: {top_10_consensus: [...], big_bets: [...], near_52w_low: [...]}
        """
        dataroma = {}
        try:
            from data_sources.dataroma_fetcher import DataromaFetcher
            fetcher = DataromaFetcher()

            # 1. Top 10 最多大师持有的股票（补充 D1 共识）
            top10 = fetcher.get_top_10_consensus()
            if top10:
                dataroma["top_10_consensus"] = top10
                logger.info(f"[Phase 2] Dataroma: Top10共识 {len(top10)}只")

            # 2. Big Bets（大师高信念仓位）
            big_bets = fetcher.get_big_bets()
            if big_bets:
                dataroma["big_bets"] = big_bets
                logger.info(f"[Phase 2] Dataroma: Big Bets {len(big_bets)}只")

            # 3. 接近 52 周低点（逆向机会候选）
            near_low = fetcher.get_stocks_near_52w_low()
            if near_low:
                dataroma["near_52w_low"] = near_low
                logger.info(f"[Phase 2] Dataroma: 近52w低点 {len(near_low)}只")

        except Exception as e:
            logger.warning(f"[Phase 2] Dataroma 数据获取失败: {e}")

        return dataroma

    def generate(self) -> Dict[str, Any]:
        """
        执行数据获取和评分

        Returns: raw_scores 字典
        """
        logger.info(f"[Phase 2] 生成器启动 — 周期: {self.week}")

        # 1. 获取持仓数据
        us_holdings = self._fetch_us_holdings()
        cn_holdings = self._fetch_cn_holdings()

        # 合并
        all_holdings = {}
        all_holdings.update(us_holdings)
        all_holdings.update(cn_holdings)

        # 2. 获取当前价格
        all_symbols = set()
        for holdings in all_holdings.values():
            for h in holdings:
                sym = h.get("stock_symbol", "")
                if sym:
                    all_symbols.add(sym)

        prices = self._fetch_current_prices(list(all_symbols))
        logger.info(f"[Phase 2] 获取到 {len(prices)}/{len(all_symbols)} 只股票价格")

        # 2b. 获取财务数据（用于D5回本年数估值）
        fin_data_us = self._fetch_financial_data(list(all_symbols))
        fin_data_cn = self._fetch_cn_financial_data(list(all_symbols))
        # 合并: CN 数据优先级更高（同代码不会冲突，US和CN代码格式不同）
        fin_data = {**fin_data_us, **fin_data_cn}
        logger.info(f"[Phase 2]   US 财务: {len(fin_data_us)}只 | CN 财务: {len(fin_data_cn)}只 | 合计: {len(fin_data)}只")

        # 2c. 加载历史持仓数据（D2持有时长 + 克隆链检测）
        history_holdings = self._load_history_holdings()

        # 2d. Dataroma 数据补充（大师持仓占比 + 52周高低）
        dataroma_data = self._fetch_dataroma_data()

        # 3. 执行五维评分
        evaluator = ClonerEvaluator(all_holdings, history_holdings=history_holdings)
        result = evaluator.evaluate_all(prices, fin_data=fin_data)

        # 4. 构建输出
        raw_scores = {
            "week": self.week,
            "timestamp": datetime.now().isoformat(),
            "total_investors": result["total_investors"],
            "total_unique_stocks": result["total_unique_stocks"],
            "consensus_stocks": result["consensus_stocks"],
            "holdings_by_investor": all_holdings,
            "scores": result["scores"],
            "summary": result["summary"],
            "hidden_pe_stocks": result.get("hidden_pe_stocks", []),      # F1
            "cannibal_stocks": result.get("cannibal_stocks", []),        # D6
            "clone_chains": result.get("clone_chains", []),              # 克隆链
            "deep_value_stocks": result.get("deep_value_stocks", []),    # Barbell
            "compounder_stocks": result.get("compounder_stocks", []),    # Barbell
            "fraud_risk_stocks": result.get("fraud_risk_stocks", []),    # 欺诈
            "contrarian_stocks": result.get("contrarian_stocks", []),     # 逆向
            "dataroma_available": bool(dataroma_data),
            "fin_data_available": len(fin_data),  # 财务数据覆盖数
        }

        # 日志摘要
        logger.info(f"[Phase 2] 评分完成 — 覆盖 {result['total_unique_stocks']} 只股票")
        for signal, symbols in result["summary"].items():
            logger.info(f"[Phase 2]   {signal}: {len(symbols)}只")
        for label, lst in [
            ("Hidden PE", result.get("hidden_pe_stocks", [])),
            ("食人族", result.get("cannibal_stocks", [])),
            ("深度价值", result.get("deep_value_stocks", [])),
            ("复利机器", result.get("compounder_stocks", [])),
            ("欺诈风险", result.get("fraud_risk_stocks", [])),
            ("逆向机会", result.get("contrarian_stocks", [])),
            ("克隆链", result.get("clone_chains", [])),
        ]:
            if lst:
                logger.info(f"[Phase 2]   {label}: {len(lst)}条")

        return raw_scores

    def save_scores(self, raw_scores: Dict, output_dir: Path):
        """保存 raw_scores.json"""
        artifacts_dir = output_dir / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        scores_path = artifacts_dir / "raw_scores.json"

        # 序列化时处理不可序列化类型
        def default_serializer(obj):
            if isinstance(obj, (datetime,)):
                return obj.isoformat()
            return str(obj)

        with open(scores_path, "w", encoding="utf-8") as f:
            json.dump(raw_scores, f, ensure_ascii=False, indent=2, default=default_serializer)

        logger.info(f"[Phase 2] 保存 raw_scores.json → {scores_path}")
        return scores_path
