import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt

paras = parse_txt("input/Сталь.txt")
for i in range(18, 26):
    p = paras[i]
    print(f"{i:02d} [{p['type']}]: {p['text']}")
    if p.get("attribution_hint"):
        print(f"     HINT: {p['attribution_hint']}")