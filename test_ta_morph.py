import pymorphy3
morph = pymorphy3.MorphAnalyzer()
for p in morph.parse("Та"):
    print(p.tag, p.normal_form)