import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from src.role_assigner import assign_roles

paras = parse_txt("input/Сталь.txt")
script = assign_roles(paras)
for i in [19, 20, 21, 22, 23, 24, 25]:
    s = script[i]
    print(f"{i:02d} [{s['type']:10s}] [{s.get('speaker', '')}]: {s['text'][:60]}")