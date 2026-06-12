"""
dataroma_fetcher.py — Dataroma 大师持仓爬虫
=============================================
帕伯莱推荐的数据源: "go on Dataroma to see who owns what"

Dataroma 提供 SEC 13F 缺失的关键信息:
  1. 仓位占比 (%) — 大师对每只股票的真实信念度
  2. 近期操作 — 买入/加仓/减仓/清仓 + 变动百分比
  3. 52 周高低 — 用于逆向机会判断
  4. Top "big bets" — 高集中度持仓

数据源降级链:
  Primary   → dataroma.com (实时大师持仓)
  Fallback  → SEC 13F EDGAR (季度延迟 45 天)

URL 格式:
  单大师持仓: https://www.dataroma.com/m/holdings.php?m=BRK
  首页聚合:   https://www.dataroma.com/m/home.php
"""

import re
import time
import logging
from typing import Dict, List, Optional, Tuple
from urllib.request import Request, urlopen
from urllib.error import URLError
from html.parser import HTMLParser

logger = logging.getLogger(__name__)

# ── Dataroma 大师代码 → 我们的投资者名称 ──
DATAROMA_CODE_MAP = {
    "BRK": "Warren Buffett",
    "MKL": "Tom Gayner",
    "LUK": "Li Lu",
    "PAB": "Mohnish Pabrai",
    "GRN": "Joel Greenblatt",
    "BPT": "Seth Klarman",
    "OAK": "Howard Marks",
    "PSQ": "Bill Ackman",
    "GRC": "David Einhorn",
    "SCI": "Michael Burry",
    "FSM": "Terry Smith",
    "CHA": "Chuck Akre",
    "DQS": "Stanley Druckenmiller",
    "COB": "Francisco García Paramés",
    "SPI": "Guy Spier",
}


class HoldingsTableParser(HTMLParser):
    """轻量级 HTML 解析器: 提取 holdings 页面的持仓表格"""

    def __init__(self):
        super().__init__()
        self.in_table = False
        self.in_row = False
        self.in_cell = False
        self.cell_idx = 0  # 当前单元格在行中的位置
        self.current_row: List[str] = []
        self.rows: List[List[str]] = []
        self.current_tag = ""
        self._skip_header = True
        self._header_seen = 0

        # 迷你状态机: 抓取页面级别的数据
        self.in_total_value = False
        self.total_value: Optional[str] = None
        self.in_stock_count = False
        self.stock_count: Optional[int] = None
        self.portfolio_date: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        cls = attrs_dict.get("class", "")

        if tag == "table":
            self.in_table = True
            self.rows = []
            self._skip_header = True

        if self.in_table and tag == "tr":
            self.in_row = True
            self.current_row = []
            self.cell_idx = 0

        if self.in_row and tag in ("td", "th"):
            self.in_cell = True
            self.current_tag = tag

    def handle_endtag(self, tag):
        if tag == "table":
            self.in_table = False
        if self.in_row and tag == "tr":
            self.in_row = False
            if self.current_row and not self._skip_header:
                self.rows.append(self.current_row)
            self._skip_header = False  # 只跳第一行 header
        if self.in_cell and tag in ("td", "th"):
            self.in_cell = False
            self.cell_idx += 1

    def handle_data(self, data):
        data = data.strip()
        if not data:
            return

        if self.in_cell:
            # 如果当前 cell 已有内容则追加，否则新建
            while len(self.current_row) <= self.cell_idx:
                self.current_row.append("")
            self.current_row[self.cell_idx] += (" " + data) if self.current_row[self.cell_idx] else data


def _fetch_url(url: str, retries: int = 2) -> Optional[str]:
    """温和的 HTTP GET 请求"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    }
    for attempt in range(retries):
        try:
            req = Request(url, headers=headers)
            with urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except URLError as e:
            logger.debug(f"[dataroma] {url} attempt {attempt+1}: {e}")
            time.sleep(1)
    return None


def _parse_pct(val: str) -> float:
    """将 '12.34%' 等格式转为浮点数"""
    if not val:
        return 0.0
    val = val.replace("%", "").replace(",", "").strip()
    try:
        return float(val)
    except ValueError:
        return 0.0


def _parse_dollar(val: str) -> float:
    """将 '$1,234,567' 等格式转为浮点数"""
    if not val:
        return 0.0
    val = val.replace("$", "").replace(",", "").strip()
    try:
        return float(val)
    except ValueError:
        return 0.0


def _parse_shares(val: str) -> float:
    """将 '1,234,567' 格式转为整数浮点"""
    if not val:
        return 0.0
    val = val.replace(",", "").strip()
    try:
        return float(val)
    except ValueError:
        return 0.0


class DataromaFetcher:
    """Dataroma 大师持仓数据获取器"""

    BASE_URL = "https://www.dataroma.com/m"

    def __init__(self):
        self._cache: Dict[str, List[Dict]] = {}

    def get_superinvestor_holdings(self, code: str) -> List[Dict]:
        """
        获取单个大师的完整持仓列表

        Args:
            code: Dataroma 大师缩写，如 'BRK' (Buffett)

        Returns:
            [{symbol, name, pct_of_portfolio, activity, shares, value,
              reported_price, current_price, pct_change, week52_low, week52_high}, ...]
        """
        if code in self._cache:
            return self._cache[code]

        url = f"{self.BASE_URL}/holdings.php?m={code}"
        html = _fetch_url(url)
        if not html:
            logger.warning(f"[dataroma] 无法获取 {code} 持仓: {url}")
            return []

        parser = HoldingsTableParser()
        try:
            parser.feed(html)
        except Exception as e:
            logger.warning(f"[dataroma] 解析 {code} 失败: {e}")
            return []

        holdings = []
        for row in parser.rows:
            if len(row) < 4:
                continue

            # Dataroma 表格列:
            # 0: symbol + name (可能含 history 链接文本)
            # 1: % of portfolio
            # 2: activity (buy/sell + pct)
            # 3: shares
            # 4: reported price
            # 5: value ($)
            # 6: current price
            # 7: +/- reported price (%)
            # 8: 52w low
            # 9: 52w high

            # 提取 symbol + name（单元格常含 <a> anchor text）
            symbol_name = row[0] if len(row) > 0 else ""
            # 格式: "AAPL - Apple Inc." 或 "AAPL"
            parts = symbol_name.split(" - ", 1)
            symbol = parts[0].strip() if parts else ""
            name = parts[1].strip() if len(parts) > 1 else ""

            if not symbol or len(symbol) > 10:
                # 跳过无效行
                continue

            holding = {
                "symbol": symbol,
                "name": name,
                "source": "dataroma",
                "dataroma_code": code,
                "pct_of_portfolio": _parse_pct(row[1]) if len(row) > 1 else 0.0,
                "activity": row[2].strip() if len(row) > 2 else "",
                "shares": _parse_shares(row[3]) if len(row) > 3 else 0.0,
                "reported_price": _parse_dollar(row[4]) if len(row) > 4 else 0.0,
                "value": _parse_dollar(row[5]) if len(row) > 5 else 0.0,
                "current_price": _parse_dollar(row[6]) if len(row) > 6 else 0.0,
                "pct_change": _parse_pct(row[7]) if len(row) > 7 else 0.0,
                "week52_low": _parse_dollar(row[8]) if len(row) > 8 else 0.0,
                "week52_high": _parse_dollar(row[9]) if len(row) > 9 else 0.0,
            }

            holdings.append(holding)

        self._cache[code] = holdings
        logger.info(f"[dataroma] {code}: {len(holdings)} 只持仓")
        return holdings

    def get_holdings_by_investor(self, investor_name: str) -> List[Dict]:
        """
        通过我们的投资者名称获取 Dataroma 持仓

        会尝试反向查找 DATAROMA_CODE_MAP
        """
        # 查找 Dataroma 代码
        code = None
        for dr_code, inv_name in DATAROMA_CODE_MAP.items():
            if inv_name.lower() == investor_name.lower():
                code = dr_code
                break

        if not code:
            # 尝试名字部分匹配
            name_lower = investor_name.lower()
            for dr_code, inv_name in DATAROMA_CODE_MAP.items():
                if name_lower in inv_name.lower() or inv_name.lower() in name_lower:
                    code = dr_code
                    break

        if not code:
            logger.debug(f"[dataroma] 未找到 {investor_name} 的 Dataroma 代码")
            return []

        return self.get_superinvestor_holdings(code)

    def get_enriched_holdings(self) -> Dict[str, List[Dict]]:
        """
        获取所有已映射大师的 Dataroma 持仓
        
        Returns: {investor_name: [holding_dicts, ...]}
        """
        result = {}
        for dr_code, investor_name in DATAROMA_CODE_MAP.items():
            holdings = self.get_superinvestor_holdings(dr_code)
            if holdings:
                result[investor_name] = holdings
            time.sleep(0.5)  # 温和限流
        return result

    def find_holdings_by_symbol(self, symbol: str) -> List[Dict]:
        """
        反向查找: 哪些大师持有该股票，仓位占比多少

        Args:
            symbol: 股票代码，如 'AAPL', 'GOOGL'

        Returns:
            [{investor, pct_of_portfolio, activity, value}, ...]
        """
        results = []
        for dr_code, investor_name in DATAROMA_CODE_MAP.items():
            holdings = self.get_superinvestor_holdings(dr_code)
            for h in holdings:
                if h["symbol"].upper() == symbol.upper():
                    results.append({
                        "investor": investor_name,
                        "pct_of_portfolio": h["pct_of_portfolio"],
                        "activity": h["activity"],
                        "value": h["value"],
                        "dataroma_code": dr_code,
                    })
                    break  # 每个大师最多一次
            time.sleep(0.3)
        return results

    def get_top_10_consensus(self) -> List[Dict]:
        """
        获取 Dataroma 首页的 Top 10 Most Owned Stocks

        这些是最多大师持有的股票 — 直接用于 D1 共识分数增强
        """
        html = _fetch_url(f"{self.BASE_URL}/home.php")
        if not html:
            return []

        # 匹配 Top 10 most owned stocks 区块
        # 格式: <a href=".../stock.php?sym=SYM">SYM - Name</a>
        pattern = r'<a\s+href="[^"]*stock\.php\?sym=([^"]+)"[^>]*>\s*(.*?)\s*</a>'
        matches = re.findall(pattern, html, re.DOTALL)

        results = []
        for sym, name in matches:
            sym = sym.strip()
            name = re.sub(r'<[^>]+>', '', name).strip()
            if sym and len(sym) <= 10:
                results.append({"symbol": sym, "name": name, "source": "dataroma_top10"})

        # 只取前10个（页面可能还有其他 stock.php 链接）
        return results[:10]

    def get_big_bets(self) -> List[Dict]:
        """
        获取 Dataroma 的 Top "big bets"

        条件: 单一持仓占组合比例最高的股票
        帕伯莱: "如果一个大师把 10%+ 仓位放在一只股票，这是高信念信号"

        Returns:
            [{symbol, name, max_pct, owner_count}, ...]
        """
        html = _fetch_url(f"{self.BASE_URL}/home.php")
        if not html:
            return []

        # Big bets 是一个表格，每行: 股票, Max %, Ownership count
        # 实际解析较复杂，用正则提取
        results = []
        # 定位 big bets 表格后的链接
        pattern = r'<a\s+href="/m/stock\.php\?sym=([^"]+)">([^<]+)</a>.*?(\d+\.?\d*)%\s*</td>\s*<td[^>]*>\s*(\d+)'
        matches = re.findall(pattern, html, re.DOTALL)
        for sym, name, pct, count in matches:
            results.append({
                "symbol": sym.strip(),
                "name": name.strip(),
                "max_pct_of_portfolio": float(pct),
                "owner_count": int(count),
                "source": "dataroma_big_bets",
            })
        return results

    def get_stocks_near_52w_low(self) -> List[Dict]:
        """
        获取接近 52 周低点的持仓股票

        Dataroma 首页: "5% or greater holdings near 52 week low"
        帕伯莱: 市场最厌恶的地方 = 最大的安全边际

        Returns:
            [{symbol, name, pct_above_52w_low}, ...]
        """
        html = _fetch_url(f"{self.BASE_URL}/home.php")
        if not html:
            return []

        results = []
        # 匹配: 股票链接 + 距离低点百分比
        pattern = r'<a\s+href="/m/stock\.php\?sym=([^"]+)">([^<]+)</a>.*?(\d+\.?\d*)%\s+above\s+52\s+week\s+low'
        matches = re.findall(pattern, html, re.IGNORECASE | re.DOTALL)
        for sym, name, pct in matches:
            results.append({
                "symbol": sym.strip(),
                "name": name.strip(),
                "pct_above_52w_low": float(pct),
                "source": "dataroma_52w_low",
            })
        return results


# ── 便捷函数 ──

def quick_check(symbol: str) -> Dict[str, List]:
    """
    快速查询: 哪些大师持有该股票

    Example:
        >>> quick_check('AAPL')
        {'AAPL': [{'investor': 'Warren Buffett', 'pct': 42.1}, ...]}
    """
    fetcher = DataromaFetcher()
    results = fetcher.find_holdings_by_symbol(symbol)
    return {
        symbol: [
            {"investor": r["investor"], "pct": r["pct_of_portfolio"], "activity": r["activity"]}
            for r in results
        ]
    }
