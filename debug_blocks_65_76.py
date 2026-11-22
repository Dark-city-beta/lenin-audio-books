from src.parser_txt import parse_txt

blocks = parse_txt("input/Сталь.txt")
for idx in range(65, 76):
    if idx < len(blocks):
        b = blocks[idx]
        txt = b.get("text", "").replace("\n", " ")
        hint = b.get("attribution_hint")
        print(f"Block {idx:02d} [{b.get('type'):8s}] hint={str(hint)[:35]:35s} : {txt[:65]}")
