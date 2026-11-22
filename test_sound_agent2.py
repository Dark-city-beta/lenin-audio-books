import re, pymorphy3

morph = pymorphy3.MorphAnalyzer()

SOUND_NOUNS = {
    "голос", "голоса", "голосом", "крик", "крика", "крику", "хохот", "хохота",
    "смех", "смеха", "бас", "баса", "шепот", "шёпот", "шепота", "шёпота",
    "вопрос", "вопроса", "ответ", "ответа", "возглас", "возгласа"
}

PREPS = {"из", "в", "во", "на", "к", "ко", "о", "об", "с", "со", "по", "от", "за", "над", "под", "при", "про", "через"}
TITLES = {"отец", "отца", "отцу", "отцом", "отце", "дед", "деда", "дядя", "дяди", "тетя", "тётя", "тети", "тёти", "заведующий", "заведующего", "пан", "пана", "господин", "господина"}

def extract_sound_agent(text: str):
    clean = re.sub(r'"[^"]*"', '', text)
    clean = re.sub(r'«[^»]*»', '', clean)
    tokens = re.findall(r"[А-ЯЁа-яё-]+", clean)
    for i, w in enumerate(tokens):
        if w.lower() in SOUND_NOUNS:
            for j in range(i + 1, min(i + 8, len(tokens))):
                cand = tokens[j]
                if cand.lower() in PREPS:
                    continue
                parses = morph.parse(cand)
                # Пропускаем, если лучший парс - предлог, союз или частица
                if parses[0].tag.POS in ("PREP", "CONJ", "PRCL"):
                    continue
                
                # Ищем парс с anim/Name и gent
                gent_anim_parses = [p for p in parses if ("anim" in p.tag or "Name" in p.tag) and "gent" in p.tag]
                if gent_anim_parses:
                    best = gent_anim_parses[0]
                    norm = best.normal_form.capitalize()
                    gender = "female" if best.tag.gender == "femn" else "male"
                    
                    # Проверяем, если это титул (отца, заведующего) и дальше идет имя (Василия, Ефрема)
                    if cand.lower() in TITLES and j + 1 < len(tokens):
                        next_cand = tokens[j+1]
                        next_parses = morph.parse(next_cand)
                        next_gent = [p for p in next_parses if ("Name" in p.tag or next_cand[0].isupper()) and "gent" in p.tag]
                        if next_gent:
                            norm = f"{norm} {next_gent[0].normal_form.capitalize()}"
                    
                    # Если перед этим был титул
                    elif j > 0 and tokens[j-1].lower() in TITLES:
                        prev_norm = morph.parse(tokens[j-1])[0].normal_form.capitalize()
                        norm = f"{prev_norm} {norm}"
                        
                    return norm, gender
    return None, None

tests = [
    "и сразу осел от визгливого крика отца Василия:",
    "Громкий хохот работавших в судомойне женщин покрыл его последние слова:",
    "услышал Павка голос одной из работающих, уже немолодой судомойки.",
]

for t in tests:
    agent, gen = extract_sound_agent(t)
    print(f"{t[:55]}... -> {agent} ({gen})")