#!/usr/bin/env python3
"""测试 13F XML 解析修复"""
import logging
import sys
from pathlib import Path

# 添加项目根目录到路径
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

from data_sources.us_13f_fetcher import US13FFetcher

def test_buffett():
    """测试 Warren Buffett 的 13F 解析"""
    print("=" * 60)
    print("测试 Warren Buffett (CIK=0001067983) 13F 解析")
    print("=" * 60)

    fetcher = US13FFetcher()

    # 获取最新 13F 提交
    filings = fetcher.get_latest_13f_filings("0001067983", count=1)

    if not filings:
        print("❌ 未找到 13F 提交记录")
        return

    print(f"✅ 找到 {len(filings)} 个 13F 提交")
    for f in filings:
        print(f"  - Accession: {f['accession']}")
        print(f"    Filing Date: {f['filing_date']}")
        print(f"    Primary Doc: {f['primary_doc']}")

    # 测试解析
    latest = filings[0]
    print(f"\n尝试解析 XML...")
    holdings = fetcher.parse_13f_xml(
        "0001067983",
        latest["accession"],
        latest["primary_doc"]
    )

    if holdings:
        print(f"✅ 成功解析 {len(holdings)} 条持仓")
        print("\n前 5 条持仓:")
        for i, h in enumerate(holdings[:5]):
            print(f"  {i+1}. {h['stock_symbol']} ({h['stock_name']}) - "
                  f"Shares: {h['shares']:,}, Value: ${h['value_usd']:,}")
    else:
        print("❌ 解析失败，未获取到持仓数据")

if __name__ == "__main__":
    test_buffett()
