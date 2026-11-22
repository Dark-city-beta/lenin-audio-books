import re
from src.parser_txt import _split_into_paragraphs, _starts_with_dash_dialogue

text = open("input/Сталь.txt", encoding="utf-8").read()
paras = _split_into_paragraphs(text)

def parse_dash(p_text):
    clean_speech = re.sub(r"^[-—–]\s*", "", p_text).strip()
    tokens = re.split(r"(?<=[.!?…,:])\s+[-—–]\s+", clean_speech)
    if len(tokens) == 1:
        return [{"type": "dialogue", "text": "- " + tokens[0].strip(), "attribution_hint": None}]
    segments = []
    for idx, tok in enumerate(tokens):
        tok = tok.strip()
        if not tok:
            continue
        if idx % 2 == 0:
            hint = None
            if idx > 0 and tokens[idx - 1].strip().endswith(":"):
                hint = tokens[idx - 1].strip()
            elif idx + 1 < len(tokens):
                hint = tokens[idx + 1].strip()
            elif idx > 0:
                hint = tokens[idx - 1].strip()
            segments.append({"type": "dialogue", "text": "- " + tok, "attribution_hint": hint})
        else:
            segments.append({"type": "narrator", "text": tok, "attribution_hint": None})
    return segments

total_dlgs = 0
for idx, p in enumerate(paras):
    txt = p["text"]
    if _starts_with_dash_dialogue(txt):
        segs = parse_dash(txt)
        for s in segs:
            if s["type"] == "dialogue":
                total_dlgs += 1
                print(f"Dlg {total_dlgs:02d} [P{idx:02d}]: {s['text'][:60]} | hint: {str(s['attribution_hint'])[:40]}")

print(f"\nTotal dash dialogues: {total_dlgs}")
