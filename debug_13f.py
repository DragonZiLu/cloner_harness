#!/usr/bin/env python3
"""调试 13F XML 结构"""
import requests
import xml.etree.ElementTree as ET
import time

headers = {
    'User-Agent': 'cloner_harness/1.0',
    'Accept': 'application/xml, text/xml, */*',
}

cik = "0001067983"
accession = "000119312526226661"
primary_doc = "xslForm13F_X02/primary_doc.xml"

# 尝试多个 URL
urls = [
    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/form13fInfoTable.xml",
    f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{primary_doc}",
]

session = requests.Session()
session.headers.update(headers)

for url in urls:
    print(f"\n{'='*60}")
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
            print(f"前 500 字符: {resp.text[:500]}")
            continue

        # 打印前 2000 字符查看结构
        print(f"\n前 2000 字符:")
        print(resp.text[:2000])

        # 尝试解析
        try:
            root = ET.fromstring(resp.content)
            print(f"\n✅ XML 解析成功!")
            print(f"Root tag: {root.tag}")

            # 打印所有命名空间
            import re
            ns_pattern = r'xmlns:(\w+)="([^"]+)"'
            namespaces = re.findall(ns_pattern, resp.text)
            if namespaces:
                print(f"\n找到命名空间:")
                for prefix, uri in namespaces:
                    print(f"  {prefix}: {uri}")

            # 尝试查找 infoTable
            for elem in root.iter():
                if 'infoTable' in elem.tag:
                    print(f"\n找到 infoTable: {elem.tag}")
                    break
            else:
                print(f"\n❌ 未找到 infoTable 元素")
                print(f"Root 的子元素: {[child.tag for child in root]}")

        except ET.ParseError as e:
            print(f"\n❌ XML 解析失败: {e}")
            # 打印错误附近的内容
            line_num = int(str(e).split('line ')[1].split(',')[0]) if 'line ' in str(e) else 0
            if line_num > 0:
                lines = resp.text.split('\n')
                start = max(0, line_num - 5)
                end = min(len(lines), line_num + 5)
                print(f"\n错误附近的行:")
                for i in range(start, end):
                    print(f"  {i+1}: {lines[i]}")

    except Exception as e:
        print(f"❌ 请求失败: {e}")

print(f"\n{'='*60}")
print("调试完成")
print('='*60)
