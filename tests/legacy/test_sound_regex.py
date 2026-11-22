import re, pymorphy3
morph = pymorphy3.MorphAnalyzer()

clean = "Громкий хохот работавших в судомойне женщин покрыл его последние слова:"
m_sound = re.search(r"\b(?:крика|крик|хохот|смех|голос|голоса)\s+(.+?)(?:покрыл|раздался|зазвучал|зазвенел|загремел|оборвал|заставил|:|$)", clean, re.IGNORECASE)
if m_sound:
    middle = m_sound.group(1)
    print("middle:", middle)
    words = re.findall(r"[А-ЯЁа-яё-]+", middle)
    for w in words:
        p = morph.parse(w)[0]
        print(f"word {w}: pos={p.tag.POS}, anim={'anim' in p.tag}, nomn={'nomn' in p.tag}, gent={'gent' in p.tag}")