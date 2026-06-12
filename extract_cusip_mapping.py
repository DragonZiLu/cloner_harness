#!/usr/bin/env python3
"""
从实际持仓数据中提取 CUSIP 到 ticker 的映射
使用 yfinance 尝试将 CUSIP 转换为 ticker
"""
import sys
from pathlib import Path
import json
import time

PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

from data_sources.cusip_to_ticker import CusipTickerMapper

def extract_cusips_from_data():
    """从 raw_scores.json 中提取所有 CUSIP"""
    raw_scores_path = PROJECT_ROOT / "data/weekly_reports/2026-W22/artifacts/raw_scores.json"

    if not raw_scores_path.exists():
        print(f"❌ 文件不存在: {raw_scores_path}")
        return []

    with open(raw_scores_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    cusips = set()
    holdings = data.get("holdings_by_investor", {})

    for investor, investor_holdings in holdings.items():
        for h in investor_holdings:
            cusip = h.get("cusip", "")
            if cusip and len(cusip) == 9:  # CUSIP 是 9 位
                cusips.add(cusip)

    print(f"找到 {len(cusips)} 个唯一 CUSIP")
    return list(cusips)

def try_map_with_yfinance(cusips: list):
    """
    尝试使用 yfinance 将 CUSIP 转换为 ticker
    注意：yfinance 不支持直接 CUSIP 查询，这里只是占位
    """
    # yfinance 不支持 CUSIP 查询
    # 需要使用其他服务或手动映射
    print("\nyfinance 不支持 CUSIP 查询")
    print("建议：")
    print("1. 使用 SEC 的 EDGAR  API 获取 ticker")
    print("2. 手动映射常见股票")
    print("3. 使用第三方服务（如 Financial Modeling Prep）")

def generate_mapping_table():
    """生成 CUSIP -> Ticker 映射表代码"""
    cusips = extract_cusips_from_data()

    print(f"\n{'='*60}")
    print("CUSIP 列表（前 50 个）")
    print('='*60)

    for i, cusip in enumerate(sorted(cusips)[:50]):
        print(f"    \"{cusip}\": \"\",  # ")

    print(f"\n共 {len(cusips)} 个 CUSIP")
    print("\n请手动查找这些 CUSIP 对应的 ticker，并更新 cusip_to_ticker.py")

if __name__ == "__main__":
    generate_mapping_table()
