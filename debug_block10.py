from src.parser_txt import parse_txt

blocks = parse_txt("input/Сталь.txt")
for idx in range(25, 30):
    b = blocks[idx]
    print(f"\n--- Block {idx} [{b.get('type')}] ---")
    print("Hint:", repr(b.get("attribution_hint")))
    print("Text:", repr(b.get("text")))
