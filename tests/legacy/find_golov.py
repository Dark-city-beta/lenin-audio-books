from src.parser_txt import parse_txt
from src.role_assigner import extract_speaker_smart

blocks = parse_txt("input/Сталь.txt")
for idx, b in enumerate(blocks):
    txt = b.get("text", "")
    hint = b.get("attribution_hint", "")
    for t in (txt, hint):
        if t:
            spk, gen, _ = extract_speaker_smart(t, is_leading=False)
            if spk and "голов" in spk.lower():
                print(f"Block {idx} [{b.get('type')}]: spk={spk} in text: {t[:80]}")
