import json
from src.parser_txt import parse_txt
from src.role_assigner import assign_roles

blocks = parse_txt("input/Волк и кот.txt")
script = assign_roles(blocks)

print(f"\nTotal script items: {len(script)}")
for i, x in enumerate(script):
    t = x.get("type", "")
    spk = x.get("speaker", "")
    v = x.get("voice", "")
    g = x.get("gender", "")
    txt = x.get("text", "").replace("\n", " ")
    if len(txt) > 75:
        txt = txt[:75] + "..."
    print(f"{i:2d}: [{t:8s}] {spk:15s} ({g:6s}, {v:12s}) : {txt}")
