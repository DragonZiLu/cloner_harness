"""
us_13f_fetcher.py — 美股 13F 数据获取器
======================================
数据源降级链：
  Primary   → SEC EDGAR (13F-HR XML 解析)
  Secondary → dataroma.com (共识视图)
  Tertiary  → whalewisdom.com (变动标注)
  LastResort → fallback_data.py
"""

import time
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, date
from typing import Dict, List, Optional

import requests

from config.settings import sec_cfg, whalewisdom_cfg, dataroma_cfg, openfigi_cfg
from investor_evaluator import INVESTORS
from data_sources.cusip_to_ticker import CusipTickerMapper

logger = logging.getLogger(__name__)

# 最小持仓占比阈值（过滤过小的仓位，避免异常数据污染）
MIN_PORTFOLIO_PCT = 0.5

# 全局 mapper 实例
_cusip_mapper = None

def get_cusip_mapper() -> CusipTickerMapper:
    """获取全局 CUSIP mapper 实例（注入 OpenFIGI API key）"""
    global _cusip_mapper
    if _cusip_mapper is None:
        _cusip_mapper = CusipTickerMapper(openfigi_api_key=openfigi_cfg.api_key)
    return _cusip_mapper


class US13FFetcher:
    """美股 13F 持仓数据获取器"""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": sec_cfg.user_agent,
            "Accept": "application/xml, text/xml, */*",
            "Accept-Encoding": "gzip, deflate",
        })

    # ── SEC EDGAR 接口 ───────────────────────────
    def get_submissions(self, cik: str) -> Optional[Dict]:
        """
        获取机构提交记录
        https://data.sec.gov/submissions/CIK{cik}.json
        """
        url = f"{sec_cfg.base_url}/submissions/CIK{cik}.json"
        try:
            time.sleep(sec_cfg.rate_limit)
            resp = self.session.get(url, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.warning(f"SEC EDGAR submissions 获取失败 CIK={cik}: {e}")
            return None

    def get_latest_13f_filings(self, cik: str, count: int = 2) -> List[Dict]:
        """
        获取最近 N 次 13F-HR 提交记录

        Returns: [{"accession": ..., "filing_date": ..., "report_file": ...}, ...]
        """
        submissions = self.get_submissions(cik)
        if not submissions:
            return []

        recent = submissions.get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        filing_dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])
        primary_docs = recent.get("primaryDocument", [])

        result = []
        for i, form in enumerate(forms):
            if form == "13F-HR" and len(result) < count:
                acc = accessions[i].replace("-", "")
                accession_display = accessions[i]
                result.append({
                    "accession": acc,
                    "accession_display": accession_display,
                    "filing_date": filing_dates[i],
                    "primary_doc": primary_docs[i],
                })

        return result

    def _deduplicate_holdings(self, holdings: List[Dict]) -> List[Dict]:
        """
        去重持仓：合并同一 CUSIP 的多个持仓条目

        同一投资者可能在同一 13F 文件中多次出现同一 CUSIP
        （例如不同账户、不同份额类别等）
        合并时累加 shares 和 value_usd
        """
        deduplicated = {}

        for h in holdings:
            cusip = h.get("cusip", "")
            if not cusip:
                # 无 CUSIP，保留原样
                deduplicated[h.get("stock_name", "")] = h
                continue

            if cusip not in deduplicated:
                deduplicated[cusip] = dict(h)  # 复制一份
            else:
                # 累加 shares 和 value_usd
                deduplicated[cusip]["shares"] += h.get("shares", 0)
                deduplicated[cusip]["value_usd"] += h.get("value_usd", 0)

        result = list(deduplicated.values())
        if len(result) < len(holdings):
            logger.info(f"去重: {len(holdings)} -> {len(result)} 条持仓")
        return result

    def _find_xml_file(self, cik: str, accession: str) -> Optional[str]:
        """
        查找 13F  filing 目录中的实际 XML 数据文件

        Returns: XML 文件名，如果找不到返回 None
        """
        import json

        # 获取文件列表
        index_url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/index.json"
        try:
            time.sleep(sec_cfg.rate_limit)
            resp = self.session.get(index_url, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                items = data.get("directory", {}).get("item", [])

                # 查找 XML 文件（排除 primary_doc.xml，因为它通常是带 XSL 的渲染版本）
                for item in items:
                    name = item.get("name", "")
                    # 查找 .xml 文件，但不是 primary_doc.xml
                    if name.endswith(".xml") and name != "primary_doc.xml":
                        logger.info(f"找到 XML 数据文件: {name}")
                        return name

                # 如果没找到其他 XML，尝试 primary_doc.xml
                for item in items:
                    if item.get("name") == "primary_doc.xml":
                        return "primary_doc.xml"
        except Exception as e:
            logger.debug(f"获取文件列表失败: {e}")

        return None

    def parse_13f_xml(self, cik: str, accession: str, primary_doc: str) -> List[Dict]:
        """
        解析 13F-HR XML 文件，提取持仓数据

        Returns: [Holding, ...] 格式的持仓列表
        """
        # 先尝试找到正确的 XML 数据文件
        xml_file = self._find_xml_file(cik, accession)

        urls_to_try = []
        if xml_file:
            urls_to_try.append(f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{xml_file}")

        # 也尝试常见的文件名
        urls_to_try.extend([
            f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/form13fInfoTable.xml",
            f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{primary_doc}",
        ])

        for url in urls_to_try:
            try:
                time.sleep(sec_cfg.rate_limit)
                resp = self.session.get(url, timeout=60)
                resp.raise_for_status()

                # 检测是否是 HTML（不是 XML）
                content_type = resp.headers.get("Content-Type", "")
                if "html" in content_type.lower():
                    logger.debug(f"跳过 HTML 响应: {url}")
                    continue

                # 检测响应内容是否是 HTML
                if resp.content.strip().startswith(b"<!DOCTYPE") or resp.content.strip().startswith(b"<html"):
                    logger.debug(f"跳过 HTML 内容: {url}")
                    continue

                # 解析 XML
                root = ET.fromstring(resp.content)

                # 尝试多种命名空间（SEC 13F 有多种可能的命名空间）
                namespaces = [
                    {"ns": "http://www.sec.gov/edgar/document/thirteenf/informationtable"},
                    {"ns": "http://www.sec.gov/edgar/document/13f/informationtable"},
                    {},  # 无命名空间
                ]

                holdings = []
                for ns in namespaces:
                    try:
                        # 尝试带命名空间的查询
                        if ns:
                            info_tables = root.findall(".//ns:infoTable", ns)
                        else:
                            # 无命名空间，直接查询
                            info_tables = root.findall(".//infoTable")

                        if info_tables:
                            for info in info_tables:
                                # 根据是否有命名空间选择查询方式
                                if ns:
                                    stock_name = self._get_text(info, "ns:nameOfIssuer", ns) or ""
                                    shares_str = self._get_text(info, "ns:shrsOrPrnAmt/ns:sshPrnamt", ns) or "0"
                                    value_str = self._get_text(info, "ns:value", ns) or "0"
                                    cusip = self._get_text(info, "ns:cusip", ns) or ""
                                else:
                                    stock_name = self._get_text_no_ns(info, "nameOfIssuer") or ""
                                    shares_str = self._get_text_no_ns(info, "shrsOrPrnAmt/sshPrnamt") or "0"
                                    value_str = self._get_text_no_ns(info, "value") or "0"
                                    cusip = self._get_text_no_ns(info, "cusip") or ""

                                # 尝试从 cusip 获取 ticker（需要额外查询，这里先留空）
                                stock_symbol = cusip  # 暂时用 cusip 代替

                                holding = {
                                    "stock_symbol": stock_symbol,
                                    "stock_name": stock_name,
                                    "shares": int(shares_str) if shares_str.isdigit() else 0,
                                    "value_usd": int(value_str) * 1000 if value_str.isdigit() else 0,
                                    "change_type": "hold",
                                    "change_pct": 0.0,
                                    "source": "sec_edgar",
                                    "cusip": cusip,
                                }

                                if holding["stock_name"]:
                                    holdings.append(holding)

                            if holdings:
                                logger.info(f"成功解析 13F XML: {url} (找到 {len(holdings)} 条持仓)")
                                # 去重：合并同一 CUSIP 的持仓
                                holdings = self._deduplicate_holdings(holdings)

                                # ── 早期按 value_usd 过滤（减少后续 OpenFIGI 查询量）──
                                # 先计算总市值，再过滤掉占比 < MIN_PORTFOLIO_PCT 的仓位
                                total_value = sum(h.get("value_usd", 0) for h in holdings)
                                if total_value > 0:
                                    holdings_before = len(holdings)
                                    holdings = [
                                        h for h in holdings
                                        if h.get("value_usd", 0) / total_value * 100 >= MIN_PORTFOLIO_PCT
                                    ]
                                    if len(holdings) < holdings_before:
                                        logger.info(f"提前过滤小仓位: {holdings_before} -> {len(holdings)}")

                                # 使用 CUSIP mapper 丰富 ticker 信息
                                mapper = get_cusip_mapper()
                                holdings = mapper.enrich_holdings(holdings)
                                return holdings
                    except Exception as e:
                        logger.debug(f"命名空间 {ns} 解析失败: {e}")
                        continue

            except Exception as e:
                logger.debug(f"URL {url} 获取失败: {e}")
                continue

        logger.warning(f"13F XML 解析失败 CIK={cik} accession={accession}: 所有 URL 均失败")
        return []

    def _get_text_no_ns(self, element, tag: str) -> Optional[str]:
        """无命名空间时获取 XML 元素文本"""
        try:
            # 直接查找标签（忽略命名空间）
            found = element.find(tag)
            if found is not None and found.text:
                return found.text.strip()
            # 如果直接查找失败，尝试查找所有子元素
            for child in element.iter():
                if child.tag.endswith(tag) and child.text:
                    return child.text.strip()
        except Exception:
            pass
        return None

    def _get_text(self, element, path: str, ns: dict) -> Optional[str]:
        """安全获取 XML 元素文本"""
        try:
            found = element.find(path, ns)
            if found is not None and found.text:
                return found.text.strip()
        except Exception:
            pass
        return None

    def detect_changes(self, current_holdings: List[Dict],
                       previous_holdings: List[Dict]) -> List[Dict]:
        """
        对比两个季度的持仓，检测变动类型

        Returns: 更新了 change_type 和 change_pct 的 current_holdings
        """
        # 按 symbol 构建索引
        prev_map = {}
        for h in previous_holdings:
            sym = h.get("stock_symbol", h.get("stock_name", ""))
            if sym:
                prev_map[sym] = h

        curr_symbols = set()

        for h in current_holdings:
            sym = h.get("stock_symbol", h.get("stock_name", ""))
            if not sym:
                continue
            curr_symbols.add(sym)

            if sym not in prev_map:
                # 新买入
                h["change_type"] = "new_buy"
                h["change_pct"] = 100.0
            else:
                # 对比持仓数量
                prev_shares = prev_map[sym].get("shares", 0)
                curr_shares = h.get("shares", 0)

                if prev_shares > 0:
                    pct_change = (curr_shares - prev_shares) / prev_shares * 100
                    if pct_change > 10:
                        h["change_type"] = "increase"
                        h["change_pct"] = pct_change
                    elif pct_change < -10:
                        h["change_type"] = "decrease"
                        h["change_pct"] = pct_change
                    else:
                        h["change_type"] = "hold"
                        h["change_pct"] = pct_change
                else:
                    h["change_type"] = "hold"
                    h["change_pct"] = 0.0

        # 检测清仓（上季度有，本季度没有）
        for sym in prev_map:
            if sym not in curr_symbols:
                current_holdings.append({
                    "stock_symbol": sym,
                    "stock_name": prev_map[sym].get("stock_name", ""),
                    "shares": 0,
                    "value_usd": 0,
                    "change_type": "exit",
                    "change_pct": -100.0,
                    "source": "sec_edgar",
                })

        return current_holdings

    def fetch_investor_holdings(self, investor_name: str) -> List[Dict]:
        """
        获取单个 US 投资者的完整持仓数据（含变动检测）

        Returns: [Holding, ...]
        """
        us_investors = INVESTORS.get("US", {})
        if investor_name not in us_investors:
            return []

        investor_info = us_investors[investor_name]
        cik = investor_info.get("cik", "")

        if not cik:
            logger.warning(f"投资者 {investor_name} 无 CIK 编号")
            return []

        # 获取最近 2 次 13F 提交
        filings = self.get_latest_13f_filings(cik, count=2)

        if len(filings) == 0:
            logger.warning(f"投资者 {investor_name} 无 13F 提交记录")
            return []

        # 解析最新季度
        latest = filings[0]
        current_holdings = self.parse_13f_xml(
            cik, latest["accession"], latest["primary_doc"]
        )

        # 如果有上季度数据，检测变动
        if len(filings) >= 2:
            prev = filings[1]
            previous_holdings = self.parse_13f_xml(
                cik, prev["accession"], prev["primary_doc"]
            )
            current_holdings = self.detect_changes(current_holdings, previous_holdings)

        # 填充投资者信息和 filing_date
        for h in current_holdings:
            h["investor"] = investor_name
            h["market"] = "US"
            h["filing_date"] = latest["filing_date"]
            h["quarter_end"] = latest["filing_date"]  # 近似

        # 计算组合占比
        total_value = sum(h.get("value_usd", 0) for h in current_holdings)
        if total_value > 0:
            for h in current_holdings:
                h["portfolio_pct"] = round(h.get("value_usd", 0) / total_value * 100, 1)

        # 过滤过小的持仓（如 Guy Spier 7834 条异常数据中大部分 < 0.1%）
        before_filter = len(current_holdings)
        current_holdings = [
            h for h in current_holdings
            if h.get("portfolio_pct", 0) >= MIN_PORTFOLIO_PCT
        ]
        if before_filter > len(current_holdings):
            logger.info(f"SEC EDGAR: {investor_name} 过滤小仓位 {before_filter} -> {len(current_holdings)} "
                        f"(阈值: {MIN_PORTFOLIO_PCT}%)")

        logger.info(f"SEC EDGAR: {investor_name} 获取到 {len(current_holdings)} 条持仓")
        return current_holdings

    def fetch_all_us_holdings(self) -> Dict[str, List[Dict]]:
        """
        获取所有 US 投资者的持仓

        Returns: {investor_name: [Holding, ...]}
        """
        result = {}
        for investor_name in INVESTORS.get("US", {}):
            holdings = self.fetch_investor_holdings(investor_name)
            if holdings:
                result[investor_name] = holdings
            else:
                logger.warning(f"US 投资者 {investor_name} 数据获取失败，将使用 fallback")
        return result
