import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from src.role_assigner import extract_speaker_smart, ALIASES

paras = parse_txt("input/Сталь.txt")
para = paras[6]
print("P6:", para)
hint = para.get("attribution_hint", "")
spk, gen, addr = extract_speaker_smart(hint, is_leading=False) if hint else (None, None, None)
print(f"hint: {hint!r} -> spk={spk}, gen={gen}, addr={addr}")