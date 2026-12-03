import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from test_framework import extract_smart, ALIASES

paras = parse_txt("input/Сталь.txt")

# Pass 1: Characters
char_genders = {}
for p in paras:
    # ONLY check narrator or hints! NEVER dialogue or chapter_title!
    if p.get("type") in ("dialogue", "chapter_title"):
        hint = p.get("attribution_hint", "")
        if hint:
            spk, gen, _ = extract_smart(hint, is_leading=False)
            if spk and spk not in ("он", "она"):
                canon = ALIASES.get(spk, spk)
                if canon not in char_genders:
                    char_genders[canon] = gen or "male"
    elif p.get("type") in ("narrator", "paragraph"):
        txt = p.get("text", "")
        spk, gen, _ = extract_smart(txt, is_leading=txt.rstrip().endswith(":"))
        if spk and spk not in ("он", "она"):
            canon = ALIASES.get(spk, spk)
            if canon not in char_genders:
                char_genders[canon] = gen or "male"

print(f"Discovered characters ({len(char_genders)}):")
for k, v in char_genders.items():
    print(f"  {k} -> {v}")