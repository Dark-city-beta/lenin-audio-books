import re, pymorphy3

morph = pymorphy3.MorphAnalyzer()

SOUND_NOUNS = {
    "голос", "голоса", "крик", "крика", "крику", "хохот", "хохота",
    "смех", "смеха", "бас", "баса", "шепот", "шёпот", "шепота", "шёпота",
    "вопрос", "вопроса", "ответ", "ответа", "возглас", "возгласа"
}

def extract_sound_agent(text: str):
    # Ищет существительное звука, а затем зависимое одушевленное имя в родительном падеже
    clean = re.sub(r'"[^"]*"', '', text)
    clean = re.sub(r'«[^»]*»', '', clean)
    tokens = re.findall(r"[А-ЯЁа-яё-]+", clean)
    for i, w in enumerate(tokens):
        if w.lower() in SOUND_NOUNS:
            # Ищем после звука одушевленное в gent
            for j in range(i + 1, min(i + 8, len(tokens))):
                cand = tokens[j]
                parses = morph.parse(cand)
                # Ищем парс с anim/Name и gent
                for p in parses:
                    if ("anim" in p.tag or "Name" in p.tag) and "gent" in p.tag:
                        norm = p.normal_form.capitalize()
                        gender = "female" if p.tag.gender == "femn" else "male"
                        # Проверка предшествующего титула (отца Василия)
                        if j > i + 1:
                            prev_w = tokens[j-1].lower()
                            if prev_w in {"отец", "отца", "дед", "деда", "дядя", "дяди"}:
                                norm = f"{prev_w.capitalize()} {norm}"
                        return norm, gender
    return None, None

tests = [
    "и сразу осел от визгливого крика отца Василия:",
    "Громкий хохот работавших в судомойне женщин покрыл его последние слова:",
    "услышал Павка голос одной из работающих, уже немолодой судомойки.",
    "В открытое окно учительской высунулась голова заведующего школой Ефрема Васильевича, и густой бас его заставил Павку вздрогнуть."
]

for t in tests:
    agent, gen = extract_sound_agent(t)
    print(f"{t[:60]}... -> {agent} ({gen})")