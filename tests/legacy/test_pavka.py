import pymorphy3
morph = pymorphy3.MorphAnalyzer()

parses = morph.parse("Павка")
for p in parses:
    print(p.tag, p.normal_form)