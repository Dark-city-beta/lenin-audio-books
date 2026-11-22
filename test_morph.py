import pymorphy3
morph = pymorphy3.MorphAnalyzer()

test_words = ["урок", "глаз", "поп", "отец", "Василий", "Павка", "мать", "хозяин", "девочек", "ребятам", "швам", "первая", "громкий"]
for w in test_words:
    parses = morph.parse(w)
    nomn_anim = [p for p in parses if "nomn" in p.tag and ("anim" in p.tag or "Name" in p.tag)]
    print(f"{w:12s}: nomn+anim parses = {len(nomn_anim)} -> {[p.normal_form for p in nomn_anim]}")