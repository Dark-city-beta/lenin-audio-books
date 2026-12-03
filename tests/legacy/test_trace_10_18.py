import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from test_framework import extract_smart, ALIASES

paras = parse_txt("input/Сталь.txt")
for i in [10, 11, 12, 13, 14, 15, 16, 17, 18]:
    p = paras[i]
    print(f"{i:02d} [{p['type']}]: {p['text'][:60]}")
    if p.get("attribution_hint"):
        print(f"     HINT: {p['attribution_hint']}")