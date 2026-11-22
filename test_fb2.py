import sys
import os
from bs4 import BeautifulSoup

filename = "input/Kaim_Nik_Sepulturum_(LP)_Readli.Net_680851_original_50574.fb2"
with open(filename, 'rb') as f:
    content = f.read()

# try xml
try:
    soup_xml = BeautifulSoup(content, 'xml')
    print("XML PARSER:")
    print(f"  Total p tags: {len(soup_xml.find_all('p'))}")
    print(f"  Bodies: {len(soup_xml.find_all('body'))}")
    # print sample of first few p tags
    print("  First 3 p tags:", [p.text[:30] for p in soup_xml.find_all('p')[:3]])
    print("  Last 3 p tags:", [p.text[:30] for p in soup_xml.find_all('p')[-3:]])
except Exception as e:
    print(f"XML parsing failed: {e}")

print("-" * 40)
# try lxml
try:
    soup_html = BeautifulSoup(content, 'lxml')
    print("LXML PARSER:")
    print(f"  Total p tags: {len(soup_html.find_all('p'))}")
    print(f"  Bodies: {len(soup_html.find_all('body'))}")
    print("  First 3 p tags:", [p.text[:30] for p in soup_html.find_all('p')[:3]])
    print("  Last 3 p tags:", [p.text[:30] for p in soup_html.find_all('p')[-3:]])
except Exception as e:
    print(f"LXML parsing failed: {e}")
