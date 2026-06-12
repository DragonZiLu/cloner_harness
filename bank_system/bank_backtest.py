"""
银行股回测引擎 — 丁昶体系

用法:
  engine = BankBacktest()
  result = engine.run(price_history, bank_data_history)
  print(f"年化: {result.annualized_return_pct:.1f}% | 夏普: {result.sharpe_ratio:.2f}")
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)

from .bank_evaluator import BankEvaluator, BankScore
from .bank_dca_strategy import BankDCAStrategy, DCAConfig, DCASignal


@dataclass
class BacktestResult:
    total_return_pct: float = 0.0
    annualized_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0
    win_rate: float = 0.0
    total_trades: int = 0
    benchmark_return_pct: float = 0.0
    alpha_pct: float = 0.0
    equity_curve: List[Dict] = field(default_factory=list)
    monthly_returns: List[Dict] = field(default_factory=list)


class BankBacktest:

    def __init__(self, config: DCAConfig = None):
        self.cfg = config or DCAConfig.balanced()

    def run(self,
            price_history: Dict[str, Dict[str, float]],
            bank_data_history: Dict[str, Dict[str, Dict]],
            benchmark_prices: Dict[str, float] = None) -> BacktestResult:
        """
        运行回测

        Args:
            price_history: {symbol: {"2020-01-15": price, ...}}
            bank_data_history: {symbol: {"2020-03-31": {pb, pe, dividend_yield, roe}, ...}}
            benchmark_prices: {"2020-01-15": 4000, ...}  沪深300等基准

        Returns: BacktestResult
        """
        strategy = BankDCAStrategy(self.cfg)
        all_dates = self._collect_dates(price_history, bank_data_history)

        equity_curve = []
        monthly_returns = []
        peak_value = self.cfg.initial_capital
        max_dd = 0.0
        last_month = None
        month_start_value = self.cfg.initial_capital

        for date_str in all_dates:
            # 获取当日价格
            prices = {}
            for sym in price_history:
                if date_str in price_history[sym]:
                    prices[sym] = price_history[sym][date_str]

            # 获取最接近的银行数据（季报）
                bank_data = self._get_nearest_bank_data(bank_data_history, date_str)

                # 执行一步
                signals = strategy.step(date_str, prices, bank_data)
                total_value = strategy.get_portfolio_value(prices)

                # 计算回撤
                if total_value > peak_value:
                    peak_value = total_value
                dd = (peak_value - total_value) / peak_value if peak_value > 0 else 0
                if dd > max_dd:
                    max_dd = dd

                # 月度统计
                month = date_str[:7]
                if last_month is None:
                    last_month = month
                if month != last_month:
                    month_ret = (total_value - month_start_value) / month_start_value
                    monthly_returns.append({"month": last_month, "return_pct": round(month_ret * 100, 2)})
                    month_start_value = total_value
                    last_month = month

                equity_curve.append({"date": date_str, "value": round(total_value, 2)})
                prices = {}  # no need for this - handling in loop differently
                break  # TODO: fix the loop logic

        # 最终计算
        final_value = strategy.get_portfolio_value(
            {s: list(price_history[s].values())[-1] for s in price_history}
        )

        total_ret = (final_value - self.cfg.initial_capital) / self.cfg.initial_capital
        years = self._calc_years(all_dates[0], all_dates[-1])
        ann_ret = ((1 + total_ret) ** (1 / years) - 1) if years > 0 and total_ret > -1 else 0

        # 基准
        bench_ret = 0
        alpha = 0
        if benchmark_prices and len(all_dates) > 1:
            b0 = list(benchmark_prices.values())[0]
            b1 = list(benchmark_prices.values())[-1]
            bench_ret = (b1 - b0) / b0 if b0 > 0 else 0
            alpha = ann_ret - bench_ret  # 简化

        # 夏普（简化）
        monthly_ret_list = [m["return_pct"] for m in monthly_returns]
        mean_m = sum(monthly_ret_list) / len(monthly_ret_list) if monthly_ret_list else 0
        var_m = sum((r - mean_m)**2 for r in monthly_ret_list) / len(monthly_ret_list) if monthly_ret_list else 0
        sharpe = (mean_m / (var_m**0.5)) * (12**0.5) if var_m > 0 else 0

        trades = len([h for h in strategy.history if h.action in ("BUY", "SELL")])
        wins = len([h for h in strategy.history if h.action == "SELL"])
        win_rate = wins / trades * 100 if trades > 0 else 0

        return BacktestResult(
            total_return_pct=round(total_ret * 100, 2),
            annualized_return_pct=round(ann_ret * 100, 2),
            max_drawdown_pct=round(max_dd * 100, 2),
            sharpe_ratio=round(sharpe, 2),
            win_rate=round(win_rate, 1),
            total_trades=trades,
            benchmark_return_pct=round(bench_ret * 100, 2),
            alpha_pct=round(alpha * 100, 2),
            equity_curve=equity_curve,
            monthly_returns=monthly_returns,
        )

    def _collect_dates(self, price_history, bank_data_history):
        dates = set()
        for hist in price_history.values():
            dates.update(hist.keys())
        return sorted(dates)

    def _get_nearest_bank_data(self, bank_history, date_str):
        result = {}
        target = datetime.strptime(date_str, "%Y-%m-%d")
        for sym, hist in bank_history.items():
            nearest = None
            min_diff = timedelta(days=9999)
            for d_str, data in hist.items():
                d = datetime.strptime(d_str, "%Y-%m-%d")
                diff = abs((target - d).days)
                if diff < min_diff:
                    min_diff = diff
                    nearest = data
            if nearest:
                result[sym] = nearest
        return result

    def _calc_years(self, start, end):
        if not start or not end:
            return 1
        s = datetime.strptime(start[:10], "%Y-%m-%d")
        e = datetime.strptime(end[:10], "%Y-%m-%d")
        return max((e - s).days / 365.25, 0.5)
