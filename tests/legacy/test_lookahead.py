import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from src.role_assigner import extract_speaker_smart, ALIASES

paras = parse_txt("input/Сталь.txt")
i = 2
for fwd in range(i + 1, min(i + 6, len(paras))):
    f_txt = paras[fwd].get("text", "")
    f_hint = paras[fwd].get("attribution_hint", "")
    print(f"fwd {fwd}: type={paras[fwd]['type']}, txt={f_txt[:40]}, hint={f_hint}")
    for ft in (f_hint, f_txt):
        if ft:
            f_spk, f_g, _ = extract_speaker_smart(ft, is_leading=False)
            print(f"   ft={ft[:30]}... -> f_spk={f_spk}")