"""
investor_evaluator.py — Pabrai Cloner 核心评估引擎
================================================
参考 weekly_harness/dividend_evaluator.py 的设计模式

核心职责：
1. INVESTORS 定义（16位超级投资者）
2. FALLBACK_DATA 兜底持仓数据
3. ClonerEvaluator 五维评分引擎
4. evaluate_all_to_json() 汇总输出
"""

import json
import time
import logging
from datetime import datetime, date
from pathlib import Path
from typing import Dict, List, Optional, Any

import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════
# 超级投资者定义
# ═══════════════════════════════════════════════════════════

INVESTORS: dict = {}

def _load_investors():
    """从 investors.json 加载投资者元数据"""
    import json
    from pathlib import Path
    json_path = Path(__file__).parent / "cloner_harness" / "investors.json"
    if json_path.exists():
        with open(json_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    logger.warning(f"investors.json not found at {json_path}, INVESTORS will be empty")
    return {"US": {}, "CN": {}}

INVESTORS = _load_investors()


# ═══════════════════════════════════════════════════════════
# 信号阈值（从 criteria.json 动态加载，与配置保持同步）
# ═══════════════════════════════════════════════════════════

def _load_signal_thresholds():
    """从 criteria.json 加载信号阈值，失败时使用默认值"""
    import json
    from pathlib import Path
    criteria_path = Path(__file__).parent / "cloner_harness" / "criteria.json"
    try:
        with open(criteria_path, 'r', encoding='utf-8') as f:
            criteria = json.load(f)
        return criteria.get("signal_thresholds", {})
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"无法加载 criteria.json: {e}，使用默认阈值")

    # 默认阈值（与 criteria.json 保持一致）
    return {
        "strong_clone":  {"score_min": 80, "label": "隐藏PE=1"},
        "active_follow": {"score_min": 65, "label": "复利机器"},
        "watch_wait":    {"score_min": 50, "label": "困境雷达"},
        "defer":         {"score_min": 0,  "label": "待机"},
    }

SIGNAL_THRESHOLDS = _load_signal_thresholds()


def get_signal_label(score: float) -> str:
    """根据总分返回信号标签"""
    for key in ["strong_clone", "active_follow", "watch_wait", "defer"]:
        if score >= SIGNAL_THRESHOLDS[key]["score_min"]:
            return SIGNAL_THRESHOLDS[key]["label"]
    return "暂缓"


# ═══════════════════════════════════════════════════════════
# 核心评分引擎
# ═══════════════════════════════════════════════════════════

class ClonerEvaluator:
    """
    Pabrai Cloner 六维评分引擎（帕伯莱 118 篇演讲全面升级）

    D1: 大师共识 (0-25) — 仓位规模加权 × Tier分级
    D2: 持仓变动 (0-25) — 新买/增持优先 + 持有时长加成
    D3: 组合集中度 (0-20) — 占投资者组合比例
    D4: 时间衰减 (0-15) — 13F披露延迟惩罚
    D5: 估值安全边际 (0-15) — 回本年数 + 清算价值硬底 + No-Brainer（金融股豁免）
    D6: 食人族指数 (0-5)  — 回购率 × 盈利增长 → 百倍回报公式
    """

    # Tier 权重乘数（帕伯莱明确认可的克隆对象权重更高）
    TIER_MULTIPLIER = {1: 1.5, 2: 1.0, 3: 0.5}

    # 金融股行业关键词（这些股票的 FCF 含存款/保费，不适用于 No-Brainer/Hidden PE）
    FINANCIAL_INDUSTRY_KEYWORDS = [
        "银行", "保险", "证券", "金融", "多元金融",
        "bank", "insurance", "financial", "broker", "reit",
    ]

    def __init__(self, holdings_by_investor: Dict[str, List[Dict]] = None,
                 history_holdings: Dict[str, Dict[str, List[str]]] = None):
        """
        Args:
            holdings_by_investor: {investor_name: [Holding, ...]}
            history_holdings: {investor_name: {symbol: [quarter_end_date, ...]}}
                             用于持有时长计算和克隆链检测（可选）
        """
        self.holdings_by_investor = holdings_by_investor or {}
        self.history_holdings = history_holdings or {}  # D2 持有时长 + 克隆链
        self._stock_index = {}  # symbol -> [Holding, ...] 的倒排索引
        self._tier_cache = {}   # investor_name → tier
        self._industry_cache = {}  # symbol → industry（金融股过滤）
        self._build_stock_index()

    def _build_stock_index(self):
        """构建 symbol -> holdings 的倒排索引（排除已清仓记录）"""
        self._stock_index = {}
        self._exit_log = {}  # 独立记录清仓事件，不参与评分
        for investor_name, holdings in self.holdings_by_investor.items():
            for h in holdings:
                symbol = h.get("stock_symbol", "")
                if not symbol:
                    continue
                if h.get("change_type") == "exit":
                    if symbol not in self._exit_log:
                        self._exit_log[symbol] = []
                    self._exit_log[symbol].append(h)
                    continue  # 清仓记录不参与任何维度评分
                if symbol not in self._stock_index:
                    self._stock_index[symbol] = []
                self._stock_index[symbol].append(h)

    def get_investor_weight(self, investor_name: str) -> float:
        """获取投资者权重"""
        for market, investors in INVESTORS.items():
            if investor_name in investors:
                return investors[investor_name].get("weight", 0.5)
        return 0.5

    def get_investor_tier(self, investor_name: str) -> int:
        """获取投资者 Tier 分级（帕伯莱认可度）"""
        if investor_name in self._tier_cache:
            return self._tier_cache[investor_name]
        for market, investors in INVESTORS.items():
            if investor_name in investors:
                tier = investors[investor_name].get("tier", 2)
                self._tier_cache[investor_name] = tier
                return tier
        self._tier_cache[investor_name] = 2
        return 2

    def _get_tier_multiplier(self, investor_name: str) -> float:
        """获取 Tier 权重乘数"""
        return self.TIER_MULTIPLIER.get(self.get_investor_tier(investor_name), 1.0)

    def get_investor_market(self, investor_name: str) -> str:
        """获取投资者所属市场"""
        for market, investors in INVESTORS.items():
            if investor_name in investors:
                return market
        return "US"

    # ── 行业分类: 金融股过滤 ──────────────────
    def _is_financial_stock(self, symbol: str, fin_data: Dict[str, Any] = None) -> bool:
        """
        判断是否为金融股（银行/保险/券商/REITs）

        金融股 FCF 含存款/保费流入，不适合 No-Brainer 和 Hidden PE 检测。

        数据源优先级:
          1. fin_data 中的 industry 字段（tushare stock_basic）
          2. 代码/名称关键词匹配（US 端兜底）
        """
        # CN: 从 fin_data 中读取 industry
        if fin_data:
            fd = fin_data.get(symbol, {})
            industry = fd.get("industry", "")
            if industry:
                industry_lower = industry.lower()
                for kw in self.FINANCIAL_INDUSTRY_KEYWORDS:
                    if kw.lower() in industry_lower:
                        self._industry_cache[symbol] = "financial"
                        return True
                self._industry_cache[symbol] = industry
                return False

        # 缓存命中
        if symbol in self._industry_cache:
            return self._industry_cache[symbol] == "financial"

        # US 端兜底: 名称/代码启发式
        holdings = self._stock_index.get(symbol, [])
        for h in holdings:
            name = h.get("stock_name", "").lower()
            if any(kw in name for kw in ["bank", "insurance", "financial", "reit", "bancorp"]):
                self._industry_cache[symbol] = "financial"
                return True

        return False

    # ── D2 辅助: 持有时长查询 ──────────────────
    def _get_holding_duration_quarters(self, investor_name: str, symbol: str) -> int:
        """
        查询某投资者持有某股票的总季度数（从历史数据）

        Args:
            investor_name: 投资者名称
            symbol: 股票代码

        Returns: 持有季度数（最小为1，当前季度算1个）
        """
        if not self.history_holdings:
            return 1  # 无历史数据时默认1个季度

        inv_history = self.history_holdings.get(investor_name, {})
        symbol_quarters = inv_history.get(symbol, [])
        if not symbol_quarters:
            return 1

        # 去重排序
        unique_quarters = sorted(set(symbol_quarters), reverse=True)
        return len(unique_quarters)

    # ── 克隆链辅助: 获取投资者的首次持仓日 ────────
    def _get_first_seen_date(self, investor_name: str, symbol: str) -> Optional[str]:
        """
        查询某投资者首次出现在该股票的时间

        Returns: 最早的 quarter_end 日期 str，或 None
        """
        if not self.history_holdings:
            # 从当前持仓反推（用 filing_date 兜底）
            holdings = self._stock_index.get(symbol, [])
            for h in holdings:
                if h.get("investor") == investor_name:
                    return h.get("quarter_end") or h.get("filing_date", "")
            return None

        inv_history = self.history_holdings.get(investor_name, {})
        dates = inv_history.get(symbol, [])
        if dates:
            return min(dates)
        return None

    # ── D1: 大师共识 (0-25, 仓位规模加权 × Tier分级) ────
    def score_consensus(self, symbol: str) -> tuple:
        """
        评分D1: 大师共识（仓位规模加权 + Tier 分级）

        帕伯莱核心原则: 只看大师的 Top 3-5 持仓。
        weighted_consensus = Σ(仓位占比% × Tier乘数)
        Tier1（Buffett/Munger/LiLu/Pabrai等）×1.5, Tier3（国家队）×0.5

        Returns: (score, reason, detail_dict)
        """
        holdings = self._stock_index.get(symbol, [])
        holder_count = len(holdings)

        # ── 仓位规模加权共识 ──
        weighted_consensus = 0.0
        tier1_count = 0
        tier2_count = 0
        tier3_count = 0
        for h in holdings:
            pct = h.get("portfolio_pct", 0) / 100.0  # 百分比转小数
            tier = self.get_investor_tier(h["investor"])
            multiplier = self.TIER_MULTIPLIER.get(tier, 1.0)
            weighted_consensus += pct * multiplier
            if tier == 1:
                tier1_count += 1
            elif tier == 2:
                tier2_count += 1
            else:
                tier3_count += 1

        # ── 基础分映射 ──
        if weighted_consensus >= 0.5:
            base_score = 25
        elif weighted_consensus >= 0.3:
            base_score = 21
        elif weighted_consensus >= 0.2:
            base_score = 17
        elif weighted_consensus >= 0.1:
            base_score = 12
        elif weighted_consensus >= 0.05:
            base_score = 7
        elif weighted_consensus >= 0.02:
            base_score = 3
        else:
            base_score = 1 if holder_count > 0 else 0

        # Tier1 集中度加成
        bonus = 2 if tier1_count >= 2 else 0
        if tier1_count >= 3:
            bonus = 3
        score = min(base_score + bonus, 25)

        # ── 理由 ──
        parts = [f"{holder_count}位大师持有"]
        if tier1_count > 0:
            parts.append(f"{tier1_count}位Tier1(×1.5)")
        reason = ", ".join(parts) + f", 加权共识={weighted_consensus:.3f}"
        if tier1_count >= 2:
            reason += ", 多位顶级大师共识"
        if holder_count >= 3:
            reason += ", 超过3人共识阈值"

        detail = {
            "holder_count": holder_count,
            "weighted_consensus": round(weighted_consensus, 4),
            "tier1_count": tier1_count,
            "tier2_count": tier2_count,
            "tier3_count": tier3_count,
            "method": "position_weighted",
        }

        return score, reason, detail

    # ── D2: 持仓变动 (0-25, 含持有时长权重) ──────
    def score_position_change(self, symbol: str) -> tuple:
        """
        评分D2: 持仓变动 + 持有时长加成

        新买 > 增持 > 持有 > 减持 > 清仓
        加成: >20季度持有 +5分, >8季度 +3分

        Returns: (score, reason, detail_dict)
        """
        holdings = self._stock_index.get(symbol, [])

        new_buyers = [h for h in holdings if h.get("change_type") == "new_buy"]
        increasers = [h for h in holdings if h.get("change_type") == "increase"]
        decreasers = [h for h in holdings if h.get("change_type") == "decrease"]
        exiters = [h for h in holdings if h.get("change_type") == "exit"]

        nb = len(new_buyers)
        ni = len(increasers)
        nd = len(decreasers)
        ne = len(exiters)

        # 增持幅度加成
        max_increase_pct = 0
        for h in increasers:
            pct = abs(h.get("change_pct", 0))
            if pct > max_increase_pct:
                max_increase_pct = pct

        # 基础分
        if nb >= 3:
            base_score = 25
        elif nb == 2:
            base_score = 22
        elif nb == 1 and ni >= 2:
            base_score = 20
        elif nb == 1:
            base_score = 16
        elif ni >= 2:
            base_score = 15
        elif ni == 1:
            base_score = 10
        elif nd == 0 and ne == 0:
            base_score = 5  # 全部持有不变
        elif nd > 0 and nb == 0 and ni == 0:
            base_score = 3  # 有减持无增持
        elif ne > 0:
            base_score = 0  # 有清仓
        else:
            base_score = 3

        # 增持幅度加成
        bonus = 3 if max_increase_pct > 50 else 0

        # ── 持有时长加成（帕伯莱: >20季度 +5分, >8季度 +3分）──
        duration_bonus = 0
        max_duration = 0
        duration_investor = ""
        all_investors = set(h.get("investor", "") for h in holdings)
        for inv in all_investors:
            quarters = self._get_holding_duration_quarters(inv, symbol)
            if quarters > max_duration:
                max_duration = quarters
                duration_investor = inv

        if max_duration >= 20:
            duration_bonus = 5
        elif max_duration >= 8:
            duration_bonus = 3
        elif max_duration >= 4:
            duration_bonus = 1

        score = min(base_score + bonus + duration_bonus, 25)

        parts = []
        if nb > 0:
            parts.append(f"{nb}位新买")
        if ni > 0:
            parts.append(f"{ni}位增持")
        if nd > 0:
            parts.append(f"{nd}位减持")
        if ne > 0:
            parts.append(f"{ne}位清仓")
        if not parts:
            parts.append("全部持有不变")

        reason = ", ".join(parts)
        if max_increase_pct > 50:
            reason += f", 最大增持幅度{max_increase_pct:.0f}%"
        if duration_bonus > 0:
            reason += f", 最长持有{max_duration}季度(+{duration_bonus})"

        detail = {
            "new_buy_count": nb,
            "increase_count": ni,
            "decrease_count": nd,
            "exit_count": ne,
            "max_increase_pct": round(max_increase_pct, 1),
            "max_holding_quarters": max_duration,
            "duration_bonus": duration_bonus,
            "new_buyers": [h["investor"] for h in new_buyers],
            "increasers": [h["investor"] for h in increasers],
        }

        return score, reason, detail

    # ── D3: 组合集中度 (0-20) ──────────────────────
    def score_concentration(self, symbol: str) -> tuple:
        """
        评分D3: 组合集中度
        MAX(各持有者对该股的portfolio_pct)

        Returns: (score, reason, detail_dict)
        """
        holdings = self._stock_index.get(symbol, [])

        if not holdings:
            return 0, "无持仓数据", {"max_pct": 0, "heavy_count": 0}

        pcts = [h.get("portfolio_pct", 0) for h in holdings]
        max_pct = max(pcts) if pcts else 0
        heavy_count = sum(1 for p in pcts if p > 5)

        # 基础分
        if max_pct > 20:
            base_score = 20
        elif max_pct > 15:
            base_score = 17
        elif max_pct > 10:
            base_score = 14
        elif max_pct > 5:
            base_score = 10
        elif max_pct > 2:
            base_score = 6
        else:
            base_score = 3

        # 多人加成
        bonus = 3 if heavy_count >= 2 else 0
        score = min(base_score + bonus, 20)

        reason = f"最大持仓占比{max_pct:.1f}%"
        if heavy_count >= 2:
            reason += f", {heavy_count}位大师持仓>5%"

        detail = {
            "max_pct": round(max_pct, 1),
            "heavy_count": heavy_count,
            "all_pcts": {h["investor"]: round(h.get("portfolio_pct", 0), 1) for h in holdings},
        }

        return score, reason, detail

    # ── D4: 时间衰减惩罚 (0-15) ──────────────────────
    def score_time_decay(self, symbol: str) -> tuple:
        """
        评分D4: 时间衰减惩罚
        越新越好，越旧越扣分

        Returns: (score, reason, detail_dict)
        """
        holdings = self._stock_index.get(symbol, [])

        if not holdings:
            return 0, "无持仓数据", {"min_delay_days": 999}

        today = date.today()
        delays = []
        for h in holdings:
            fd = h.get("filing_date", "")
            if fd:
                try:
                    filing_date = datetime.strptime(str(fd), "%Y-%m-%d").date()
                    delays.append((today - filing_date).days)
                except ValueError:
                    delays.append(999)
            else:
                delays.append(999)

        # 用最近披露的（最小延迟）
        min_delay = min(delays) if delays else 999

        # 基础分
        if min_delay < 15:
            score = 15
        elif min_delay < 30:
            score = 13
        elif min_delay < 45:
            score = 10
        elif min_delay < 60:
            score = 7
        elif min_delay < 90:
            score = 4
        else:
            score = 2

        reason = f"最近披露距今{min_delay}天"
        if min_delay < 15:
            reason += ", 数据非常新鲜"
        elif min_delay < 45:
            reason += ", 数据较新"
        elif min_delay < 90:
            reason += ", 数据偏旧"
        else:
            reason += ", 数据严重过时"

        detail = {
            "min_delay_days": min_delay,
            "all_delays": {
                h["investor"]: d for h, d in zip(holdings, delays)
            },
        }

        return score, reason, detail

    # ── D5a: 回本年数（帕伯莱核心估值法） ──────────────────────
    def score_payback_years(self, symbol: str, fin_data: Dict[str, Any] = None) -> tuple:
        """
        评分D5a: 回本年数估值（帕伯莱 Never Use Excel 量化）
        
        帕伯莱核心测试: "这笔钱什么时候能拿回来？"
        payback_years = EV / FCF_TTM
        
        3年回本=满分，4年=及格，>6年=不考虑
        
        Args:
            symbol: 股票代码
            fin_data: {symbol: {ev, fcf_ttm, market_cap, ...}} 财务数据字典
            
        Returns: (score, reason, detail_dict)
        """
        if not fin_data:
            return 0, "无财务数据，无法计算回本年数", {"payback_years": None, "scored": False, "method": "payback"}
        
        fd = fin_data.get(symbol, {})
        ev = fd.get("ev", 0)
        fcf_ttm = fd.get("fcf_ttm", 0)
        market_cap = fd.get("market_cap", 0)
        
        # 缺少关键数据
        if ev <= 0 or fcf_ttm <= 0:
            # 若 FCF <= 0（亏损），给0分但不标记 scored
            return 0, "FCF为负或数据缺失，无法估值", {"payback_years": None, "scored": False, "method": "payback"}
        
        payback_years = ev / fcf_ttm
        
        # 帕伯莱式评分
        if payback_years <= 2:
            score = 15
            level = "极佳 (≤2年回本)"
        elif payback_years <= 3:
            score = 14
            level = "优秀 (≤3年回本)"
        elif payback_years <= 4:
            score = 12
            level = "良好 (≤4年回本)"
        elif payback_years <= 6:
            score = 8
            level = "一般 (≤6年回本)"
        elif payback_years <= 8:
            score = 4
            level = "偏贵 (≤8年回本)"
        else:
            score = 1
            level = "太贵 (>8年回本)"
        
        reason = f"回本年数{payback_years:.1f}年 ({level})"
        
        detail = {
            "payback_years": round(payback_years, 1),
            "ev": round(ev, 2),
            "fcf_ttm": round(fcf_ttm, 2),
            "market_cap": round(market_cap, 2),
            "method": "payback",
            "scored": True,
        }
        
        # 附加: F1 Hidden PE 检测
        if payback_years <= 3:
            detail["hidden_pe"] = "潜在PE=1"  # 3年FCF可覆盖市值
        
        return score, reason, detail

    # ── D5a 辅助: 清算价值硬底检测 ──────────────────
    def _score_liquidation_value(self, symbol: str, fin_data: Dict[str, Any] = None) -> tuple:
        """
        帕伯莱 「清算价值硬底」检测
        
        公式: (流动资产 - 总负债) / 市值
        > 2.0 = "Hard Floor" — 即使破产清算也值 2× 当前股价
        
        案例: Reysas — 1600万市值 vs 8亿清算价值 = 2%
        
        Returns: (bonus_score 0-3, reason_str, detail_dict)
        """
        if not fin_data:
            return 0, "", {"liquidation_ratio": None, "scored": False}
        
        fd = fin_data.get(symbol, {})
        current_assets = fd.get("total_current_assets", 0)
        total_liab = fd.get("total_debt", 0)
        market_cap = fd.get("market_cap", 0)
        
        if current_assets <= 0 or market_cap <= 0:
            return 0, "", {"liquidation_ratio": None, "scored": False}
        
        liquidation_value = current_assets - total_liab
        if liquidation_value <= 0:
            return 0, "", {"liquidation_ratio": 0, "scored": False}
        
        ratio = liquidation_value / market_cap
        
        if ratio > 3.0:
            bonus = 3
            level = "极硬底 (清算值>3×市值)"
        elif ratio > 2.0:
            bonus = 2
            level = "硬底 (清算值>2×市值)"
        elif ratio > 1.0:
            bonus = 1
            level = "软底 (清算值>1×市值)"
        else:
            bonus = 0
            level = ""
        
        detail = {
            "liquidation_ratio": round(ratio, 2),
            "current_assets": round(current_assets, 2),
            "total_liab": round(total_liab, 2),
            "liquidation_value": round(liquidation_value, 2),
            "scored": ratio > 1.0,
        }
        
        reason = f"清算价值覆盖{ratio:.1f}× ({level})" if bonus > 0 else ""
        return bonus, reason, detail

    # ── D5b 辅助: No-Brainer 异常定价检测 ────────────
    def _score_no_brainer(self, symbol: str, fin_data: Dict[str, Any] = None) -> tuple:
        """
        帕伯莱 「一眼定价错误」检测（反 Excel 指标）

        检测维度:
          1. 市值 < FCF_TTM（PE<1, 隐形PE=1的最极端形式）
          2. 市值/清算价值 < 0.1
          3. Forward PE < 3（用 FCF 增速近似）

        注意: 金融股（银行/保险/券商）因 FCF 含存款/保费流入，自动豁免

        "Thou shall never use Excel" — 帕伯莱投资十诫

        Returns: (bonus_score 0-3, reason_str, detail_dict)
        """
        if not fin_data:
            return 0, "", {"scored": False}

        # 金融股豁免
        if self._is_financial_stock(symbol, fin_data):
            return 0, "", {"scored": False, "excluded": "financial_stock"}

        fd = fin_data.get(symbol, {})
        market_cap = fd.get("market_cap", 0)
        fcf_ttm = fd.get("fcf_ttm", 0)
        current_assets = fd.get("total_current_assets", 0)
        total_liab = fd.get("total_debt", 0)
        
        if market_cap <= 0:
            return 0, "", {"scored": False}
        
        triggers = []
        bonus = 0
        
        # 检测1: PE < 1 (市值 < 年FCF)
        if fcf_ttm > 0 and market_cap < fcf_ttm:
            bonus += 2
            triggers.append(f"隐形PE={market_cap/fcf_ttm:.1f}")
        
        # 检测2: 市值 < 清算价值的 10%
        if current_assets > 0:
            liq_val = current_assets - total_liab
            if liq_val > 0 and market_cap < liq_val * 0.1:
                bonus += 2
                triggers.append(f"市值={market_cap/1e8:.1f}亿 < 清算值{liq_val/1e8:.1f}亿的10%")
        
        # 检测3: Forward FCF-yield > 30% (近似 Forward PE < 3.3)
        if fcf_ttm > 0:
            fcf_yield = fcf_ttm / market_cap
            if fcf_yield > 0.30:
                bonus += 1
                triggers.append(f"FCF收益率={fcf_yield*100:.0f}%")
        
        bonus = min(bonus, 3)
        
        detail = {
            "no_brainer_triggers": triggers,
            "scored": bonus > 0,
        }
        
        reason = "No-Brainer: " + ", ".join(triggers) if triggers else ""
        return bonus, reason, detail

    # ── D6: 食人族指数 (Cannibal Score, 0-5) ──────
    def _detect_cannibal(self, symbol: str, fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        帕伯莱 「食人族指数」——回购驱动百倍回报的数学
        
        核心公式:
          Cannibal Score ≈ 回购率% × 盈利增长CAGR × PE压缩/扩张
        
        帕伯莱: "魔法在 80%+ 股份注销后启动: 80%→5×, 90%→10×, 99%→100×"
        
        若有回购率数据 → 给出 0-5 评分; 若无数据 → 返回空
        
        Returns: {score, cannibal_score, buyback_pct, earnings_cagr, detail}
        """
        if not fin_data:
            return {"score": 0, "scored": False, "reason": "无财务数据"}
        
        fd = fin_data.get(symbol, {})
        buyback_3yr_pct = fd.get("buyback_3yr_pct", 0)  # 近3年净回购率
        earnings_cagr_3yr = fd.get("earnings_cagr_3yr", 0)  # 近3年盈利CAGR
        
        # 缺少回购数据时无法评分
        if buyback_3yr_pct <= 0:
            return {"score": 0, "scored": False, "reason": "无回购率数据"}
        
        # 计算 Cannibal Score
        # buyback_pct 范围: 0-100%, earnings_cagr: 0-50%+
        raw_score = (buyback_3yr_pct / 100) * max(earnings_cagr_3yr, 0.01) * 10
        
        if raw_score > 5:
            score = 5
            level = "极致食人族"
        elif raw_score > 3:
            score = 4
            level = "强食人族"
        elif raw_score > 2:
            score = 3
            level = "中食人族"
        elif raw_score > 1:
            score = 2
            level = "弱食人族"
        elif raw_score > 0.3:
            score = 1
            level = "微食人族"
        else:
            score = 0
            level = "非食人族"
        
        return {
            "score": score,
            "scored": True,
            "level": level,
            "buyback_3yr_pct": round(buyback_3yr_pct, 1),
            "earnings_cagr_3yr": round(earnings_cagr_3yr, 1),
            "raw_cannibal_score": round(raw_score, 2),
            "reason": f"{level}: 回购{buyback_3yr_pct:.0f}% × 盈利CAGR{earnings_cagr_3yr:.0f}%",
        }

    # ── D5: 估值安全边际（兼容旧接口，优先回本年数） ─────────
    def score_valuation_safety(self, symbol: str, current_price: float = None,
                                fin_data: Dict[str, Any] = None) -> tuple:
        """
        评分D5: 估值安全边际（优先使用回本年数模型）
        1. 优先尝试回本年数 (payback_years = EV / FCF_TTM)
        2. 退化到大师平均成本 vs 当前价格
        3. 两者都不可得 → 0分

        Args:
            symbol: 股票代码
            current_price: 当前价格
            fin_data: 财务数据 {symbol: {ev, fcf_ttm, market_cap, ...}}

        Returns: (score, reason, detail_dict)
        """
        holdings = self._stock_index.get(symbol, [])

        # ── 策略1: 回本年数（帕伯莱首选） ──
        if fin_data:
            fd = fin_data.get(symbol, {})
            ev = fd.get("ev", 0)
            fcf_ttm = fd.get("fcf_ttm", 0)
            
            if ev > 0 and fcf_ttm > 0:
                payback_years = ev / fcf_ttm
                
                if payback_years <= 2:
                    score = 15
                    level = f"回本{payback_years:.1f}年(极佳)"
                elif payback_years <= 3:
                    score = 14
                    level = f"回本{payback_years:.1f}年(优秀)"
                elif payback_years <= 4:
                    score = 12
                    level = f"回本{payback_years:.1f}年(良好)"
                elif payback_years <= 6:
                    score = 8
                    level = f"回本{payback_years:.1f}年(一般)"
                elif payback_years <= 8:
                    score = 4
                    level = f"回本{payback_years:.1f}年(偏贵)"
                else:
                    score = 1
                    level = f"回本{payback_years:.1f}年(太贵)"
                
                detail = {
                    "payback_years": round(payback_years, 1),
                    "ev": round(ev, 2),
                    "fcf_ttm": round(fcf_ttm, 2),
                    "market_cap": round(fd.get("market_cap", 0), 2),
                    "method": "payback",
                    "scored": True,
                }
                # Hidden PE 标记
                if payback_years <= 3:
                    detail["hidden_pe_flag"] = True
                
                # ── D5 加成: 清算价值 + No-Brainer ──
                liq_bonus, liq_reason, _ = self._score_liquidation_value(symbol, fin_data)
                nb_bonus, nb_reason, _ = self._score_no_brainer(symbol, fin_data)
                
                bonuses = []
                if liq_bonus > 0:
                    bonuses.append(liq_reason)
                if nb_bonus > 0:
                    bonuses.append(nb_reason)
                
                detail["liquidation_bonus"] = liq_bonus
                detail["no_brainer_bonus"] = nb_bonus
                score = min(score + liq_bonus + nb_bonus, 15)
                
                if bonuses:
                    level += " + " + " | ".join(bonuses)
                
                return score, f"{level}", detail

        # ── 策略2: 大师成本 vs 当前价格（旧逻辑兜底） ──
        if not holdings:
            return 0, "无持仓数据", {"safety_margin_pct": 0, "method": "none", "scored": False}

        if current_price is None:
            current_price = holdings[0].get("current_price", 0)

        if not current_price:
            return 0, "无法获取当前价格且无财务数据", {"safety_margin_pct": None, "scored": False, "method": "none"}

        total_value = 0
        total_shares = 0
        for h in holdings:
            cost = h.get("avg_cost", 0)
            shares = h.get("shares", 0)
            if cost > 0 and shares > 0:
                total_value += cost * shares
                total_shares += shares

        if total_shares == 0:
            return 0, "无财务数据可估值", {"safety_margin_pct": None, "scored": False, "method": "none"}

        avg_cost = total_value / total_shares
        safety_margin = (avg_cost - current_price) / avg_cost * 100

        if safety_margin > 20:
            score = 15
        elif safety_margin > 10:
            score = 13
        elif safety_margin > 0:
            score = 10
        elif safety_margin > -10:
            score = 6
        elif safety_margin > -20:
            score = 3
        else:
            score = 1

        reason = f"安全边际{safety_margin:+.1f}%"
        if safety_margin > 20:
            reason += ", 远低于大师成本"
        elif safety_margin > 10:
            reason += ", 明显低于成本"
        elif safety_margin > 0:
            reason += ", 接近大师成本"
        else:
            reason += ", 高于成本"

        # ── D5 加成: 清算价值 + No-Brainer（财报模式同样适用） ──
        liq_bonus, liq_reason, _ = self._score_liquidation_value(symbol, fin_data)
        nb_bonus, nb_reason, _ = self._score_no_brainer(symbol, fin_data)
        if liq_bonus > 0:
            reason += f" | {liq_reason}"
        if nb_bonus > 0:
            reason += f" | {nb_reason}"
        score = min(score + liq_bonus + nb_bonus, 15)

        detail = {
            "avg_cost": round(avg_cost, 2),
            "current_price": round(current_price, 2),
            "safety_margin_pct": round(safety_margin, 1),
            "method": "cost_comparison",
            "scored": True,
            "liquidation_bonus": liq_bonus,
            "no_brainer_bonus": nb_bonus,
        }

        return score, reason, detail

    # ── F1: Hidden PE 检测 ──────────────────────────
    def detect_hidden_pe(self, symbol: str, fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        检测潜在PE=1的股票
        定义: 3年 FCF 可覆盖市值 (market_cap / (fcf_ttm * 3) <= 1)

        注意: 金融股（银行/保险/券商）因 FCF 含存款/保费流入，自动排除
        """
        if not fin_data:
            return {"hidden_pe": False, "reason": "无财务数据"}

        # 金融股排除
        if self._is_financial_stock(symbol, fin_data):
            return {"hidden_pe": False, "reason": "金融股(FCF含存款/保费，不适用)"}

        fd = fin_data.get(symbol, {})
        market_cap = fd.get("market_cap", 0)
        fcf_ttm = fd.get("fcf_ttm", 0)
        
        if market_cap <= 0 or fcf_ttm <= 0:
            return {"hidden_pe": False, "reason": "数据不足"}
        
        # 3年FCF覆盖比
        coverage = (fcf_ttm * 3) / market_cap
        
        if coverage >= 1.0:
            return {
                "hidden_pe": True,
                "level": "PE≤1",
                "payback_years": round(market_cap / fcf_ttm, 1),
                "coverage_3yr": round(coverage, 2),
                "description": f"3年FCF({(fcf_ttm*3/1e9):.1f}B)可覆盖市值({(market_cap/1e9):.1f}B)"
            }
        elif coverage >= 0.5:
            return {
                "hidden_pe": True,
                "level": "PE≤2",
                "payback_years": round(market_cap / fcf_ttm, 1),
                "coverage_3yr": round(coverage, 2),
                "description": "接近PE=1区域"
            }
        else:
            return {"hidden_pe": False, "payback_years": round(market_cap / fcf_ttm, 1)}

    # ── Barbell 分类: 深度价值 vs 复利机器 ──────────
    def _classify_barbell(self, symbol: str, fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        帕伯莱 Barbell 分类: 55% P/E of ones + 10% cash + 45% enduring moats

        深度价值 (Deep Value):
          - 回本 ≤ 3年（PE=1 级别）
          - 或 清算价值 > 市值 × 2（NCAV）
          - 或 盈利CAGR < 0（困境反转型）

        复利机器 (Compounder):
          - 回本 4-6年
          - 且 回购活跃（食人族 ≥ 2）
          - 或 ROIC 稳定 + 毛利率 > 30%（需额外数据）

        Returns: {style: "deep_value"|"compounder"|"uncategorized", confidence, reasons}
        """
        result = {"style": "uncategorized", "confidence": 0, "reasons": []}
        if not fin_data:
            result["reasons"].append("无财务数据，无法分类")
            return result

        fd = fin_data.get(symbol, {})
        ev = fd.get("ev", 0)
        fcf_ttm = fd.get("fcf_ttm", 0)

        # 深度价值检测
        deep_value_score = 0
        if ev > 0 and fcf_ttm > 0:
            payback = ev / fcf_ttm
            if payback <= 3:
                deep_value_score += 3
                result["reasons"].append(f"回本{payback:.1f}年(PE=1级)")

        # 清算价值检测
        ca = fd.get("total_current_assets", 0)
        tl = fd.get("total_debt", 0)
        mc = fd.get("market_cap", 0)
        if ca > 0 and tl >= 0 and mc > 0:
            ncav_ratio = (ca - tl) / mc
            if ncav_ratio >= 2.0:
                deep_value_score += 3
                result["reasons"].append(f"NCAV={ncav_ratio:.1f}×市值(破产保护)")
            elif ncav_ratio >= 1.0:
                deep_value_score += 1
                result["reasons"].append(f"清算价值>市值")

        # 盈利下降型（困境反转可能）
        earnings_cagr = fd.get("earnings_cagr_3yr", 0)
        if earnings_cagr < -10:
            deep_value_score += 1
            result["reasons"].append(f"盈利下降{earnings_cagr:+.0f}%(困境反转型)")

        # 复利机器检测
        compounder_score = 0
        if ev > 0 and fcf_ttm > 0:
            payback = ev / fcf_ttm
            if 3 < payback <= 6:
                compounder_score += 1
                result["reasons"].append(f"回本{payback:.1f}年(合理)")

        # 回购活跃 + 盈利增长
        buyback_3yr = fd.get("buyback_3yr_pct", 0)
        if buyback_3yr >= 5 and earnings_cagr > 5:
            compounder_score += 2
            result["reasons"].append(f"回购{buyback_3yr:.0f}% + 盈利CAGR{earnings_cagr:.0f}%")

        # ROIC 检测（复利机器的核心：高资本回报率 = 护城河代理指标）
        net_income_ttm = fd.get("net_income_ttm", 0)
        total_assets = fd.get("total_assets", 0)
        current_liab = fd.get("total_cur_liab", 0)
        if net_income_ttm > 0 and total_assets > 0 and current_liab >= 0:
            # ROIC = NOPAT / (总资产 - 流动负债) ≈ n_income / invested_capital
            invested_capital = total_assets - current_liab
            if invested_capital > 0:
                roic = net_income_ttm / invested_capital * 100
                if roic > 20:
                    compounder_score += 2
                    result["reasons"].append(f"ROIC {roic:.0f}%(极高)")
                elif roic > 12:
                    compounder_score += 1
                    result["reasons"].append(f"ROIC {roic:.0f}%(优秀)")

        # 毛利率检测（持久竞争优势的代理）
        revenue_ttm = fd.get("revenue_ttm", 0)
        cogs_ttm = fd.get("total_cogs_ttm", 0)
        if revenue_ttm > 0 and cogs_ttm > 0:
            gross_margin = (revenue_ttm - cogs_ttm) / revenue_ttm * 100
            if gross_margin > 60:
                compounder_score += 1
                result["reasons"].append(f"毛利率{gross_margin:.0f}%(定价权)")
            elif gross_margin > 35:
                compounder_score += 0.5

        # 判定
        if deep_value_score > compounder_score and deep_value_score >= 3:
            result["style"] = "deep_value"
            result["confidence"] = min(deep_value_score, 5)
        elif compounder_score >= 2:
            result["style"] = "compounder"
            result["confidence"] = min(compounder_score, 5)
        elif deep_value_score >= 1:
            result["style"] = "deep_value"
            result["confidence"] = deep_value_score

        if not result["reasons"]:
            result["reasons"].append("数据不足以分类")

        return result

    # ── 欺诈风险检测（中国市场专用） ──────────────────
    def _check_fraud_risk(self, symbol: str, fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        欺诈风险检测（帕伯莱: "In India/China, much higher risk of fraud... I follow the cash"）

        中国 A 股专项检测:
          1. 现金流质量: 经营CF/净利润 < 0.5 → 红旗
          2. 商誉风险: 商誉/净资产 > 30% → 橙色
          3. 应收账款异常: 应收/营收 > 50% → 黄色

        注意: 仅对 .SH/.SZ/.BJ 股票启用

        Returns: {risk_level: "high"|"medium"|"low"|"ok", flags: [...], score_adjustment: -N}
        """
        if not fin_data or not symbol.endswith((".SH", ".SZ", ".BJ")):
            return {"risk_level": "ok", "flags": [], "score_adjustment": 0}

        fd = fin_data.get(symbol, {})
        flags = []
        deduction = 0

        # 现金流质量检测
        oper_cf = fd.get("oper_cf_ttm", 0)
        net_income = fd.get("net_income_ttm", 0)
        if oper_cf > 0 and net_income > 0:
            cf_quality = oper_cf / net_income
            if cf_quality < 0.3:
                flags.append(f"现金流极差(经营CF/净利={cf_quality:.1f})")
                deduction += 5
            elif cf_quality < 0.5:
                flags.append(f"现金流偏弱(经营CF/净利={cf_quality:.1f})")
                deduction += 3
        elif net_income > 0 and oper_cf <= 0:
            flags.append("净利润为正但经营现金流为负(利润质量可疑)")
            deduction += 5

        # 商誉风险（如有数据）
        goodwill = fd.get("goodwill", 0)
        net_assets = fd.get("total_equity", fd.get("net_assets", 0))
        if goodwill > 0 and net_assets > 0:
            gw_ratio = goodwill / net_assets
            if gw_ratio > 0.5:
                flags.append(f"商誉极高(商誉/净资产={gw_ratio:.1%})")
                deduction += 3
            elif gw_ratio > 0.3:
                flags.append(f"商誉偏高(商誉/净资产={gw_ratio:.1%})")
                deduction += 1

        # 应收账款异常
        receivables = fd.get("accounts_receivable", 0)
        revenue = fd.get("revenue_ttm", 0)
        if receivables > 0 and revenue > 0:
            ar_ratio = receivables / revenue
            if ar_ratio > 0.8:
                flags.append(f"应收款异常(应收/营收={ar_ratio:.1%})")
                deduction += 3
            elif ar_ratio > 0.5:
                flags.append(f"应收款偏高(应收/营收={ar_ratio:.1%})")
                deduction += 1

        # 判定风险级别
        if deduction >= 5:
            risk_level = "high"
        elif deduction >= 3:
            risk_level = "medium"
        elif deduction >= 1:
            risk_level = "low"
        else:
            risk_level = "ok"

        return {
            "risk_level": risk_level,
            "flags": flags,
            "score_adjustment": -deduction if deduction > 0 else 0,
        }

    # ── 5 分钟快速排除层 ────────────────────────
    def _quick_pass_filter(self, symbol: str, fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        帕伯莱 "5 分钟排除" 规则量化

        帕伯莱: "大多数股票我花不到5分钟"
        - 业务太复杂 → 排除
        - 不在能力圈 → 排除
        - 太贵 (EV/FCF > 15) → 排除
        - 欺诈风险 → 排除
        - 市值太小 (< $100M) → 排除

        Returns: {pass: bool, failures: [str]}
        """
        failures = []

        # 1. 太贵检测
        if fin_data:
            fd = fin_data.get(symbol, {})
            ev = fd.get("ev", 0)
            fcf_ttm = fd.get("fcf_ttm", 0)
            if ev > 0 and fcf_ttm > 0:
                payback = ev / fcf_ttm
                if payback > 15:
                    failures.append(f"回本{payback:.1f}年(>15年太贵)")

            # 2. 市值太小检测
            market_cap = fd.get("market_cap", 0)
            if 0 < market_cap < 100_000_000:
                failures.append(f"市值${market_cap/1e6:.0f}M(<$100M)")

        # 3. 欺诈风险检测（中国股票）
        fraud = self._check_fraud_risk(symbol, fin_data)
        if fraud["risk_level"] == "high":
            failures.append(f"欺诈风险高: {', '.join(fraud['flags'])}")

        # 4. 金融股检测（能力圈之外标识）
        if self._is_financial_stock(symbol, fin_data):
            pass  # 不算排除，但标记为需要特殊处理

        return {
            "pass": len(failures) == 0,
            "failures": failures,
        }

    # ── 逆向机会检测 ──────────────────────────────
    def _detect_contrarian_opportunity(self, symbol: str,
                                        fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        帕伯莱 逆向信号: 市场最厌恶的地方 = 最大的安全边际

        触发条件:
          1. 估值极低（回本 ≤ 4年）
          2. 大师增持
          3. （可选）接近 52 周低点

        案例: 帕伯莱在土耳其货币崩溃时买 Reysas、在海油破产重组后买入

        Returns: {is_contrarian: bool, strength: 0-5, reasons: [str]}
        """
        strength = 0
        reasons = []

        # 1. 估值极低
        if fin_data:
            fd = fin_data.get(symbol, {})
            ev = fd.get("ev", 0)
            fcf_ttm = fd.get("fcf_ttm", 0)
            if ev > 0 and fcf_ttm > 0:
                payback = ev / fcf_ttm
                if payback <= 2:
                    strength += 2
                    reasons.append(f"回本{payback:.1f}年(极度低估)")
                elif payback <= 4:
                    strength += 1
                    reasons.append(f"回本{payback:.1f}年(显著低估)")

        # 2. 大师增持检测
        holdings = self._stock_index.get(symbol, [])
        increasers = [h for h in holdings
                      if h.get("change_type") in ("new_buy", "increase")]
        tier1_increasers = [h for h in increasers
                            if self.get_investor_tier(h.get("investor", "")) == 1]

        if len(tier1_increasers) >= 2:
            strength += 2
            reasons.append(f"{len(tier1_increasers)}位Tier1大师增持")
        elif len(tier1_increasers) >= 1:
            strength += 1
            reasons.append(f"{tier1_increasers[0]['investor']}(T1)增持")
        elif len(increasers) >= 2:
            strength += 1
            reasons.append(f"{len(increasers)}位大师增持")

        # 3. 接近 52 周低点（如有 Dataroma 数据）
        week52 = fd.get("week52_low", 0) if fin_data else 0
        current = fd.get("current_price", 0) if fin_data else 0
        if week52 > 0 and current > 0:
            pct_above = (current - week52) / week52 * 100
            if pct_above <= 5:
                strength += 1
                reasons.append(f"距52周低点{pct_above:.1f}%")

        return {
            "is_contrarian": strength >= 2,
            "strength": strength,
            "reasons": reasons,
            "label": "逆向机会" if strength >= 3 else ("弱逆向信号" if strength >= 2 else ""),
        }

    # ── 综合评分 ────────────────────────────────
    def score_stock(self, symbol: str, current_price: float = None,
                    fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        对单只股票进行五维综合评分

        Args:
            symbol: 股票代码
            current_price: 当前价格
            fin_data: 财务数据字典 {symbol: {ev, fcf_ttm, market_cap, ...}}

        Returns: StockScore 字典
        """
        holdings = self._stock_index.get(symbol, [])

        # 基本信息
        name = ""
        market = ""
        for h in holdings:
            if not name:
                name = h.get("stock_name", "")
            if not market:
                market = h.get("market", self.get_investor_market(h.get("investor", "")))

        # D1-D5 评分
        d1, r1, d1_detail = self.score_consensus(symbol)
        d2, r2, d2_detail = self.score_position_change(symbol)
        d3, r3, d3_detail = self.score_concentration(symbol)
        d4, r4, d4_detail = self.score_time_decay(symbol)
        d5, r5, d5_detail = self.score_valuation_safety(symbol, current_price, fin_data)

        # F1: Hidden PE 检测
        hidden_pe = self.detect_hidden_pe(symbol, fin_data)

        # D6: 食人族指数 (Cannibal Score, 0-5)
        cannibal = self._detect_cannibal(symbol, fin_data)
        d6 = cannibal.get("score", 0)
        r6 = cannibal.get("reason", "")

        # Barbell 分类: 深度价值 vs 复利机器
        barbell = self._classify_barbell(symbol, fin_data)

        # 欺诈风险检测（中国市场）
        fraud = self._check_fraud_risk(symbol, fin_data)

        # 5 分钟快速排除
        quick_pass = self._quick_pass_filter(symbol, fin_data)

        # 逆向机会检测
        contrarian = self._detect_contrarian_opportunity(symbol, fin_data)

        # 应用欺诈扣分
        total = d1 + d2 + d3 + d4 + d5 + d6 + fraud.get("score_adjustment", 0)
        signal = get_signal_label(total)

        # 置信度判断
        confidence = "high"
        if d4 < 7:  # 数据较旧
            confidence = "medium"
        if d4 < 4:  # 数据严重过时
            confidence = "low"
        if d1 < 12 and total >= 65:  # 高分但低共识，可能异常
            confidence = "medium"
        if d5_detail.get("scored") == False and d5_detail.get("method") == "none":
            confidence = "low"  # 无法估值 → 降置信度
        if fraud["risk_level"] == "high":
            confidence = "low"  # 高欺诈风险 → 降置信度

        # 数据源
        sources = list(set(h.get("source", "unknown") for h in holdings))

        result = {
            "symbol": symbol,
            "name": name,
            "market": market,
            # 6维评分
            "d1_consensus": d1,
            "d2_position_change": d2,
            "d3_concentration": d3,
            "d4_time_decay": d4,
            "d5_valuation": d5,
            "d6_cannibal": d6,
            "total_score": total,
            # 评分理由
            "r1": r1,
            "r2": r2,
            "r3": r3,
            "r4": r4,
            "r5": r5,
            "r6": r6,
            # 估值详情
            "d5_detail": d5_detail,
            # D6 详情
            "cannibal_detail": cannibal,
            # F1: Hidden PE
            "hidden_pe": hidden_pe,
            # Barbell 分类
            "barbell": barbell,
            # 欺诈风险
            "fraud_risk": fraud,
            # 快速排除
            "quick_pass": quick_pass,
            # 逆向信号
            "contrarian": contrarian,
            # 共识详情
            "holders": [h["investor"] for h in holdings],
            "holder_count": len(holdings),
            "new_buyers": d2_detail.get("new_buyers", []),
            "increasers": d2_detail.get("increasers", []),
            # 信号
            "signal": signal,
            "confidence": confidence,
            "source": ", ".join(sources),
        }

        return result

    # ── 克隆链检测 (Clone Chain Detection) ──────
    def detect_clone_chains(self) -> List[Dict[str, Any]]:
        """
        克隆链追踪：检测「A大师买入→B大师跟随（<90天）」模式

        帕伯莱: "当一位我尊重的投资者买入后，另一位跟进时，信号更强"

        算法:
          1. 对每只股票，收集所有投资者的首次持仓日期
          2. 找出最早者（领导者）
          3. 找出 90 天内跟进的投资者（跟随者）
          4. 至少 2 位跟随者才构成克隆链

        Returns: [{symbol, name, chain: [{investor, first_seen, tier, delay_days}], leader, confidence}]
        """
        from datetime import datetime, timedelta

        chains = []

        for symbol, holdings in self._stock_index.items():
            if len(holdings) < 2:
                continue

            # 收集每个投资者的首次出现日期
            investor_dates = {}
            for h in holdings:
                investor = h.get("investor", "")
                if not investor:
                    continue
                # 优先用 quarter_end，其次 filing_date
                date_str = h.get("quarter_end") or h.get("filing_date", "")
                if not date_str:
                    continue
                try:
                    dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
                except ValueError:
                    try:
                        dt = datetime.strptime(date_str[:8], "%Y%m%d")
                    except ValueError:
                        continue
                if investor not in investor_dates or dt < investor_dates[investor]:
                    investor_dates[investor] = dt

            if len(investor_dates) < 2:
                continue

            # 找出最早进入者（Leader）
            sorted_entries = sorted(investor_dates.items(), key=lambda x: x[1])
            leader_name, leader_date = sorted_entries[0]

            # 找出 90 天内的追随者（排除 Tier3 国家队）
            followers = []
            for inv_name, inv_date in sorted_entries[1:]:
                delay = (inv_date - leader_date).days
                tier = self.get_investor_tier(inv_name)
                if delay <= 90 and tier < 3:
                    followers.append({
                        "investor": inv_name,
                        "tier": tier,
                        "first_seen": inv_date.strftime("%Y-%m-%d"),
                        "delay_days": delay,
                    })

            if len(followers) >= 1:  # 至少1位追随者
                # 置信度：Tier1 跟随→高, 2人以上跟→中
                confidence = "low"
                tier1_followers = [f for f in followers if f["tier"] == 1]
                if len(tier1_followers) >= 1:
                    confidence = "high"
                elif len(followers) >= 2:
                    confidence = "medium"

                chains.append({
                    "symbol": symbol,
                    "name": holdings[0].get("stock_name", ""),
                    "chain": followers,
                    "leader": {
                        "investor": leader_name,
                        "tier": self.get_investor_tier(leader_name),
                        "first_seen": leader_date.strftime("%Y-%m-%d"),
                    },
                    "confidence": confidence,
                })

        # 按置信度排序
        confidence_order = {"high": 0, "medium": 1, "low": 2}
        chains.sort(key=lambda c: (confidence_order.get(c["confidence"], 3), -len(c["chain"])))

        return chains

    def evaluate_all(self, current_prices: Dict[str, float] = None,
                     fin_data: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        对所有共识股票进行评分

        Args:
            current_prices: {symbol: price}
            fin_data: 财务数据字典 {symbol: {ev, fcf_ttm, market_cap}}

        Returns: 完整评分结果字典
        """
        current_prices = current_prices or {}
        fin_data = fin_data or {}

        # 识别所有股票
        all_symbols = list(self._stock_index.keys())

        # 按共识人数排序（多到少）
        symbol_holders = {
            sym: len(holdings) for sym, holdings in self._stock_index.items()
        }
        all_symbols.sort(key=lambda s: symbol_holders.get(s, 0), reverse=True)

        scores = {}
        hidden_pe_list = []       # 潜在PE=1的股票收集
        cannibal_list = []        # 食人族股票收集
        deep_value_list = []      # 深度价值（Barbell）
        compounder_list = []      # 复利机器（Barbell）
        fraud_risk_list = []      # 欺诈风险
        contrarian_list = []      # 逆向机会
        quick_pass_fails = []     # 快速排除不通过
        summary = {
            "strong_clone": [],
            "active_follow": [],
            "watch_wait": [],
            "defer": [],
        }

        for symbol in all_symbols:
            price = current_prices.get(symbol)
            score_result = self.score_stock(symbol, price, fin_data)
            scores[symbol] = score_result

            # 收集 Hidden PE
            if score_result.get("hidden_pe", {}).get("hidden_pe"):
                hidden_pe_list.append({
                    "symbol": symbol,
                    "name": score_result["name"],
                    "level": score_result["hidden_pe"].get("level", ""),
                    "payback_years": score_result["hidden_pe"].get("payback_years"),
                    "score": score_result["total_score"],
                })

            # 收集 食人族 (Cannibal >= 2)
            cannibal_detail = score_result.get("cannibal_detail", {})
            if cannibal_detail.get("score", 0) >= 2:
                cannibal_list.append({
                    "symbol": symbol,
                    "name": score_result["name"],
                    "level": cannibal_detail.get("level", ""),
                    "buyback_pct": cannibal_detail.get("buyback_3yr_pct"),
                    "earnings_cagr": cannibal_detail.get("earnings_cagr_3yr"),
                    "score": score_result["total_score"],
                })

            # 收集 Barbell 分类
            barbell = score_result.get("barbell", {})
            if barbell.get("style") == "deep_value":
                deep_value_list.append({"symbol": symbol, "name": score_result["name"],
                                        "confidence": barbell.get("confidence", 0),
                                        "reasons": barbell.get("reasons", [])})
            elif barbell.get("style") == "compounder":
                compounder_list.append({"symbol": symbol, "name": score_result["name"],
                                        "confidence": barbell.get("confidence", 0),
                                        "reasons": barbell.get("reasons", [])})

            # 收集欺诈风险
            fraud = score_result.get("fraud_risk", {})
            if fraud.get("risk_level") in ("high", "medium"):
                fraud_risk_list.append({"symbol": symbol, "name": score_result["name"],
                                        "risk_level": fraud["risk_level"],
                                        "flags": fraud.get("flags", []),
                                        "deduction": fraud.get("score_adjustment", 0)})

            # 收集逆向机会
            contrarian = score_result.get("contrarian", {})
            if contrarian.get("is_contrarian"):
                contrarian_list.append({"symbol": symbol, "name": score_result["name"],
                                        "strength": contrarian.get("strength", 0),
                                        "reasons": contrarian.get("reasons", [])})

            # 收集快速排除失败
            qp = score_result.get("quick_pass", {})
            if not qp.get("pass", True):
                quick_pass_fails.append({"symbol": symbol, "name": score_result["name"],
                                         "failures": qp.get("failures", [])})

            # 分类
            signal_key = None
            for key in ["strong_clone", "active_follow", "watch_wait", "defer"]:
                if score_result["total_score"] >= SIGNAL_THRESHOLDS[key]["score_min"]:
                    signal_key = key
                    break
            if signal_key:
                summary[signal_key].append(symbol)

        # 统计
        total_investors = len(self.holdings_by_investor)
        consensus_stocks = sum(
            1 for sym, holdings in self._stock_index.items()
            if len(holdings) >= 3
        )

        # 克隆链检测
        clone_chains = self.detect_clone_chains()

        # 按 Barbell 风格分组
        deep_value_list.sort(key=lambda x: (-x["confidence"], x["symbol"]))
        compounder_list.sort(key=lambda x: (-x["confidence"], x["symbol"]))

        return {
            "total_investors": total_investors,
            "total_unique_stocks": len(all_symbols),
            "consensus_stocks": consensus_stocks,
            "holdings_by_investor": self.holdings_by_investor,
            "scores": scores,
            "summary": summary,
            "hidden_pe_stocks": hidden_pe_list,       # F1
            "cannibal_stocks": cannibal_list,         # D6
            "clone_chains": clone_chains,              # 克隆链
            "deep_value_stocks": deep_value_list,      # Barbell: 深度价值
            "compounder_stocks": compounder_list,      # Barbell: 复利机器
            "fraud_risk_stocks": fraud_risk_list,      # 欺诈风险
            "contrarian_stocks": contrarian_list,       # 逆向机会
            "quick_pass_fails": quick_pass_fails,       # 快速排除
        }


# ═══════════════════════════════════════════════════════════
# 独立运行入口（调试用，类似 weekly_harness 的 dividend_evaluator.py main）
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # 使用 fallback 数据测试
    from data_sources.fallback_data import FALLBACK_HOLDINGS

    print("=" * 60)
    print("Pabrai Cloner — 核心评估引擎测试")
    print("=" * 60)

    evaluator = ClonerEvaluator(FALLBACK_HOLDINGS)
    result = evaluator.evaluate_all()

    print(f"\n追踪投资者: {result['total_investors']}位")
    print(f"覆盖股票: {result['total_unique_stocks']}只")
    print(f"共识股票(3+大师): {result['consensus_stocks']}只")

    print("\n── 信号摘要 ──")
    for signal, symbols in result["summary"].items():
        print(f"  {signal}: {len(symbols)}只 — {', '.join(symbols[:5])}")

    print("\n── TOP10 评分 ──")
    sorted_scores = sorted(
        result["scores"].values(),
        key=lambda x: x["total_score"],
        reverse=True
    )
    for i, s in enumerate(sorted_scores[:10]):
        print(f"  {i+1}. {s['symbol']:8s} ({s['name']:20s}) "
              f"D1={s['d1_consensus']:2d} D2={s['d2_position_change']:2d} "
              f"D3={s['d3_concentration']:2d} D4={s['d4_time_decay']:2d} "
              f"D5={s['d5_valuation']:2d} D6={s.get('d6_cannibal', 0):2d} "
              f"| 总={s['total_score']:3d} → {s['signal']}")
