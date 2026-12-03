import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from src.role_assigner import extract_speaker_smart

paras = parse_txt("input/Сталь.txt")
for idx in range(4, 12):
    p = paras[idx]
    txt = p.get("text", "").replace("\n", " ")
    hint = p.get("attribution_hint", "")
    spk, gen, addr = extract_speaker_smart(txt, is_leading=txt.rstrip().endswith(":"))
    h_spk, h_gen, h_addr = extract_speaker_smart(hint, is_leading=False) if hint else (None, None, None)
    print(f"P{idx:02d} [{p['type']}]: {txt[:65]}")
    print(f"     text_spk={spk}, hint_spk={h_spk}, addr={addr}, h_addr={h_addr}")