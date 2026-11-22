from src.parser_txt import parse_txt
from src.role_assigner import assign_roles

blocks = parse_txt("input/Сталь.txt")
for idx, b in enumerate(blocks):
    txt = b.get("text", "").replace("\n", " ")
    if "Хорошо" in txt or "Дело твое" in txt:
        print(f"\nBlock {idx}: [{b.get('type')}] hint={repr(b.get('attribution_hint'))}")
        print("  Text:", repr(txt))

script = assign_roles(blocks)
for idx, s in enumerate(script):
    txt = s.get("text", "").replace("\n", " ")
    if "Хорошо" in txt or "Дело твое" in txt or "твой" in txt:
        print(f"\nScript {idx}: [{s.get('type')}] spk={s.get('speaker')} g={s.get('gender')} v={s.get('voice')}")
        print("  Text:", repr(txt))
