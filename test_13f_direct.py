#!/usr/bin/env python3
"""直接测试 13F XML 解析"""
import sys
from pathlib import Path
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

import logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

import requests
import time

# 直接测试 Archives URL
cik = "0001067983"
accession = "000119312526226661"
primary_doc = "xslForm13F_X02/primary_doc.xml"

urls_to_try = [
    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/form13fInfoTable.xml",
    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{primary_doc}",
]

# 使用与 SEC API 相同的 User-Agent
from config.settings import sec_cfg

session = requests.Session()
session.headers.update({
    "User-Agent": sec_cfg.user_agent,
    "Accept": "application/xml, text/xml, */*",
    "Accept-Encoding": "gzip, deflate",
})

print(f"User-Agent: {sec_cfg.user_agent}\n")

for url in urls_to_try:
    print(f"{'='*60}")
    print(f"尝试 URL: {url}")
    print('='*60)

    try:
        time.sleep(0.1)
        resp = session.get(url, timeout=30)
        print(f"Status: {resp.status_code}")
        print(f"Content-Type: {resp.headers.get('Content-Type', 'N/A')}")
        print(f"Content-Length: {len(resp.content)}")

        # 检查是否是 HTML
        if resp.content.strip().startswith(b'<!DOCTYPE') or resp.content.strip().startswith(b'<html'):
            print("❌ 响应是 HTML，不是 XML")
            print(f"前 300 字符: {resp.text[:300]}")
            continue

        # 打印前 1000 字符
        print(f"\n前 1000 字符:")
        print(resp.text[:1000])

    except Exception as e:
        print(f"❌ 请求失败: {e}")

print(f"\n{'='*60}")
print("测试完成")
print('='*60)
