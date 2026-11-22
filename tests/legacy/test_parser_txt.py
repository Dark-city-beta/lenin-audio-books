from src.parser_txt import parse_txt

result = parse_txt("test_samples/test_dialogue.txt")
for p in result:
    print(f"[{p['type']:15s}] {p['text'][:80]}")
