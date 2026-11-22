from src.parser_txt import _split_into_paragraphs, _parse_paragraph

text = open("input/Волк и кот.txt", encoding="utf-8").read()
paras = _split_into_paragraphs(text)
print(f"Total paragraphs: {len(paras)}")
for i, p in enumerate(paras):
    print(f"P{i}: {p['type']} : {repr(p['text'][:70])}")
    segs = _parse_paragraph(p['text'])
    for s in segs:
        print(f"   -> [{s['type']:8s}] {repr(s['text'][:60])}")
