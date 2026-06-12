"""
银行股五层评估系统 — 基于丁昶《买入银行股》框架
================================================

五层递进评分：
  第一层：系统重要性（15分）
  第二层：估值安全边际（40分）— PB/PE/股息率
  第三层：质量维度（25分）— ROE/ROA
  第四层：宏观环境（10分）— 利率/风格
  第五层：综合信号（10分）— 定投时机判断

输出信号：
  STRONG_BUY  >= 75  强烈买入（PB<0.6 + 高股息 + 高ROE）
  BUY         >= 60  买入
  ACCUMULATE  >= 45  定投加仓
  HOLD        >= 30  持有
  REDUCE      >= 15  减仓
  SELL        <  15  卖出
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import logging

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════
# 丁昶体系的核心阈值（来自原书+实战验证）
# ═══════════════════════════════════════════════════════════

@dataclass
class BankThresholds:
    """银行股估值阈值 — 丁昶体系"""
    # PB 阈值
    pb_extreme_undervalued: float = 0.6      # PB<0.6 极度低估
    pb_undervalued: float = 0.8              # PB<0.8 低估
    pb_fair: float = 1.0                      # PB<1.0 合理偏低
    pb_overvalued: float = 1.3               # PB>1.3 偏高

    # PE 阈值
    pe_extreme: float = 6.0                   # PE<6 极低估
    pe_undervalued: float = 8.0              # PE<8 低估
    pe_fair: float = 10.0                     # PE<10 合理

    # 股息率阈值（当前1%利率时代）
    div_yield_attractive: float = 5.0         # >5% 极具吸引力
    div_yield_good: float = 4.0              # >4% 不错
    div_yield_ok: float = 3.0                # >3% 一般

    # ROE 阈值
    roe_excellent: float = 12.0              # >12% 优秀
    roe_good: float = 10.0                   # >10% 良好
    roe_ok: float = 8.0                       # >8% 及格

    # 系统重要性加分
    big_five_bonus: float = 5.0              # 五大行/国有大行额外加分
    national_team_held: float = 3.0           # 国家队持有加分

    # 定投间距
    dca_step_pct: float = -0.05              # 每跌5%加仓一次
    profit_take_pct: float = 0.20             # 涨20%止盈一部分

    # 操作仓位比例
    max_position_pct: float = 0.30            # 单只最大仓位30%
    initial_position_pct: float = 0.10        # 初始仓位10%
    dca_amount_pct: float = 0.05              # 每次加仓5%


# ═══════════════════════════════════════════════════════════
# A 股银行股清单（40+ 家上市银行）
# ═══════════════════════════════════════════════════════════

BANK_STOCKS = {
    # ── 六大国有行（系统重要性最高）──
    "601398.SH": {"name": "工商银行", "type": "国有大行", "sys_importance": 5},
    "601288.SH": {"name": "农业银行", "type": "国有大行", "sys_importance": 5},
    "601939.SH": {"name": "建设银行", "type": "国有大行", "sys_importance": 5},
    "601988.SH": {"name": "中国银行", "type": "国有大行", "sys_importance": 5},
    "601328.SH": {"name": "交通银行", "type": "国有大行", "sys_importance": 4},
    "600016.SH": {"name": "邮储银行", "type": "国有大行", "sys_importance": 4},

    # ── 股份制银行 ──
    "600036.SH": {"name": "招商银行", "type": "股份制", "sys_importance": 4},
    "601166.SH": {"name": "兴业银行", "type": "股份制", "sys_importance": 3},
    "600000.SH": {"name": "浦发银行", "type": "股份制", "sys_importance": 3},
    "000001.SZ": {"name": "平安银行", "type": "股份制", "sys_importance": 3},
    "601818.SH": {"name": "光大银行", "type": "股份制", "sys_importance": 3},
    "600015.SH": {"name": "华夏银行", "type": "股份制", "sys_importance": 2},
    "601998.SH": {"name": "中信银行", "type": "股份制", "sys_importance": 3},
    "600926.SH": {"name": "杭州银行", "type": "城商行", "sys_importance": 2},

    # ── 优质城商行 ──
    "601009.SH": {"name": "南京银行", "type": "城商行", "sys_importance": 2},
    "002142.SZ": {"name": "宁波银行", "type": "城商行", "sys_importance": 2},
    "600919.SH": {"name": "江苏银行", "type": "城商行", "sys_importance": 2},
    "601229.SH": {"name": "上海银行", "type": "城商行", "sys_importance": 2},
    "601838.SH": {"name": "成都银行", "type": "城商行", "sys_importance": 2},
    "002839.SZ": {"name": "张家港行", "type": "农商行", "sys_importance": 1},
    "601128.SH": {"name": "常熟银行", "type": "农商行", "sys_importance": 1},
}

# 系统重要性等级对应分数
SYS_IMPORTANCE_SCORE = {5: 15, 4: 12, 3: 9, 2: 6, 1: 3}


# ═══════════════════════════════════════════════════════════
# 银行股专属评估器
# ═══════════════════════════════════════════════════════════

@dataclass
class BankScore:
    """单只银行股的五层评分结果"""
    symbol: str
    name: str
    bank_type: str

    # 原始数据
    pb: float = 0.0
    pe: float = 0.0
    dividend_yield: float = 0.0
    roe: float = 0.0
    roa: float = 0.0
    total_mv: float = 0.0           # 总市值（亿）
    debt_ratio: float = 0.0          # 资产负债率

    # 五层得分
    l1_sys_importance: float = 0.0   # 系统重要性
    l2_valuation: float = 0.0        # 估值安全边际
    l3_quality: float = 0.0          # 质量维度
    l4_macro: float = 0.0            # 宏观环境
    l5_timing: float = 0.0           # 定投时机

    total_score: float = 0.0
    signal: str = "HOLD"
    signal_detail: str = ""

    # 定投建议
    dca_advice: str = ""
    suggested_position: float = 0.0  # 建议仓位百分比
    risk_flags: List[str] = field(default_factory=list)


class BankEvaluator:
    """
    银行股专属评估器

    使用方式:
        evaluator = BankEvaluator()
        scores = evaluator.evaluate_all(bank_data_dict)
        for s in scores:
            print(f"{s.symbol}: {s.signal} ({s.total_score}分) PB={s.pb:.2f}")
    """

    def __init__(self, thresholds: BankThresholds = None):
        self.t = thresholds or BankThresholds()

    def evaluate(
        self,
        symbol: str,
        pb: float = None,
        pe: float = None,
        dividend_yield: float = None,
        roe: float = None,
        roa: float = None,
        total_mv: float = None,
        debt_ratio: float = None,
        national_team_held: bool = False,
        interest_rate_env: str = "low",      # "high" | "normal" | "low"
        style_env: str = "value",             # "growth" | "value" | "neutral"
    ) -> BankScore:
        """
        对单只银行股执行五层评分

        Args:
            symbol: 股票代码
            pb: 市净率
            pe: 市盈率
            dividend_yield: 股息率 (%)
            roe: 净资产收益率 (%)
            roa: 总资产收益率 (%)
            total_mv: 总市值（亿）
            debt_ratio: 资产负债率 (%)
            national_team_held: 是否有国家队持有
            interest_rate_env: 利率环境
            style_env: 市场风格

        Returns: BankScore
        """
        bank_info = BANK_STOCKS.get(symbol, {})
        name = bank_info.get("name", symbol)
        bank_type = bank_info.get("type", "未知")
        sys_importance = bank_info.get("sys_importance", 1)

        # ── 第一层：系统重要性（15分）──
        l1 = self._score_sys_importance(sys_importance, national_team_held)

        # ── 第二层：估值安全边际（40分）──
        l2 = self._score_valuation(pb, pe, dividend_yield)

        # ── 第三层：质量维度（25分）──
        l3 = self._score_quality(roe, roa)

        # ── 第四层：宏观环境（10分）──
        l4 = self._score_macro(interest_rate_env, style_env, dividend_yield)

        # ── 第五层：定投时机判断（10分）──
        l5 = self._score_timing(pb, dividend_yield, roe)

        total = l1 + l2 + l3 + l4 + l5
        signal, detail = self._get_signal(total, pb, dividend_yield)
        dca_advice, position = self._get_dca_advice(total, pb)

        risk_flags = []
        if roe and roe < self.t.roe_ok:
            risk_flags.append(f"ROE偏低({roe:.1f}%)")
        if debt_ratio and debt_ratio > 93:
            risk_flags.append(f"杠杆率偏高({debt_ratio:.1f}%)")

        return BankScore(
            symbol=symbol,
            name=name,
            bank_type=bank_type,
            pb=pb or 0,
            pe=pe or 0,
            dividend_yield=dividend_yield or 0,
            roe=roe or 0,
            roa=roa or 0,
            total_mv=total_mv or 0,
            debt_ratio=debt_ratio or 0,
            l1_sys_importance=l1,
            l2_valuation=l2,
            l3_quality=l3,
            l4_macro=l4,
            l5_timing=l5,
            total_score=total,
            signal=signal,
            signal_detail=detail,
            dca_advice=dca_advice,
            suggested_position=position,
            risk_flags=risk_flags,
        )

    # ── 第一层：系统重要性（15分）──
    def _score_sys_importance(self, sys_importance: int,
                               national_team_held: bool) -> float:
        """丁昶: 银行是广义基建，系统重要性 = 不会清零的底线"""
        score = float(SYS_IMPORTANCE_SCORE.get(sys_importance, 3))
        if national_team_held:
            score += self.t.national_team_held
        return min(score, 15.0)

    # ── 第二层：估值安全边际（40分）──
    def _score_valuation(self, pb, pe, dividend_yield) -> float:
        """丁昶核心论据: PB<0.6 + 股息率>5% = 双杀底部"""
        score = 0

        # PB 得分（核心：20分）
        if pb and pb > 0:
            if pb <= self.t.pb_extreme_undervalued:
                score += 20
            elif pb <= self.t.pb_undervalued:
                score += 14
            elif pb <= self.t.pb_fair:
                score += 8
            elif pb <= self.t.pb_overvalued:
                score += 2
            # PB > 1.3: 0分

        # PE 得分（辅助：10分）
        if pe and pe > 0:
            if pe <= self.t.pe_extreme:
                score += 10
            elif pe <= self.t.pe_undervalued:
                score += 7
            elif pe <= self.t.pe_fair:
                score += 4
            elif pe <= 15:
                score += 1

        # 股息率得分（辅助：10分）
        if dividend_yield and dividend_yield > 0:
            if dividend_yield >= self.t.div_yield_attractive:
                score += 10
            elif dividend_yield >= self.t.div_yield_good:
                score += 7
            elif dividend_yield >= self.t.div_yield_ok:
                score += 3
            elif dividend_yield >= 2:
                score += 1

        return min(score, 40.0)

    # ── 第三层：质量维度（25分）──
    def _score_quality(self, roe, roa) -> float:
        """丁昶: 全球对比下，中国银行ROE 13% vs 美国 10.8% vs PB 0.56 vs 1.16"""
        score = 0

        # ROE 得分（核心：15分）
        if roe and roe > 0:
            if roe >= self.t.roe_excellent:
                score += 15
            elif roe >= self.t.roe_good:
                score += 10
            elif roe >= self.t.roe_ok:
                score += 5
            elif roe >= 5:
                score += 2

        # ROA 得分（辅助：10分）
        if roa and roa > 0:
            if roa >= 1.0:
                score += 10
            elif roa >= 0.8:
                score += 7
            elif roa >= 0.5:
                score += 3
            elif roa >= 0.3:
                score += 1

        return min(score, 25.0)

    # ── 第四层：宏观环境（10分）──
    def _score_macro(self, interest_rate_env: str, style_env: str,
                      dividend_yield: float = None) -> float:
        """丁昶: 利率下行 + 价值风格转换 = 高股息稀缺性上升"""
        score = 5  # 基础分

        if interest_rate_env == "low":
            score += 3
        elif interest_rate_env == "normal":
            score += 1

        if style_env == "value":
            score += 2
        elif style_env == "neutral":
            score += 1

        # 股息率与无风险利率利差
        if dividend_yield and dividend_yield > 0:
            RFR = 1.5  # 当前无风险利率约1.5%
            spread = dividend_yield - RFR
            if spread > 4:
                score += 1
            if spread > 2:
                score += 1

        return min(score, 10.0)

    # ── 第五层：定投时机（10分）──
    def _score_timing(self, pb, dividend_yield, roe) -> float:
        """PB在历史低位 + 高股息 + 稳定ROE = 定投黄金窗口"""
        score = 0

        if pb and pb > 0:
            if pb <= 0.55:
                score += 5
            elif pb <= 0.65:
                score += 3
            elif pb <= 0.75:
                score += 1

        if dividend_yield and dividend_yield >= 5.5:
            score += 3
        elif dividend_yield and dividend_yield >= 4.5:
            score += 2

        if roe and roe >= 10:
            score += 2
        elif roe and roe >= 8:
            score += 1

        return min(score, 10.0)

    # ── 综合信号输出 ──
    def _get_signal(self, total: float, pb: float = None,
                     dividend_yield: float = None) -> Tuple[str, str]:
        """
        丁昶体系信号:
          STRONG_BUY: PB<0.6 + 股息率>5% + ROE>10% — "十万亿级灰犀牛"
          BUY:        PB<0.8 + 股息率>4% — 估值修复在路上
          ACCUMULATE: PB<1.0 — 定投区域
          HOLD:       合理估值 — 持有享受股息
          REDUCE:     PB>1.3 — 减仓
          SELL:       极度高估
        """
        if total >= 75:
            return "STRONG_BUY", "极低估 高股息 高ROE — 丁昶\"十万亿灰犀牛\"信号"
        elif total >= 60:
            return "BUY", "估值偏低 股息可观 — 分批建仓"
        elif total >= 45:
            return "ACCUMULATE", "合理偏低 — 坚持定投"
        elif total >= 30:
            return "HOLD", "合理估值 — 持有吃息"
        elif total >= 15:
            return "REDUCE", "估值偏高 — 减仓锁利"
        else:
            return "SELL", "估值过高 — 清仓"

    def _get_dca_advice(self, total: float, pb: float = None) -> Tuple[str, float]:
        """定投建议"""
        if total >= 75:
            return "重仓买入（PB底部，建议仓位30%）", self.t.max_position_pct
        elif total >= 60:
            return "分批建仓（每跌5%加仓5%）", self.t.initial_position_pct + self.t.dca_amount_pct
        elif total >= 45:
            return "坚持定投（每次5%，不超过20%）", 0.20
        elif total >= 30:
            return "持有为主（不加不减，红利再投）", 0.10
        elif total >= 15:
            return "每涨10%减仓5%", 0.05
        else:
            return "逐步清仓", 0.0

    # ── 批量评估 ──
    def evaluate_all(self, bank_data: Dict[str, Dict]) -> List[BankScore]:
        """
        批量评估所有银行股

        Args:
            bank_data: {
                "601398.SH": {"pb": 0.67, "pe": 7.1, "dividend_yield": 6.1,
                              "roe": 8.1, "roa": None, "total_mv": 22000, ...},
                ...
            }

        Returns: [BankScore, ...] 按总分降序排列
        """
        results = []
        for symbol, data in bank_data.items():
            if symbol not in BANK_STOCKS:
                continue
            score = self.evaluate(symbol=symbol, **data)
            results.append(score)

        results.sort(key=lambda x: -x.total_score)
        return results

    def get_top_picks(self, bank_data: Dict[str, Dict],
                      min_score: float = 60) -> List[BankScore]:
        """获取推荐买入的银行股"""
        all_scores = self.evaluate_all(bank_data)
        return [s for s in all_scores if s.total_score >= min_score]

    def generate_report(self, bank_data: Dict[str, Dict]) -> str:
        """生成银行股评估报告（Markdown 格式）"""
        scores = self.evaluate_all(bank_data)

        lines = [
            "# 🏦 银行股评估报告 — 丁昶体系",
            "",
            "> 《买入银行股》五层思考框架：系统重要性 → 估值安全边际 → 质量 → 宏观 → 时机",
            "",
            "## 一、核心信号分布",
            "",
            "| 信号 | 数量 |",
            "|------|:----:|",
        ]
        signal_counts = {"STRONG_BUY": 0, "BUY": 0, "ACCUMULATE": 0,
                         "HOLD": 0, "REDUCE": 0, "SELL": 0}
        for s in scores:
            signal_counts[s.signal] = signal_counts.get(s.signal, 0) + 1

        signal_emoji = {
            "STRONG_BUY": "🔥", "BUY": "✅", "ACCUMULATE": "➕",
            "HOLD": "⏸️", "REDUCE": "⚠️", "SELL": "❌",
        }
        for sig, cnt in signal_counts.items():
            if cnt > 0:
                lines.append(f"| {signal_emoji.get(sig,'')} {sig} | {cnt} |")
        lines.append("")

        # 排名表
        lines.append("## 二、银行股排名")
        lines.append("")
        lines.append("| 排名 | 股票 | 类型 | PB | PE | 股息率% | ROE% | "
                      "L1系统 | L2估值 | L3质量 | L4宏观 | L5时机 | 总分 | 信号 |")
        lines.append("|:---:|------|------|:---:|:---:|:---:|:---:|"
                      ":---:|:---:|:---:|:---:|:---:|:---:|------|")
        for i, s in enumerate(scores, 1):
            emoji = signal_emoji.get(s.signal, "")
            lines.append(
                f"| {i} | {s.symbol} {s.name} | {s.bank_type} | "
                f"{s.pb:.2f} | {s.pe:.1f} | {s.dividend_yield:.1f} | {s.roe:.1f} | "
                f"{s.l1_sys_importance:.0f} | {s.l2_valuation:.0f} | {s.l3_quality:.0f} | "
                f"{s.l4_macro:.0f} | {s.l5_timing:.0f} | "
                f"**{s.total_score:.0f}** | {emoji} {s.signal} |"
            )
        lines.append("")

        # 操作建议
        strong_buys = [s for s in scores if s.signal == "STRONG_BUY"]
        buys = [s for s in scores if s.signal == "BUY"]
        accumulate = [s for s in scores if s.signal == "ACCUMULATE"]

        if strong_buys:
            lines.append("## 三、🔥 强烈买入 — PB<0.6 + 高股息 + 高ROE")
            lines.append("")
            for s in strong_buys:
                lines.append(f"### {s.symbol} {s.name}")
                lines.append(f"- **PB**: {s.pb:.4f} | **PE**: {s.pe:.2f} | **股息率**: {s.dividend_yield:.2f}% | **ROE**: {s.roe:.2f}%")
                lines.append(f"- **信号**: {s.signal_detail}")
                lines.append(f"- **建议**: {s.dca_advice}")
                if s.risk_flags:
                    lines.append(f"- ⚠️ 风险: {'; '.join(s.risk_flags)}")
                lines.append("")

        if buys:
            lines.append("## 四、✅ 买入 — 估值偏低，分批建仓")
            lines.append("")
            lines.append("| 股票 | PB | 股息率 | ROE | 建议 |")
            lines.append("|------|:---:|:---:|:---:|------|")
            for s in buys:
                lines.append(f"| {s.symbol} {s.name} | {s.pb:.2f} | "
                            f"{s.dividend_yield:.1f}% | {s.roe:.1f}% | {s.dca_advice} |")
            lines.append("")

        if accumulate:
            lines.append("## 五、➕ 定投加仓 — PB<1.0 合理偏低")
            lines.append("")
            lines.append("| 股票 | PB | 股息率 | ROE | 建议 |")
            lines.append("|------|:---:|:---:|:---:|------|")
            for s in accumulate:
                lines.append(f"| {s.symbol} {s.name} | {s.pb:.2f} | "
                            f"{s.dividend_yield:.1f}% | {s.roe:.1f}% | {s.dca_advice} |")
            lines.append("")

        lines.append("---")
        lines.append(f"*报告生成时间: {__import__('datetime').datetime.now().isoformat()}*")
        lines.append("*基于丁昶《买入银行股》(2023) 五层思考框架*")

        return "\n".join(lines)
