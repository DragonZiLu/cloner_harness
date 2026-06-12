"""
core/models.py — 统一数据模型
=============================
所有模块共享的数据结构，替代松散 dict。

用途:
- 数据采集层 → Normalizer → Holding
- 评分引擎 → StockScore
- 变化检测 → SignalChange
- 持久化 → SQLite 表映射
"""

from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Dict, List, Optional, Any


# ═══════════════════════════════════════════════════════
# 投资者模型
# ═══════════════════════════════════════════════════════

@dataclass
class Investor:
    """投资者元数据"""
    name: str                          # 显示名称
    fund_name: str                     # 基金/公司名
    cik: str = ""                      # SEC CIK（US 投资者）
    market: str = "US"                 # US / CN
    style: str = ""                    # value / growth / balanced
    weight: float = 0.5                # 评分权重 (0-1)
    note: str = ""                     # 备注
    source_priority: List[str] = field(default_factory=list)  # 数据源优先级

    def to_dict(self) -> Dict:
        return asdict(self)


# ═══════════════════════════════════════════════════════
# 持仓模型
# ═══════════════════════════════════════════════════════

@dataclass
class Holding:
    """统一持仓记录 — 所有数据源的输出目标格式"""
    investor: str                      # 投资者名称
    stock_symbol: str                  # Ticker（优先）或 CUSIP
    stock_name: str                    # 公司全称
    market: str = "US"                 # US / CN
    cusip: str = ""                    # CUSIP 代码（US）
    shares: int = 0                    # 持股数
    value_usd: int = 0                 # 持仓市值 (USD)
    portfolio_pct: float = 0.0         # 占组合比例 (%)
    change_type: str = "hold"          # new_buy / increase / decrease / hold / exit
    change_pct: float = 0.0            # 变动百分比
    filing_date: str = ""              # 披露日期 YYYY-MM-DD
    quarter_end: str = ""              # 季度截止日 YYYY-MM-DD
    source: str = ""                   # sec_edgar / tushare / fallback / dataroma
    confidence: str = "medium"         # high / medium / low
    avg_cost: Optional[float] = None   # 平均成本（如有）
    current_price: Optional[float] = None  # 当前价格（如有）
    extras: Dict[str, Any] = field(default_factory=dict)  # 扩展字段

    def to_dict(self) -> Dict:
        d = asdict(self)
        d.pop("extras", None)
        if self.extras:
            d.update(self.extras)
        return d

    @classmethod
    def from_dict(cls, d: Dict) -> "Holding":
        """从 dict 构造（兼容旧代码）"""
        known = {f.name for f in cls.__dataclass_fields__.values()}
        base = {k: v for k, v in d.items() if k in known}
        extras = {k: v for k, v in d.items() if k not in known and k != "extras"}
        base.setdefault("extras", extras)
        # 类型转换
        for int_field in ("shares", "value_usd"):
            if int_field in base and base[int_field] is not None:
                try:
                    base[int_field] = int(base[int_field])
                except (ValueError, TypeError):
                    base[int_field] = 0
        for float_field in ("portfolio_pct", "change_pct"):
            if float_field in base and base[float_field] is not None:
                try:
                    base[float_field] = float(base[float_field])
                except (ValueError, TypeError):
                    base[float_field] = 0.0
        return cls(**base)


# ═══════════════════════════════════════════════════════
# 评分模型
# ═══════════════════════════════════════════════════════

@dataclass
class StockScore:
    """单只股票的五维评分结果"""
    symbol: str                        # 股票代码
    name: str = ""                     # 公司名称
    market: str = "US"                 # US / CN

    # 五维评分
    d1_consensus: int = 0              # 大师共识 (0-25)
    d2_position_change: int = 0        # 持仓变动 (0-25)
    d3_concentration: int = 0          # 组合集中度 (0-20)
    d4_time_decay: int = 0             # 时间衰减 (0-15)
    d5_valuation: int = 0              # 估值安全边际 (0-15)
    total_score: int = 0               # 总分 (0-100)

    # 评分理由
    r1: str = ""                       # D1 理由
    r2: str = ""                       # D2 理由
    r3: str = ""                       # D3 理由
    r4: str = ""                       # D4 理由
    r5: str = ""                       # D5 理由

    # 关联信息
    holders: List[str] = field(default_factory=list)       # 持有该股的投资者
    holder_count: int = 0              # 持有者数量
    new_buyers: List[str] = field(default_factory=list)     # 新买入
    increasers: List[str] = field(default_factory=list)     # 增持
    signal: str = "暂缓"               # 强力克隆 / 积极跟随 / 观察等待 / 暂缓
    confidence: str = "medium"         # high / medium / low
    source: str = ""                   # 数据来源汇总
    week: str = ""                     # ISO 周号

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict, week: str = "") -> "StockScore":
        """从旧格式 dict 构造"""
        known = {f.name for f in cls.__dataclass_fields__.values()}
        base = {k: v for k, v in d.items() if k in known}
        base["week"] = week or d.get("week", "")
        return cls(**base)


# ═══════════════════════════════════════════════════════
# 信号变化模型
# ═══════════════════════════════════════════════════════

@dataclass
class SignalChange:
    """周度信号变化"""
    week: str                          # 本周 ISO 周号
    prev_week: str = ""                # 上周 ISO 周号
    new_strong_clone: List[Dict] = field(default_factory=list)     # 新进强力克隆
    signal_upgrade: List[Dict] = field(default_factory=list)       # 信号升级
    signal_downgrade: List[Dict] = field(default_factory=list)     # 信号降级
    score_change_major: List[Dict] = field(default_factory=list)   # 评分大变动
    multi_investor_increase: List[Dict] = field(default_factory=list)  # 多位大师共同增持
    exits: List[Dict] = field(default_factory=list)                # 清仓信号

    def to_dict(self) -> Dict:
        return asdict(self)

    @property
    def has_changes(self) -> bool:
        return any([
            self.new_strong_clone,
            self.signal_upgrade,
            self.signal_downgrade,
            self.score_change_major,
            self.multi_investor_increase,
            self.exits,
        ])


# ═══════════════════════════════════════════════════════
# 周报模型
# ═══════════════════════════════════════════════════════

@dataclass
class WeeklyReport:
    """一次完整的周度评估报告"""
    week: str                          # ISO 周号
    date: str = ""                     # 生成日期
    total_investors: int = 0           # 追踪投资者数
    total_stocks: int = 0              # 覆盖股票数
    consensus_stocks: int = 0          # 共识股票数 (3+ 大师)
    scores: Dict[str, StockScore] = field(default_factory=dict)
    signals: SignalChange = field(default_factory=lambda: SignalChange(week=""))
    summary: Dict[str, List[str]] = field(default_factory=dict)  # signal -> [symbols]
    confidence_summary: Dict[str, int] = field(default_factory=dict)   # high/medium/low -> count
    data_alerts: List[Dict] = field(default_factory=list)
