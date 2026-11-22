from src.parser_fb2 import parse_fb2

result = parse_fb2("test_samples/test_simple.fb2")
for p in result:
    print(f"[{p['type']:15s}] {p['text'][:80]}")
