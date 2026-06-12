#!/usr/bin/env python3
"""
CUSIP 到 Ticker 的映射工具
===========================
四层降级策略:
  L1. 静态 CUSIP 字典 (COMMON_CUSIP_MAP) — 零延迟
  L2. 静态公司名字典 (NAME_TO_TICKER)     — 零延迟
  L3. OpenFIGI API  (动态批量查询)        — 免费，无需 API key
  L4. 保留原始 CUSIP（标记 unmapped）

OpenFIGI 规则:
  - 无 API key 时每批最多 10 个，有 API key 时每批最多 100 个
  - 返回的 securityType2 == "Fixed Income" 或 marketSector != "Equity" 为债券，跳过
  - 结果写入本地 JSON 缓存（data/cusip_cache.json），避免重复调用
"""
import json
import logging
import re
import time
from pathlib import Path
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# 缓存路径（相对项目根目录）
# ──────────────────────────────────────────────────────────────
_CACHE_PATH = Path(__file__).parent.parent / "data" / "cusip_cache.json"

# OpenFIGI 接口
_OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"

# 无 API key 时每批上限
_BATCH_SIZE_NO_KEY = 10
# 有 API key 时每批上限
_BATCH_SIZE_WITH_KEY = 100

# 优先选取的交易所代码（US 主要交易所）
_PREFERRED_EXCH = {"US", "UN", "UA", "UW", "UQ", "UP", "UC"}

# 非权益类证券的 marketSector（跳过，不做 ticker 映射）
_SKIP_SECTORS = {"Fixed Income", "Municipal", "Money Market", "Mortgage"}


# ═══════════════════════════════════════════════════════════
# 常见股票的 CUSIP → Ticker 静态映射
# ═══════════════════════════════════════════════════════════

COMMON_CUSIP_MAP = {
    # ── 科技 ──
    "037833100": "AAPL",   # Apple
    "594918104": "MSFT",   # Microsoft
    "02079K305": "GOOGL",  # Alphabet Class A (also 02079K107)
    "02079K107": "GOOGL",  # Alphabet Class A
    "38259P508": "GOOGL",  # Alphabet Class A (alt)
    "02079K300": "GOOG",   # Alphabet Class C
    "717081103": "GOOG",   # Alphabet Class C (alt)
    "30303M102": "META",   # Meta Platforms
    "023135106": "AMZN",   # Amazon
    "02376R102": "AMZN",   # Amazon (alt)
    "025816109": "AMZN",   # Amazon (alt2)
    "88160R101": "TSLA",   # Tesla
    "67066G104": "NVDA",   # NVIDIA
    "11135F101": "AVGO",   # Broadcom
    "903339101": "UBER",   # Uber
    "741503403": "NFLX",   # Netflix
    "013817101": "ADBE",   # Adobe
    "79466L302": "CRM",    # Salesforce
    "17275R102": "CSCO",   # Cisco
    "442589109": "INTC",   # Intel
    "458140100": "AMD",    # Advanced Micro Devices
    "09857L108": "NOW",    # ServiceNow
    "007903107": "NFLX",   # Netflix (alt)
    "882508104": "ORCL",   # Oracle
    "70450Y103": "PLTR",   # Palantir
    "539830109": "SNOW",   # Snowflake
    "874039100": "TSM",    # Taiwan Semiconductor
    "69608A108": "PANW",   # Palo Alto Networks
    "30040W108": "CRWD",   # CrowdStrike
    # ── 金融 ──
    "060505104": "BAC",    # Bank of America
    "229799106": "BAC",    # Bank of America (alt)
    "071813109": "BAC",    # Bank of America (alt2)
    "166764100": "CVX",    # Chevron
    "20030N101": "CVX",    # Chevron (alt)
    "05964H105": "BRK-B",  # Berkshire Hathaway Class B
    "09852R104": "BRK-B",  # Berkshire Hathaway Class B (alt)
    "126650100": "COF",    # Capital One
    "14040H105": "COF",    # Capital One (alt CUSIP)
    "149123101": "C",      # Citigroup
    "46625H100": "GS",     # Goldman Sachs
    "456788108": "JPM",    # JPMorgan Chase
    "617446448": "MA",     # Mastercard
    "57636Q104": "MS",     # Morgan Stanley
    "693475105": "OXY",    # Occidental Petroleum
    "713448108": "PG",     # Procter & Gamble
    "00206R102": "AFL",    # Aflac
    "78462F103": "SPY",    # SPDR S&P 500 ETF
    "78467X109": "IVV",    # iShares Core S&P 500
    "464287200": "AGG",    # iShares Core US Aggregate Bond
    "464287432": "IVW",    # iShares S&P 500 Growth ETF
    "464287655": "IJH",    # iShares Core S&P Mid-Cap
    "464287507": "IJR",    # iShares Core S&P Small-Cap
    "464288513": "IWM",    # iShares Russell 2000
    "46428Q109": "DIA",    # SPDR Dow Jones Industrial Average
    "92189F676": "QQQ",    # Invesco QQQ Trust
    "46090E103": "QQQ",    # Invesco QQQ Trust (alt CUSIP)
    "78468R556": "VOO",    # Vanguard S&P 500 ETF
    "78463V107": "GLD",    # SPDR Gold Shares
    "366511104": "GLD",    # SPDR Gold (alt)
    "808170106": "TMUS",   # T-Mobile
    "501044101": "DHR",    # Danaher
    "247361702": "SPG",    # Simon Property Group (REIT)
    "500081104": "DD",     # DuPont
    "650111107": "CVS",    # CVS Health
    "191216100": "KO",     # Coca-Cola
    "438516106": "HD",     # Home Depot
    "494368103": "JNJ",    # Johnson & Johnson
    "21873S108": "V",      # Visa
    "22160K105": "COST",   # Costco
    "64110L106": "UNH",    # UnitedHealth
    "91324P102": "WMT",    # Walmart
    "595112103": "ABBV",   # AbbVie
    "436440101": "PFE",    # Pfizer
    "084670702": "BRK-B",  # Berkshire Hathaway Class B
    "947890109": "TMO",    # Thermo Fisher
    "68278B107": "CRM",    # Salesforce (alt)
    "04621X108": "T",      # AT&T
    "03753U106": "CHTR",   # Charter Communications
    "478160106": "KO",     # Coca-Cola
    "36467W109": "GILD",   # Gilead Sciences
    "81211K100": "GM",     # General Motors
    "81369Y506": "F",      # Ford
    "185123106": "MRK",    # Merck
    "49177J102": "HD",     # Home Depot (alt)
    "92939U106": "DIS",    # Walt Disney
    "088929104": "BABA",   # Alibaba
    "460690100": "BX",     # Blackstone
    "80004C200": "LQD",    # iShares iBoxx Investment Grade Corporate Bond
    "65339F655": "BIIB",   # Biogen
    "70975L107": "ABBV",   # AbbVie (alt)
    "87265H109": "LULU",   # Lululemon
    "83304AAK2": "LVMUY",  # LVMH (ADR)
    "G54950103": "LIN",    # Linde
    "M98068105": "MDT",    # Medtronic (alt)
    "55024UAF6": "NVDA",   # NVIDIA (alt CUSIP)
    "23918K108": "DVA",    # DaVita Inc
    "615369105": "MCO",    # Moody's Corp
    "829933100": "SIRI",   # Sirius XM
    "92343E102": "VRSN",   # VeriSign
    "10922N103": "BHF",    # Brighthouse Financial
    "16115Q308": "GTLS",   # Chart Industries
    "125896100": "CMS",    # CMS Energy
    "21871X109": "CRBG",   # Corebridge Financial
    "451107106": "IDA",    # IDACORP
    "45841N107": "IBKR",   # Interactive Brokers
    "465741106": "ITRI",   # Itron
    "58507V107": "MDLN",   # Medline Industries
    "87256C101": "TKO",    # TKO Group Holdings
    # ── 消费 ──
    "750166100": "SBUX",   # Starbucks
    "532457108": "MCD",    # McDonald's
    "59156R108": "MDLZ",   # Mondelez
    "369604103": "GILD",   # Gilead Sciences
    "38141G104": "COF",    # Capital One (alt)
    "24703M102": "COST",   # Costco
    "285512109": "SBUX",   # Starbucks
    "37940XAU6": "PYPL",   # PayPal
    "08572Q101": "BKNG",   # Booking Holdings
    "30231G102": "DE",     # Deere
    "31428X106": "DXCM",   # DexCom
    "34354P105": "ECL",    # Ecolab
    "25746U109": "CAT",    # Caterpillar
    "06738B108": "AZO",    # AutoZone
    "271085104": "CCI",    # Crown Castle
    "276090100": "CL",     # Colgate-Palmolive
    "256677105": "CSX",    # CSX Corp
    "654106103": "NEE",    # NextEra Energy
    "600388108": "MO",     # Altria
    "618545104": "MSCI",   # MSCI
    "723787107": "QCOM",   # Qualcomm
    "74144T108": "RTX",    # RTX Corp
    "786106109": "SIRI",   # Sirius XM
    "818090101": "TXN",    # Texas Instruments
    "832696205": "UNP",    # Union Pacific
    "862340106": "VZ",     # Verizon
    "872590104": "WFC",    # Wells Fargo
    "87849W109": "WMT",    # Walmart
    "189054109": "CMCSA",  # Comcast
    "704326107": "PYPL",   # PayPal
    "05588G102": "ATVI",   # Activision Blizzard
    # ── 能源 ──
    "358029106": "XOM",    # Exxon Mobil
    "903944108": "XOM",    # Exxon Mobil (alt)
    # ── 医疗 ──
    "053015103": "AMGN",   # Amgen
    "500754106": "LLY",    # Eli Lilly
    "58933Y105": "MRK",    # Merck
    "674599105": "PFE",    # Pfizer
    # ── 债券/ETF ──
    "464288513": "IWM",    # iShares Russell 2000 ETF
    "574551104": "MA",     # Mastercard (alt)
    "02005N100": "ALLY",   # Ally Financial
}


# ═══════════════════════════════════════════════════════════
# 公司名 → Ticker 映射（CUSIP 失败时的二次查找）
# ═══════════════════════════════════════════════════════════

NAME_TO_TICKER = {
    "APPLE INC": "AAPL",
    "MICROSOFT CORP": "MSFT",
    "ALPHABET INC": "GOOGL",
    "ALPHABET INC CAP STK CL A": "GOOGL",
    "ALPHABET INC CAP STK CL C": "GOOG",
    "META PLATFORMS INC": "META",
    "AMAZON COM INC": "AMZN",
    "TESLA INC": "TSLA",
    "NVIDIA CORPORATION": "NVDA",
    "NVIDIA CORP": "NVDA",
    "BROADCOM INC": "AVGO",
    "UBER TECHNOLOGIES INC": "UBER",
    "NETFLIX INC": "NFLX",
    "ADOBE INC": "ADBE",
    "SALESFORCE INC": "CRM",
    "CISCO SYSTEMS INC": "CSCO",
    "INTEL CORP": "INTC",
    "ADVANCED MICRO DEVICES INC": "AMD",
    "ORACLE CORP": "ORCL",
    "PALANTIR TECHNOLOGIES INC": "PLTR",
    "TAIWAN SEMICONDUCTOR MFG LTD": "TSM",
    "JPMORGAN CHASE & CO": "JPM",
    "BANK OF AMERICA CORP": "BAC",
    "BERKSHIRE HATHAWAY INC DEL": "BRK-B",
    "BERKSHIRE HATHAWAY INC": "BRK-B",
    "CAPITAL ONE FINANCIAL CORP": "COF",
    "CITIGROUP INC": "C",
    "GOLDMAN SACHS GROUP INC": "GS",
    "MASTERCARD INCORPORATED": "MA",
    "MORGAN STANLEY": "MS",
    "OCCIDENTAL PETE CORP": "OXY",
    "CHEVRON CORP NEW": "CVX",
    "PROCTER AND GAMBLE CO": "PG",
    "AFLAC INC": "AFL",
    "STATE STR SPDR S&P 500 ETF T": "SPY",
    "ISHARES TR CORE S&P 500 ETF": "IVV",
    "ISHARES TR CORE US AGGBD ET": "AGG",
    "ISHARES TR RUSSELL 2000 ETF": "IWM",
    "ISHARES TR S&P 500 GRWT ETF": "IVW",
    "ISHARES TR CORE S&P MCP ETF": "IJH",
    "SPDR DOW JONES INDL AVERAGE": "DIA",
    "INVESCO QQQ TR UNIT SER 1": "QQQ",
    "INVESCO QQQ TRUST SERIES 1": "QQQ",
    "VANGUARD INDEX FDS S&P 500 ETF": "VOO",
    "ISHARES TR IBOXX INV CP ETF": "LQD",
    "SPDR GOLD SHARES": "GLD",
    "COCA COLA CO": "KO",
    "HOME DEPOT INC": "HD",
    "JOHNSON & JOHNSON": "JNJ",
    "VISA INC": "V",
    "COSTCO WHOLESALE CORP": "COST",
    "UNITEDHEALTH GROUP INC": "UNH",
    "WALMART INC": "WMT",
    "ABBVIE INC": "ABBV",
    "PFIZER INC": "PFE",
    "THERMO FISHER SCIENTIFIC INC": "TMO",
    "AT&T INC": "T",
    "CHARTER COMMUNICATIONS INC": "CHTR",
    "LOCKHEED MARTIN CORP": "LMT",
    "GILEAD SCIENCES INC": "GILD",
    "GENERAL MOTORS CO": "GM",
    "FORD MOTOR CO": "F",
    "MERCK & CO INC": "MRK",
    "WALT DISNEY CO": "DIS",
    "ALIBABA GROUP HLDG LTD": "BABA",
    "BLACKSTONE INC": "BX",
    "BIOGEN INC": "BIIB",
    "LULULEMON ATHLETICA INC": "LULU",
    "LVMH MOET HENNESSY LOUIS VUITT": "LVMUY",
    "MEDTRONIC PLC": "MDT",
    "LINDE PLC": "LIN",
    "STARBUCKS CORP": "SBUX",
    "MCDONALDS CORP": "MCD",
    "MONDELEZ INTERNATIONAL INC": "MDLZ",
    "CVS HEALTH CORP": "CVS",
    "BOOKING HOLDINGS INC": "BKNG",
    "DEERE & CO": "DE",
    "DEXCOM INC": "DXCM",
    "ECOLAB INC": "ECL",
    "CATERPILLAR INC": "CAT",
    "ACTIVISION BLIZZARD INC": "ATVI",
    "AUTOZONE INC": "AZO",
    "CROWN CASTLE INC": "CCI",
    "COLGATE PALMOLIVE CO": "CL",
    "CSX CORP": "CSX",
    "NEXTERA ENERGY INC": "NEE",
    "ALTRIA GROUP INC": "MO",
    "MSCI INC": "MSCI",
    "QUALCOMM INC": "QCOM",
    "RTX CORPORATION": "RTX",
    "SIRIUS XM HOLDINGS INC": "SIRI",
    "TEXAS INSTRUMENTS INC": "TXN",
    "UNION PAC CORP": "UNP",
    "VERIZON COMMUNICATIONS INC": "VZ",
    "WELLS FARGO CO NEW": "WFC",
    "COMCAST CORP NEW": "CMCSA",
    "PAYPAL HOLDINGS INC": "PYPL",
    "EXXON MOBIL CORP": "XOM",
    "AMGEN INC": "AMGN",
    "ELI LILLY & CO": "LLY",
    "CROWDSTRIKE HLDGS INC": "CRWD",
    "PALO ALTO NETWORKS INC": "PANW",
    "T-MOBILE US INC": "TMUS",
    "DANAHER CORPORATION": "DHR",
    "DUPONT DE NEMOURS INC": "DD",
    "SIMON PROPERTY GROUP INC": "SPG",
    "S&P GLOBAL INC": "SPGI",
    "SERVICENOW INC": "NOW",
    "SNOWFLAKE INC": "SNOW",
    "DAVITA INC": "DVA",
    "MOODY'S CORP": "MCO",
    "VERISIGN INC": "VRSN",
    "BRIGHTHOUSE FINANCIAL INC": "BHF",
    "CHART INDUSTRIES INC": "GTLS",
    "CMS ENERGY CORP": "CMS",
    "COREBRIDGE FINANCIAL INC": "CRBG",
    "IDACORP INC": "IDA",
    "INTERACTIVE BROKERS GRO-CL A": "IBKR",
    "ITRON INC": "ITRI",
    "TKO GROUP HOLDINGS INC": "TKO",
}


def _normalize_name(name: str) -> str:
    """标准化公司名用于匹配"""
    if not name:
        return ""
    name = name.upper().strip()
    name = re.sub(r'\b(COM|INC|CORP|LTD|PLC|CO|NEW|DEL)\b', '', name)
    name = re.sub(r'\s+', ' ', name).strip()
    name = name.rstrip('.,;:')
    return name


# ═══════════════════════════════════════════════════════════
# OpenFIGI 磁盘缓存（持久化，跨进程复用）
# ═══════════════════════════════════════════════════════════

class _FigiCache:
    """磁盘缓存：{cusip -> ticker | None}"""

    def __init__(self, path: Path):
        self._path = path
        self._data: Dict[str, Optional[str]] = {}
        self._dirty = False
        self._load()

    def _load(self):
        """从磁盘加载缓存"""
        try:
            if self._path.exists():
                with open(self._path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
                logger.debug(f"[OpenFIGI] 缓存加载: {len(self._data)} 条记录 from {self._path}")
        except Exception as e:
            logger.warning(f"[OpenFIGI] 缓存加载失败: {e}，使用空缓存")
            self._data = {}

    def flush(self):
        """将缓存写回磁盘"""
        if not self._dirty:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            self._dirty = False
            logger.debug(f"[OpenFIGI] 缓存写入: {len(self._data)} 条记录")
        except Exception as e:
            logger.warning(f"[OpenFIGI] 缓存写入失败: {e}")

    def get(self, cusip: str) -> Optional[str]:
        """返回 ticker（None 表示已确认无法映射，KeyError 表示未查询过）"""
        if cusip in self._data:
            return self._data[cusip]
        raise KeyError(cusip)

    def set(self, cusip: str, ticker: Optional[str]):
        self._data[cusip] = ticker
        self._dirty = True

    def __contains__(self, cusip: str) -> bool:
        return cusip in self._data


# 全局缓存单例
_figi_cache: Optional[_FigiCache] = None


def _get_figi_cache() -> _FigiCache:
    global _figi_cache
    if _figi_cache is None:
        _figi_cache = _FigiCache(_CACHE_PATH)
    return _figi_cache


# ═══════════════════════════════════════════════════════════
# OpenFIGI API 调用
# ═══════════════════════════════════════════════════════════

def _query_openfigi_batch(cusips: List[str], api_key: str = "") -> Dict[str, Optional[str]]:
    """
    调用 OpenFIGI API 批量查询 CUSIP → Ticker

    规则:
    - 无 API key: 每批 ≤ 10 个
    - 有 API key: 每批 ≤ 100 个
    - 非权益类 (Fixed Income / Municipal 等) 返回 None（跳过，不污染评分）
    - 优先选主板美股交易所 (US / UN / UA / UW / UQ)

    Returns: {cusip: ticker_or_None}
    """
    results: Dict[str, Optional[str]] = {}
    if not cusips:
        return results

    batch_size = _BATCH_SIZE_WITH_KEY if api_key else _BATCH_SIZE_NO_KEY
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-OPENFIGI-APIKEY"] = api_key

    for i in range(0, len(cusips), batch_size):
        batch = cusips[i: i + batch_size]
        payload = [{"idType": "ID_CUSIP", "idValue": c} for c in batch]

        try:
            resp = requests.post(
                _OPENFIGI_URL,
                json=payload,
                headers=headers,
                timeout=15,
            )

            if resp.status_code == 429:
                # 触发限速：等待后重试一次
                logger.warning("[OpenFIGI] 触发限速 (429)，等待 12 秒后重试")
                time.sleep(12)
                resp = requests.post(_OPENFIGI_URL, json=payload, headers=headers, timeout=15)

            if resp.status_code == 429:
                # 二次限速：跳过本批，继续下一批
                logger.warning(f"[OpenFIGI] 批次 {i//batch_size+1} 再次 429，跳过")
                for c in batch:
                    results[c] = None
                time.sleep(3)
                continue

            if resp.status_code != 200:
                logger.warning(f"[OpenFIGI] 批次 {i//batch_size+1} 返回 {resp.status_code}，跳过")
                for c in batch:
                    results[c] = None
                continue

            data = resp.json()

        except Exception as e:
            logger.warning(f"[OpenFIGI] 网络请求失败: {e}，跳过批次 {i//batch_size+1}")
            for c in batch:
                results[c] = None
            continue

        for cusip, result in zip(batch, data):
            if "data" not in result or not result["data"]:
                results[cusip] = None
                continue

            # 挑选最佳结果
            best = _pick_best_figi_result(result["data"])
            results[cusip] = best

        # 批次间延迟（无 key 限速约 25 req/min = 2.4s 间隔）
        if not api_key and i + batch_size < len(cusips):
            time.sleep(2.5)

    return results


def _pick_best_figi_result(candidates: List[Dict]) -> Optional[str]:
    """
    从 OpenFIGI 候选结果中挑选最佳 Ticker

    逻辑:
    1. 过滤非权益类 (Fixed Income / Municipal 等)
    2. 优先选 US 主板交易所
    3. 取第一个合法 ticker
    """
    # 过滤非权益类
    equity_candidates = [
        d for d in candidates
        if d.get("marketSector") not in _SKIP_SECTORS
        and d.get("securityType2") not in ("Fixed Income", "Municipal Bond", "Note",
                                            "Bond", "Debenture", "Convertible")
    ]

    if not equity_candidates:
        return None  # 全是债券/期权，不适合做 ticker 映射

    # 优先选主板交易所
    preferred = [d for d in equity_candidates if d.get("exchCode") in _PREFERRED_EXCH]
    candidates_to_use = preferred if preferred else equity_candidates

    # 取 ticker，去掉空白
    for d in candidates_to_use:
        ticker = (d.get("ticker") or "").strip()
        if ticker and " " not in ticker:  # 过滤 "BILL 0 04/01/30" 这类债券名
            return ticker

    return None


# ═══════════════════════════════════════════════════════════
# 主映射器
# ═══════════════════════════════════════════════════════════

class CusipTickerMapper:
    """
    CUSIP 到 Ticker 映射器 — 四层降级

    L1. 静态 CUSIP 字典
    L2. 静态公司名字典
    L3. OpenFIGI API（带磁盘缓存）
    L4. 保留 CUSIP 原始值（标记 unmapped）
    """

    def __init__(self, openfigi_api_key: str = ""):
        self.mapping = dict(COMMON_CUSIP_MAP)
        self.name_map = dict(NAME_TO_TICKER)
        self._api_key = openfigi_api_key
        self._built = False
        self._cache = _get_figi_cache()

    def _ensure_name_index(self):
        """懒加载构建公司名模糊匹配索引"""
        if self._built:
            return
        self._name_index: Dict[str, str] = {}
        for name, ticker in self.name_map.items():
            norm = _normalize_name(name)
            self._name_index[norm] = ticker
        self._built = True

    def get_ticker(self, cusip: str, issuer_name: str = "") -> Optional[str]:
        """
        获取 Ticker（四层降级）

        Returns: ticker str 或 None
        """
        # L1. 静态 CUSIP 精确匹配
        if cusip and cusip in self.mapping:
            return self.mapping[cusip]

        # L2. 公司名匹配
        if issuer_name:
            self._ensure_name_index()
            upper_name = issuer_name.upper().strip()
            if upper_name in self.name_map:
                return self.name_map[upper_name]
            norm = _normalize_name(issuer_name)
            if norm in self._name_index:
                return self._name_index[norm]

        # L3. OpenFIGI（先查缓存，再 API）
        if cusip:
            try:
                cached = self._cache.get(cusip)
                # cached 为 None 表示已确认无法映射（债券等）
                return cached  # 可能是 ticker 或 None
            except KeyError:
                pass  # 未查询过，继续走 API

            # 单个查询走 API
            api_result = _query_openfigi_batch([cusip], self._api_key)
            ticker = api_result.get(cusip)
            self._cache.set(cusip, ticker)
            self._cache.flush()

            if ticker:
                logger.debug(f"[OpenFIGI] {cusip} -> {ticker}")
            else:
                logger.debug(f"[OpenFIGI] {cusip} -> 无匹配（可能是债券/期权）")
            return ticker

        return None

    def enrich_holdings(self, holdings: List[Dict]) -> List[Dict]:
        """
        为持仓列表批量添加 ticker 信息（四层降级）

        优化：对 L1/L2 未命中的 CUSIP 批量调用 OpenFIGI，减少 API 次数
        """
        # ── Phase 1: L1/L2 快速处理 ──
        pending_cusips: List[str] = []  # 需要 OpenFIGI 查的 CUSIP

        for h in holdings:
            cusip = h.get("cusip", "")
            name = h.get("stock_name", "")

            ticker = None
            # L1 静态 CUSIP
            if cusip and cusip in self.mapping:
                ticker = self.mapping[cusip]
            # L2 公司名
            elif name:
                self._ensure_name_index()
                upper_name = name.upper().strip()
                if upper_name in self.name_map:
                    ticker = self.name_map[upper_name]
                else:
                    norm = _normalize_name(name)
                    ticker = self._name_index.get(norm)

            if ticker:
                h["stock_symbol"] = ticker
                h["_cusip_source"] = "static"
            elif cusip:
                # 检查缓存
                try:
                    cached = self._cache.get(cusip)
                    if cached:
                        h["stock_symbol"] = cached
                        h["_cusip_source"] = "openfigi_cached"
                    else:
                        # cached is None → 已知无法映射（债券）
                        h["stock_symbol"] = cusip
                        h["_cusip_source"] = "bond_or_unknown"
                except KeyError:
                    # 未查询过 → 放入待查列表
                    h["_pending_cusip"] = True
                    pending_cusips.append(cusip)
                    h["stock_symbol"] = cusip  # 暂时用 CUSIP
                    h["_cusip_source"] = "unmapped"
            else:
                h["stock_symbol"] = name[:20] if name else "UNKNOWN"
                h["_cusip_source"] = "name_fallback"

        # ── Phase 2: 批量 OpenFIGI 查询 ──
        if pending_cusips:
            unique_pending = list(dict.fromkeys(pending_cusips))  # 去重保序
            logger.info(f"[OpenFIGI] 批量查询 {len(unique_pending)} 个未命中 CUSIP")

            api_results = _query_openfigi_batch(unique_pending, self._api_key)

            # 写入缓存
            for cusip, ticker in api_results.items():
                self._cache.set(cusip, ticker)
            self._cache.flush()

            # 回写持仓
            figi_mapped = 0
            figi_bond = 0
            for h in holdings:
                if not h.pop("_pending_cusip", False):
                    continue
                cusip = h.get("cusip", "")
                ticker = api_results.get(cusip)
                if ticker:
                    h["stock_symbol"] = ticker
                    h["_cusip_source"] = "openfigi"
                    figi_mapped += 1
                else:
                    # 债券/期权/未知，保留 CUSIP 并标记
                    h["_cusip_source"] = "bond_or_unknown"
                    figi_bond += 1

            logger.info(f"[OpenFIGI] 新增映射 {figi_mapped} 个, 非权益证券 {figi_bond} 个")

        # ── 统计日志 ──
        stats = {}
        for h in holdings:
            src = h.get("_cusip_source", "unknown")
            stats[src] = stats.get(src, 0) + 1

        if stats:
            logger.info(
                f"CUSIP映射统计: "
                + ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
            )

        return holdings
