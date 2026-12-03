import re, os
os.chdir("/home/dark/lenin_audio_books")
import pymorphy3

morph = pymorphy3.MorphAnalyzer()

# ═══════════════════════════════════════════════════════════════
# СЛОВАРИ И КОНСТАНТЫ
# ═══════════════════════════════════════════════════════════════
SPEECH_VERBS = {
    "сказал", "сказала", "ответил", "ответила", "спросил", "спросила",
    "крикнул", "крикнула", "проговорил", "проговорила", "шепнул", "шепнула",
    "воскликнул", "воскликнула", "закричал", "закричала", "попросил", "попросила",
    "приказал", "приказала", "распорядился", "распорядилась", "вставил", "вставила",
    "перебил", "перебила", "подтвердил", "подтвердила", "отозвался", "отозвалась",
    "заметил", "заметила", "пояснил", "пояснила", "удивился", "удивилась",
    "буркнул", "буркнула", "проворчал", "проворчала", "произнес", "произнесла",
    "начал", "начала", "продолжал", "продолжала", "добавил", "добавила",
    "возразил", "возразила", "объявил", "объявила", "покрыл", "покрыла",
    "запел", "запела", "завыл", "завыла", "взмолился", "взмолилась", "вскричал",
    "встал", "встала", "поднялся", "поднялась", "подошел", "подошла"
}

DIR_PREPS = {"к", "ко", "на", "в сторону", "по направлению к", "у", "от", "для", "возле", "около"}

SOUND_NOUNS = {
    "голос", "голоса", "голосом", "крик", "крика", "крику", "криком", "хохот", "хохота", "хохотом",
    "смех", "смеха", "смехом", "бас", "баса", "басом", "шепот", "шёпот", "шепота", "шёпота",
    "вопрос", "вопроса", "ответ", "ответа", "возглас", "возгласа", "визг", "визга"
}

NOISE_WORDS = {
    "вот", "тут", "там", "это", "так", "все", "всё", "кто", "что",
    "мой", "мне", "моя", "моё", "мои", "нет", "да", "ну", "уж",
    "один", "другой", "первый", "второй", "третий", "весь", "всех",
    "никто", "ничего", "однажды", "потом", "после", "перед", "через",
    "лишь", "горе", "ведь", "либо", "только", "глава", "часть", "книга",
    "дело", "время", "рука", "руки", "глаз", "глаза", "слово", "слова",
    "лицо", "сторона", "сторону", "стул", "стол", "дверь", "окно", "швам", "штанах",
    "куб", "кипяток", "дрова", "ножики", "вилочки", "помои", "работа", "урок", "школе", "первая",
    "громкий", "визгливый", "тяжелый", "сухонький", "бледный", "обрюзглый"
}

TITLES = {
    "отец", "отца", "отцу", "отцом", "отце",
    "дед", "деда", "деду", "дедом", "деде",
    "дядя", "дяди", "дяде", "дядю", "дядей",
    "тетя", "тётя", "тети", "тёти", "тете", "тёте", "тетю", "тётю",
    "бабка", "бабки", "брат", "сестра", "доктор", "пан", "господин",
    "заведующий", "заведующего", "заведующему", "заведующим"
}

TITLE_CANONICAL = {
    "отец": "Отец", "отца": "Отец", "отцу": "Отец", "отцом": "Отец",
    "дед": "Дед", "деда": "Дед", "дядя": "Дядя", "дяди": "Дядя",
    "тетя": "Тётя", "тётя": "Тётя", "тети": "Тётя", "тёти": "Тётя",
    "заведующий": "Заведующий", "заведующего": "Заведующий"
}

MALE_DIMINUTIVES = {"павка", "сашка", "мишка", "ванька", "петька", "серёжка", "сережка", "гришка", "павлушка"}

ALIASES = {
    "Поп": "Отец Василий",
    "Василий": "Отец Василий",
    "Отец": "Отец Василий",
    "Продавщица": "Зина",
    "Павлушка": "Павка",
    "Павлушко": "Павка",
    "Корчагин": "Павка",
    "Женщина": "Женщины"
}

def normalize_name(word: str) -> tuple:
    parses = morph.parse(word)
    best = parses[0]
    for p in parses:
        if "Name" in p.tag or "anim" in p.tag:
            best = p
            break
            
    norm = best.normal_form.capitalize()
    w_lower = word.lower()
    if w_lower in MALE_DIMINUTIVES:
        return norm, "male"
    if w_lower in {"павлушка", "павлушко"}:
        return "Павка", "male"
    if norm.lower() in MALE_DIMINUTIVES:
        return norm, "male"
        
    gender = "male"
    if best.tag.gender == "femn":
        gender = "female"
    elif best.tag.gender == "masc":
        gender = "male"
    elif norm.endswith(("а", "я")) and norm.lower() not in MALE_DIMINUTIVES:
        gender = "female"
    return norm, gender

def extract_sound_agent(text: str):
    tokens = re.findall(r"[А-ЯЁа-яё-]+", text)
    for i, w in enumerate(tokens):
        if w.lower() in SOUND_NOUNS:
            for j in range(i + 1, min(i + 8, len(tokens))):
                cand = tokens[j]
                if cand.lower() in {"в", "во", "на", "из", "изо", "к", "ко", "от", "с", "со", "по", "у"}:
                    continue
                parses = morph.parse(cand)
                if parses[0].tag.POS in ("PREP", "CONJ", "PRCL"):
                    continue
                gent_parses = [p for p in parses if ("anim" in p.tag or "Name" in p.tag) and "gent" in p.tag]
                if gent_parses:
                    best = gent_parses[0]
                    norm = best.normal_form.capitalize()
                    gen = "female" if best.tag.gender == "femn" else "male"
                    if cand.lower() in TITLES and j + 1 < len(tokens):
                        next_cand = tokens[j+1]
                        next_parses = morph.parse(next_cand)
                        next_gent = [p for p in next_parses if (next_cand[0].isupper() or "Name" in p.tag) and "gent" in p.tag]
                        if next_gent:
                            t_title = TITLE_CANONICAL.get(cand.lower(), cand.capitalize())
                            norm = f"{t_title} {next_gent[0].normal_form.capitalize()}"
                    elif j > 0 and tokens[j-1].lower() in TITLES:
                        t_title = TITLE_CANONICAL.get(tokens[j-1].lower(), tokens[j-1].capitalize())
                        norm = f"{t_title} {norm}"
                    return norm, gen
    return None, None

def extract_subject(clause: str):
    if not clause:
        return None, None, None
        
    snd_spk, snd_gen = extract_sound_agent(clause)
    if snd_spk:
        return snd_spk, snd_gen, None
        
    clean = re.sub(r'"[^"]*"', '', clause)
    clean = re.sub(r'«[^»]*»', '', clean)
    words = re.findall(r"[А-ЯЁа-яё-]+", clean)
    if not words:
        return None, None, None
        
    # Предложные группы направления
    addressee_indices = set()
    for i, w in enumerate(words):
        if w.lower() in DIR_PREPS:
            for j in range(i + 1, min(i + 5, len(words))):
                addressee_indices.add(j)
                p = morph.parse(words[j])[0]
                if p.tag.POS in ("NOUN", "NPRO"):
                    break
                    
    addressee = None
    for idx in sorted(addressee_indices):
        w = words[idx]
        if len(w) < 3:
            continue
        p = morph.parse(w)[0]
        if "anim" in p.tag or "Name" in p.tag or w[0].isupper():
            norm, _ = normalize_name(w)
            if norm.lower() not in NOISE_WORDS:
                addressee = norm
                break
                
    candidates = []
    verb_gender = None
    
    for i, w in enumerate(words):
        if i in addressee_indices:
            continue
        if len(w) < 3 and w.lower() not in ("он", "та", "тот", "те"):
            continue
            
        parses = morph.parse(w)
        best = parses[0]
        
        if w.lower() in SPEECH_VERBS or best.tag.POS == "VERB":
            if "past" in best.tag:
                if "femn" in best.tag:
                    verb_gender = "female"
                elif "masc" in best.tag:
                    verb_gender = "male"
                    
        # Местоимения
        if best.tag.POS == "NPRO" or w.lower() in ("он", "она", "та", "тот"):
            w_l = w.lower()
            if w_l in ("он", "тот") or best.normal_form == "он":
                candidates.append((15, "он", "male", i))
            elif w_l in ("она", "та") or best.normal_form == "она":
                candidates.append((15, "она", "female", i))
            continue
            
        # Числительные
        if best.tag.POS == "NUMR" and "Coll" in best.tag:
            candidates.append((15, "Все четверо", "male", i))
            continue
            
        # Прилагательные (субстантивированные)
        if best.tag.POS == "ADJF":
            # Проверяем, не модифицирует ли следующее слово
            if i + 1 < len(words):
                next_p = morph.parse(words[i+1])[0]
                if next_p.tag.POS == "NOUN":
                    # Обычное определение к существительному
                    continue
            if w[0].isupper() and any("nomn" in p.tag for p in parses):
                g = "female" if best.tag.gender == "femn" else "male"
                if w.lower() not in NOISE_WORDS:
                    candidates.append((18, w.capitalize(), g, i))
            continue
            
        # СТРОГО: единый парс должен иметь nomn и (anim или Name)
        nomn_anim = [p for p in parses if "nomn" in p.tag and ("anim" in p.tag or "Name" in p.tag or "Surn" in p.tag)]
        is_diminutive = (w[0].isupper() and w.lower().endswith(("ка", "ке", "ку", "кой", "ки")) and any("nomn" in p.tag for p in parses))
        
        if not nomn_anim and not is_diminutive:
            continue
            
        norm, g = normalize_name(w)
        if norm.lower() in NOISE_WORDS:
            continue
            
        score = 0
        if any("Name" in p.tag for p in parses) or is_diminutive:
            score += 25
        if any("anim" in p.tag for p in parses) or is_diminutive:
            score += 15
        if w[0].isupper():
            score += 5
            
        full_name = norm
        if i > 0 and words[i-1].lower() in TITLES:
            t_title = TITLE_CANONICAL.get(words[i-1].lower(), words[i-1].capitalize())
            full_name = f"{t_title} {norm}"
            score += 15
        elif norm.lower() in TITLES and i + 1 < len(words) and words[i+1][0].isupper():
            full_name = f"{norm} {words[i+1].capitalize()}"
            score += 20
            
        candidates.append((score, full_name, g, i))
        
    candidates.sort(key=lambda x: -x[0])
    if candidates:
        top = candidates[0]
        spk = top[1]
        gen = top[2] or verb_gender
        return spk, gen, addressee
    return None, verb_gender, addressee

def extract_smart(text: str, is_leading: bool = False):
    if not text:
        return None, None, None
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    target = sentences[-1] if is_leading else sentences[0]
    return extract_subject(target)

print("Test modules defined successfully")