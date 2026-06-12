#!/usr/bin/env python3
"""测试 SEC 配置是否正确加载"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import sec_cfg
import os

print("=" * 60)
print("SEC 配置检查")
print("=" * 60)

# 检查环境变量
sec_user_agent = os.getenv("SEC_USER_AGENT")
print(f"\n环境变量 SEC_USER_AGENT: {sec_user_agent}")

# 检查配置
print(f"\nsec_cfg.user_agent: {sec_cfg.user_agent}")
print(f"sec_cfg.base_url: {sec_cfg.base_url}")
print(f"sec_cfg.rate_limit: {sec_cfg.rate_limit}")

# 测试请求
print(f"\n测试 SEC API 请求...")
import requests

session = requests.Session()
session.headers.update({
    "User-Agent": sec_cfg.user_agent,
    "Accept": "application/xml, text/xml, */*",
})

url = f"{sec_cfg.base_url}/submissions/CIK0001067983.json"
print(f"URL: {url}")
print(f"User-Agent: {session.headers['User-Agent']}")

try:
    resp = session.get(url, timeout=30)
    print(f"\nStatus: {resp.status_code}")
    if resp.status_code == 200:
        print("✅ SEC API 请求成功!")
        data = resp.json()
        forms = data['filings']['recent']['form']
        accs = data['filings']['recent']['accessionNumber']
        docs = data['filings']['recent']['primaryDocument']

        print(f"\n最近 13F-HR 提交:")
        for f, a, d in zip(forms, accs, docs):
            if f == '13F-HR':
                print(f"  Accession: {a}")
                print(f"  Primary Doc: {d}")
                break
    else:
        print(f"❌ 请求失败: {resp.status_code}")
        print(f"Response: {resp.text[:500]}")
except Exception as e:
    print(f"❌ 请求异常: {e}")
