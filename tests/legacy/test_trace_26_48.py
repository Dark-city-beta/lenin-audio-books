import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from src.role_assigner import assign_roles

paras = parse_txt("input/Сталь.txt")
script = assign_roles(paras)
for i in range(26, 48):
    s = script[i]
    if s["type"] == "dialogue":
        print(f"Seg {i:02d} [{s['speaker']:12s}] (g={s['gender']}): {s['text']}")