"""
银行股定投策略 + 回测引擎 — 丁昶《买入银行股》实操层

定投规则（原书）：
  - 买点: PB<0.6 + 股息率>5% + ROE>10% → 重仓
  - 加仓: 每跌 3-5% 加一次，越跌越买
  - 持有: 3-10 年，红利自动再投
  - 止盈: 涨 20-30% 分批减仓
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

from .bank_evaluator import BankEvaluator, BankScore, BANK_STOCKS


# ═══════════════════════════════════════════════════════════
# 配置
# ═══════════════════════════════════════════════════════════

@dataclass
class DCAConfig:
    initial_capital: float = 100000.0     # 初始资金
    monthly_add: float = 5000.0           # 每月定投金额
    max_stocks: int = 5                   # 最多持仓数
    min_score_buy: int = 60               # 最低买入分
    min_score_accumulate: int = 45        # 最低定投分
    single_max_pct: float = 0.30          # 单只最大仓位
    dca_trade_pct: float = 0.05           # 每次加仓比例
    dca_drop_trigger: float = -0.03       # 加仓触发线(-3%)
    profit_take: float = 0.25             # 止盈线(25%)
    profit_take_ratio: float = 0.30       # 每次止盈30%
    reinvest_dividends: bool = True

    # 丁昶"三种模式"
    @classmethod
    def conservative(cls):
        return cls(initial_capital=100000, monthly_add=3000,
                   max_stocks=3, single_max_pct=0.30)

    @classmethod
    def balanced(cls):
        return cls(initial_capital=100000, monthly_add=5000,
                   max_stocks=5, single_max_pct=0.20)

    @classmethod
    def aggressive(cls):
        return cls(initial_capital=100000, monthly_add=8000,
                   max_stocks=3, single_max_pct=0.30,
                   min_score_buy=45, min_score_accumulate=35)


# ═══════════════════════════════════════════════════════════
# 定投交易信号
# ═══════════════════════════════════════════════════════════

@dataclass
class DCASignal:
    date: str
    symbol: str
    action: str        # BUY / SELL / DIVIDEND
    price: float
    shares: int
    amount: float
    reason: str
    pb: float = 0.0
    score: float = 0.0


# ═══════════════════════════════════════════════════════════
# 定投策略引擎
# ═══════════════════════════════════════════════════════════

class BankDCAStrategy:

    def __init__(self, config: DCAConfig = None):
        self.cfg = config or DCAConfig()
        self.evaluator = BankEvaluator()
        self.cash = self.cfg.initial_capital
        self.positions: Dict[str, Dict] = {}
        self.cost_basis: Dict[str, float] = {}
        self.history: List[DCASignal] = []
        self._dividend_accrued: Dict[str, float] = {}

    def step(self, current_date: str,
             prices: Dict[str, float],
             bank_data: Dict[str, Dict]) -> List[DCASignal]:
        """按月执行一步"""
        signals = []
        scores = self.evaluator.evaluate_all(bank_data)
        score_map = {s.symbol: s for s in scores}

        # 1. 止盈检查
        for symbol, pos in list(self.positions.items()):
            if symbol not in prices:
                continue
            price = prices[symbol]
            avg = self.cost_basis.get(symbol, price)
            gain = (price - avg) / avg if avg > 0 else 0
            if gain >= self.cfg.profit_take:
                sell_shares = int(pos["shares"] * self.cfg.profit_take_ratio / 100) * 100
                if sell_shares >= 100:
                    amt = sell_shares * price
                    self.cash += amt
                    pos["shares"] -= sell_shares
                    signals.append(DCASignal(current_date, symbol, "SELL",
                        price, sell_shares, amt,
                        f"止盈(涨{gain*100:.0f}%)",
                        pb=score_map.get(symbol, BankScore(symbol,"","")).pb))

        # 2. 红利再生
        for symbol, pos in self.positions.items():
            if symbol not in bank_data:
                continue
            dy = bank_data[symbol].get("dividend_yield", 0)
            if dy > 0 and self.cfg.reinvest_dividends:
                monthly_div = pos["shares"] * prices.get(symbol, 0) * (dy / 100) / 12
                if monthly_div > 50:
                    self.cash += monthly_div
                    signals.append(DCASignal(current_date, symbol, "DIVIDEND",
                        prices.get(symbol, 0), 0, monthly_div,
                        f"股息(年{dy:.1f}%)"))

        # 3. 买入决策
        candidates = sorted(scores, key=lambda x: -x.total_score)
        for sc in candidates:
            sym = sc.symbol
            if sym not in prices or sc.total_score < self.cfg.min_score_accumulate:
                continue
            price = prices[sym]

            if sym in self.positions:
                # 加仓
                avg = self.cost_basis.get(sym, price)
                drop = (price - avg) / avg if avg > 0 else 0
                if drop <= self.cfg.dca_drop_trigger:
                    alloc = min(self.cash * self.cfg.dca_trade_pct,
                                self.cash * self.cfg.single_max_pct - pos["shares"] * price)
                    shares = int(alloc / price / 100) * 100
                    if shares >= 100:
                        cost = shares * price
                        self.cash -= cost
                        old_s = self.positions[sym]["shares"]
                        self.positions[sym]["shares"] += shares
                        self.cost_basis[sym] = (self.cost_basis[sym] * old_s + price * shares) / (old_s + shares)
                        signals.append(DCASignal(current_date, sym, "BUY",
                            price, shares, cost,
                            f"加仓(跌{drop*100:.0f}%)", pb=sc.pb, score=sc.total_score))

            elif sc.total_score >= self.cfg.min_score_buy and len(self.positions) < self.cfg.max_stocks:
                # 新开仓
                alloc = self.cash * self.cfg.dca_trade_pct
                shares = int(alloc / price / 100) * 100
                if shares >= 100:
                    cost = shares * price
                    self.cash -= cost
                    self.positions[sym] = {"shares": shares, "first_buy_date": current_date}
                    self.cost_basis[sym] = price
                    signals.append(DCASignal(current_date, sym, "BUY",
                        price, shares, cost,
                        f"新开仓(评分{sc.total_score:.0f})", pb=sc.pb, score=sc.total_score))

        # 4. 月度定投（无其他买入时）
        self.cash += self.cfg.monthly_add
        if not any(s.action == "BUY" for s in signals) and self.positions:
            best_sym = max(self.positions.keys(),
                           key=lambda s: score_map.get(s, BankScore(s,"","")).total_score)
            if best_sym in prices:
                price = prices[best_sym]
                alloc = self.cfg.monthly_add * 0.5
                shares = int(alloc / price / 100) * 100
                if shares >= 100:
                    cost = shares * price
                    self.cash -= cost
                    self.positions[best_sym]["shares"] += shares
                    old_s = self.positions[best_sym]["shares"] - shares
                    self.cost_basis[best_sym] = (self.cost_basis.get(best_sym, price) * old_s + price * shares) / (old_s + shares)
                    signals.append(DCASignal(current_date, best_sym, "BUY",
                        price, shares, cost, "月度定投",
                        pb=score_map[best_sym].pb, score=score_map[best_sym].total_score))

        self.history.extend(signals)
        return signals

    def get_performance(self, prices: Dict[str, float]) -> Dict:
        stock_val = sum(self.positions[s]["shares"] * prices.get(s, 0) for s in self.positions)
        total = self.cash + stock_val
        ret = (total - self.cfg.initial_capital) / self.cfg.initial_capital

        holdings = []
        for s, pos in self.positions.items():
            p = prices.get(s, 0)
            avg = self.cost_basis.get(s, p)
            pnl = (p - avg) / avg * 100 if avg > 0 else 0
            holdings.append({"symbol": s, "shares": pos["shares"],
                             "avg_cost": round(avg, 2), "price": round(p, 2),
                             "pnl_pct": round(pnl, 1)})

        return {
            "total_value": round(total, 2), "cash": round(self.cash, 2),
            "stock_value": round(stock_val, 2),
            "total_return_pct": round(ret * 100, 2),
            "position_pct": round(stock_val / total * 100, 1) if total > 0 else 0,
            "holdings": holdings,
            "trades": len([h for h in self.history if h.action in ("BUY","SELL")]),
            "dividend_total": round(sum(h.amount for h in self.history if h.action == "DIVIDEND"), 2),
        }

    def report(self, prices, bank_data=None) -> str:
        p = self.get_performance(prices)
        lines = ["# 银行股定投报告", "",
                  f"| 指标 | 数值 |",
                  f"|------|------|",
                  f"| 总资产 | ¥{p['total_value']:,.0f} |",
                  f"| 收益 | {p['total_return_pct']:+.2f}% |",
                  f"| 持仓 | {p['position_pct']}% |",
                  f"| 交易 | {p['trades']}次 |",
                  f"| 股息 | ¥{p['dividend_total']:,.0f} |", "",
                  "## 持仓", "",
                  "| 股票 | 股数 | 成本 | 现价 | 盈亏 |",
                  "|------|:---:|:---:|:---:|:---:|"]
        for h in p["holdings"]:
            lines.append(f"| {h['symbol']} | {h['shares']:,} | ¥{h['avg_cost']} | ¥{h['price']} | {h['pnl_pct']:+.1f}% |")

        if bank_data:
            scores = self.evaluator.evaluate_all(bank_data)
            lines.append("")
            lines.append("## 当前信号")
            lines.append("")
            lines.append("| 股票 | PB | 股息率 | ROE | 评分 | 信号 |")
            lines.append("|------|:---:|:---:|:---:|:---:|------|")
            for s in scores:
                e = {"STRONG_BUY":"🔥","BUY":"✅","ACCUMULATE":"➕","HOLD":"⏸️","REDUCE":"⚠️","SELL":"❌"}
                lines.append(f"| {s.symbol} {s.name} | {s.pb:.2f} | {s.dividend_yield:.1f}% | {s.roe:.1f}% | {s.total_score:.0f} | {e.get(s.signal,'')}{s.signal} |")

        return "\n".join(lines)
