#!/usr/bin/env python3
"""查找正确的 13F XML 数据文件"""
import requests
import time

cik = "0001067983"
accession = "000119312526226661"

# 尝试获取文件列表
urls_to_try = [
    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/index.json",
    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/index.html",
]

from config.settings import sec_cfg

session = requests.Session()
session.headers.update({
    "User-Agent": sec_cfg.user_agent,
    "Accept": "application/json, text/html, */*",
})

for url in urls_to_try:
    print(f"\n{'='*60}")
    print(f"尝试: {url}")
    print('='*60)

    try:
        time.sleep(0.1)
        resp = session.get(url, timeout=30)
        print(f"Status: {resp.status_code}")
        print(f"Content-Type: {resp.headers.get('Content-Type', 'N/A')}")

        if resp.status_code == 200:
            print(f"\n前 2000 字符:")
            print(resp.text[:2000])
    except Exception as e:
        print(f"❌ 失败: {e}")

# 也尝试直接获取 primary_doc.xml 并解析为 XML（不是 HTML）
print(f"\n{'='*60}")
print("尝试直接解析 primary_doc.xml 为 XML...")
print('='*60)

url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/xslForm13F_X02/primary_doc.xml"
try:
    time.sleep(0.1)
    resp = session.get(url, timeout=30)
    print(f"Status: {resp.status_code}")
    print(f"Content-Type: {resp.headers.get('Content-Type', 'N/A')}")

    # 检查是否是 XML
    content = resp.content
    if content.strip().startswith(b'<?xml'):
        print("✅ 是 XML 内容")
        print(f"\n前 3000 字符:")
        print(resp.text[:3000])
    else:
        print("❌ 不是 XML")
        print(f"前 500 字符: {resp.text[:500]}")
except Exception as e:
    print(f"❌ 失败: {e}")
