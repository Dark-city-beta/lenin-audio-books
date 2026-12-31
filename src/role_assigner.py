"""
Модуль назначения ролей и голосов для Lenin Audio Books (v4 Universal Morphological).
Использует универсальный морфологический словарь OpenCorpora (pymorphy3) для:
1. Строгой валидации именительного падежа (has_nomn) и одушевлённости (anim/Name).
2. Автоматического определения грамматического пола без привязки к конкретной книге.
3. Фильтрации синтаксических групп направления (предлоги к, на, в сторону, у, от).
4. Извлечения агентов звуков и частей тела (хохот женщин -> Женщины, крик/глаза отца Василия -> Отец Василий).
5. Разрешения местоимений (он/она/та/тот) и чередования реплик в диалогах.
"""

import re
import json
import os
from typing import List, Dict, Tuple, Optional
import pymorphy3
import config

morph = pymorphy3.MorphAnalyzer()

# ═══════════════════════════════════════════════════════════════
# СЛОВАРИ И ПРАВИЛА
# ═══════════════════════════════════════════════════════════════

SPEECH_VERBS = {
    "сказал", "сказала", "сказали", "скажет", "скажут",
    "говорит", "говорят", "говорил", "говорила", "говорили",
    "молвит", "молвят", "молвил", "молвила", "молвили",
    "ответил", "ответила", "ответили", "отвечает", "отвечают", "отвечал", "отвечала",
    "спросил", "спросила", "спросили", "спрашивает", "спрашивают", "спрашивал", "спрашивала",
    "крикнул", "крикнула", "крикнули", "кричит", "кричат", "кричал", "кричала",
    "закричал", "закричала", "закричали",
    "проговорил", "проговорила", "проговорили",
    "шепнул", "шепнула", "шепнули", "шепчет", "шепчут", "шептал", "шептала",
    "прошептал", "прошептала",
    "воскликнул", "воскликнула", "воскликнули", "восклицает", "восклицают",
    "попросил", "попросила", "попросили", "просит", "просят",
    "приказал", "приказала", "приказали", "приказывает", "приказывают",
    "распорядился", "распорядилась", "распорядились",
    "вставил", "вставила", "вставили",
    "перебил", "перебила", "перебили", "перебивает", "перебивают",
    "подтвердил", "подтвердила", "подтвердили",
    "отозвался", "отозвалась", "отозвались", "отзывается", "отзываются",
    "заметил", "заметила", "заметили", "замечает", "замечают",
    "пояснил", "пояснила", "пояснили", "поясняет", "поясняют",
    "удивился", "удивилась", "удивились", "удивляется", "удивляются",
    "буркнул", "буркнула", "буркнули", "проворчал", "проворчала", "проворчали",
    "произнес", "произнесла", "произнесли", "произносит", "произносят",
    "начал", "начала", "начали", "начинает", "начинают",
    "продолжал", "продолжала", "продолжали", "продолжает", "продолжают",
    "добавил", "добавила", "добавили", "добавляет", "добавляют",
    "возразил", "возразила", "возразили", "возражает", "возражают",
    "объявил", "объявила", "объявили", "объявляет", "объявляют",
    "покрыл", "покрыла", "покрыли",
    "запел", "запела", "запели", "поет", "поют",
    "завыл", "завыла", "завыли",
    "взмолился", "взмолилась", "взмолились",
    "вскричал", "вскричала", "вскричали",
    "подал", "подала", "подали",
    "встал", "встала", "встали",
    "поднялся", "поднялась", "поднялись",
    "подошел", "подошла", "подошли",
    "обратился", "обратилась", "обратились"
}

DIR_PREPS = {"к", "ко", "на", "в сторону", "по направлению к", "у", "от", "для", "возле", "около"}

SOUND_NOUNS = {
    "голос", "голоса", "голосом", "крик", "крика", "крику", "криком", "хохот", "хохота", "хохотом",
    "смех", "смеха", "смехом", "бас", "баса", "басом", "шепот", "шёпот", "шепота", "шёпота",
    "вопрос", "вопроса", "ответ", "ответа", "возглас", "возгласа", "визг", "визга"
}

BODY_PARTS = {
    "глаз", "глаза", "глазок", "глазки", "рука", "руки", "руками", "нога", "ноги", "ногами",
    "голова", "головы", "головой", "голову", "голове", "голов",
    "ухо", "уши", "ушами", "ушей",
    "лицо", "губы", "рот", "плечо", "плечи", "спина", "взгляд", "вид"
}

NOISE_WORDS = {
    "вот", "тут", "там", "это", "так", "все", "всё", "кто", "что",
    "мой", "мне", "моя", "моё", "мои", "нет", "да", "ну", "уж",
    "один", "другой", "первый", "второй", "третий", "весь", "всех",
    "никто", "ничего", "однажды", "потом", "после", "перед", "через",
    "лишь", "горе", "ведь", "либо", "только", "глава", "часть", "книга",
    "дело", "время", "слово", "слова", "сторона", "сторону", "стул", "стол",
    "дверь", "окно", "швам", "штанах", "куб", "кипяток", "дрова", "ножики",
    "вилочки", "помои", "работа", "урок", "школе", "первая", "вторая", "третья",
    "громкий", "визгливый", "тяжелый", "сухонький", "бледный", "обрюзглый",
    "маленькие", "мелкие", "боков", "боковой", "человек", "люди"
}
NOISE_WORDS.update(BODY_PARTS)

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

# Алиасы персонажей задаются для каждой книги отдельно: файл <книга>.aliases.json рядом с книгой
# (main.load_book_aliases). Здесь только текущие алиасы, их выставляет assign_roles.
ALIASES: Dict[str, str] = {}

# Если говорящего не удалось определить никак: отдельный «персонаж» со своим голосом
UNKNOWN_SPEAKER = "Собеседник"


def normalize_character_name(word: str) -> Tuple[str, str]:
    """Нормализует имя персонажа и определяет его грамматический пол."""
    if "-" in word:
        parts = word.split("-")
        norm_parts = []
        gen = "male"
        for p in parts:
            p_norm, p_gen = normalize_character_name(p)
            norm_parts.append(p_norm)
            if p_gen:
                gen = p_gen
        return "-".join(norm_parts), gen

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


def extract_owner_or_sound(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Извлекает одушевлённого агента из конструкций звуков и частей тела (хохот женщин, глаза отца Василия)."""
    tokens = re.findall(r"[А-ЯЁа-яё-]+", text)
    for i, w in enumerate(tokens):
        w_norm = morph.parse(w)[0].normal_form.lower()
        if w_norm in BODY_PARTS or w.lower() in BODY_PARTS or w.lower() in SOUND_NOUNS:
            for j in range(i + 1, min(i + 7, len(tokens))):
                cand = tokens[j]
                if cand.lower() in {"в", "во", "на", "из", "изо", "к", "ко", "от", "с", "со", "по", "у", "за"}:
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
                        nxt = tokens[j+1]
                        nxt_p = morph.parse(nxt)
                        nxt_gent = [p2 for p2 in nxt_p if (nxt[0].isupper() or "Name" in p2.tag) and "gent" in p2.tag]
                        if nxt_gent:
                            t_title = TITLE_CANONICAL.get(cand.lower(), cand.capitalize())
                            norm = f"{t_title} {nxt_gent[0].normal_form.capitalize()}"
                    elif j > 0 and tokens[j-1].lower() in TITLES:
                        t_title = TITLE_CANONICAL.get(tokens[j-1].lower(), tokens[j-1].capitalize())
                        norm = f"{t_title} {norm}"
                    return norm, gen
    return None, None


def extract_subject_from_clause(
    clause: str,
    context_sentence: Optional[str] = None
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Извлекает грамматическое подлежащее (субъект речи/действия), пол и адресата из фрагмента."""
    if not clause:
        return None, None, None

    agent, agent_gen = extract_owner_or_sound(clause)
    if agent:
        return agent, agent_gen, None

    clean = re.sub(r'"[^"]*"', '', clause)
    clean = re.sub(r'«[^»]*»', '', clean)
    words = re.findall(r"[А-ЯЁа-яё-]+", clean)
    if not words:
        return None, None, None

    # Помечаем предложные группы направления речи и взгляда (к кому, на кого, в сторону кого)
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
            norm, _ = normalize_character_name(w)
            if norm.lower() not in NOISE_WORDS and morph.parse(w)[0].normal_form.lower() not in BODY_PARTS:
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

        # Глаголы речи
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
                # Разрешаем "Та" по контексту предыдущего предложения если возможно
                if w_l == "та" and context_sentence:
                    for cw in re.findall(r"[А-ЯЁа-яё-]+", context_sentence):
                        cp = morph.parse(cw)[0]
                        if ("anim" in cp.tag or "Name" in cp.tag) and cp.tag.gender == "femn":
                            fn, _ = normalize_character_name(cw)
                            if fn.lower() not in NOISE_WORDS and morph.parse(cw)[0].normal_form.lower() not in BODY_PARTS:
                                candidates.append((25, fn, "female", i))
                                break
                candidates.append((15, "она", "female", i))
            continue

        # Собирательные числительные (Все четверо) - СТРОГО В ИМЕНИТЕЛЬНОМ ПАДЕЖЕ
        if best.tag.POS == "NUMR" and "Coll" in best.tag and any("nomn" in p.tag for p in parses):
            candidates.append((15, "Все четверо", "male", i))
            continue

        # Субстантивированные прилагательные (Черноглазый)
        if best.tag.POS == "ADJF":
            if "plur" in best.tag:
                continue
            if i + 1 < len(words):
                next_p = morph.parse(words[i+1])[0]
                if next_p.tag.POS == "NOUN":
                    continue
            if w[0].isupper() and any("nomn" in p.tag for p in parses):
                g = "female" if best.tag.gender == "femn" else "male"
                if w.lower() not in NOISE_WORDS:
                    candidates.append((18, w.capitalize(), g, i))
            continue

        # Фильтр частей тела
        if best.normal_form.lower() in BODY_PARTS:
            continue

        # СТРОГО: единый парс должен содержать nomn и (anim или Name)
        nomn_anim = [p for p in parses if "nomn" in p.tag and ("anim" in p.tag or "Name" in p.tag or "Surn" in p.tag)]
        is_diminutive = (w[0].isupper() and w.lower().endswith(("ка", "ке", "ку", "кой", "ки")) and any("nomn" in p.tag for p in parses))

        if not nomn_anim and not is_diminutive:
            continue

        norm, g = normalize_character_name(w)
        if norm.lower() in NOISE_WORDS or w.lower() in NOISE_WORDS:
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


def extract_speaker_smart(text: str, is_leading: bool = False) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Разделяет ремарки на предложения и извлекает субъекта с учётом направления речи."""
    if not text:
        return None, None, None

    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    if is_leading:
        target = sentences[-1]
        context = sentences[-2] if len(sentences) > 1 else None
    else:
        target = sentences[0]
        context = sentences[1] if len(sentences) > 1 else None

    return extract_subject_from_clause(target, context)


def assign_roles(
    paragraphs: List[Dict],
    narrator_voice: str = None,
    excluded_voices: List[str] = None,
    aliases: Optional[Dict[str, str]] = None,
) -> List[Dict]:
    """Главная функция назначения ролей и голосов. aliases: {вариант имени: каноническое имя} для этой книги."""
    ALIASES.clear()
    ALIASES.update(aliases or {})
    if narrator_voice is None:
        narrator_voice = config.DEFAULT_NARRATOR_VOICE
    if excluded_voices is None:
        excluded_voices = []

    excluded_set = set(excluded_voices)

    male_pool = [
        vid for vid, info in config.VOICE_CATALOG.items()
        if info["gender"] == "male"
        and vid not in excluded_set
        and vid != narrator_voice
    ]
    female_pool = [
        vid for vid, info in config.VOICE_CATALOG.items()
        if info["gender"] == "female"
        and vid not in excluded_set
    ]

    if not male_pool:
        male_pool = [narrator_voice]
    if not female_pool:
        female_pool = list(male_pool)

    # ═══════════════════════════════════════════════════════════
    # ПРОХОД 1: Сбор персонажей (ТОЛЬКО из речи и хинтов!)
    # ═══════════════════════════════════════════════════════════
    character_genders: Dict[str, str] = {}

    for para in paragraphs:
        ptype = para.get("type", "paragraph")
        if ptype in ("dialogue", "chapter_title"):
            hint = para.get("attribution_hint", "")
            if hint:
                is_leading_hint = hint.rstrip().endswith(":")
                spk, gen, _ = extract_speaker_smart(hint, is_leading=is_leading_hint)
                if spk and spk not in ("он", "она"):
                    canon = ALIASES.get(spk, spk)
                    if canon.lower() not in NOISE_WORDS and morph.parse(canon)[0].normal_form.lower() not in BODY_PARTS:
                        if canon not in character_genders:
                            character_genders[canon] = gen or "male"
        elif ptype in ("narrator", "paragraph"):
            txt = para.get("text", "")
            has_speech = txt.rstrip().endswith(":") or any(v in txt.lower() for v in SPEECH_VERBS)
            if has_speech:
                spk, gen, _ = extract_speaker_smart(txt, is_leading=txt.rstrip().endswith(":"))
                if spk and spk not in ("он", "она"):
                    canon = ALIASES.get(spk, spk)
                    if canon.lower() not in NOISE_WORDS and morph.parse(canon)[0].normal_form.lower() not in BODY_PARTS:
                        if canon not in character_genders:
                            character_genders[canon] = gen or "male"

    print(f"  Предварительно найдено персонажей: {len(character_genders)}", flush=True)
    for name, gender in character_genders.items():
        print(f"    {name} -> {gender}", flush=True)

    character_voices: Dict[str, str] = {}
    male_idx = 0
    female_idx = 0

    for name, gender in character_genders.items():
        if gender == "female":
            voice = female_pool[female_idx % len(female_pool)]
            female_idx += 1
        else:
            voice = male_pool[male_idx % len(male_pool)]
            male_idx += 1
        character_voices[name] = voice

    # ═══════════════════════════════════════════════════════════
    # ПРОХОД 2: Построение сценария
    # ═══════════════════════════════════════════════════════════
    script = []
    recent_speakers: List[str] = []
    current_scene_subject: Optional[str] = None
    current_scene_gender: Optional[str] = None
    last_dialogue_speaker: Optional[str] = None
    scene_breaks = set()  # индексы частей, с которых начинается новая сцена

    for i, para in enumerate(paragraphs):
        text = para.get("text", "").strip()
        p_type = para.get("type", "paragraph")

        if p_type == "chapter_title":
            script.append({
                "part_id": len(script) + 1,
                "type": "chapter_title",
                "speaker": "narrator",
                "voice": narrator_voice,
                "gender": "male",
                "text": text,
            })
            recent_speakers = []
            current_scene_subject = None
            current_scene_gender = None
            last_dialogue_speaker = None
            continue

        if p_type == "empty_line":
            # Разрыв сцены: следующая часть начинает новую сцену (дольше пауза, модель видит «* * *»),
            # говорящие прошлой сцены не переносятся в новую
            if script and script[-1].get("type") != "chapter_title":
                scene_breaks.add(len(script))
            recent_speakers = []
            current_scene_subject = None
            current_scene_gender = None
            last_dialogue_speaker = None
            continue

        is_dlg = (p_type == "dialogue") or (p_type == "paragraph" and text.startswith(("-", "—", "–", "«")))

        if not is_dlg:
            # Слова автора: извлекаем действующее лицо сцены
            spk, gen, addr = extract_speaker_smart(text, is_leading=text.rstrip().endswith(":"))
            if spk and spk not in ("он", "она"):
                canon_spk = ALIASES.get(spk, spk)
                if canon_spk.lower() not in NOISE_WORDS and morph.parse(canon_spk)[0].normal_form.lower() not in BODY_PARTS:
                    current_scene_subject = canon_spk
                    current_scene_gender = gen
                    if canon_spk in recent_speakers:
                        recent_speakers.remove(canon_spk)
                    recent_speakers.insert(0, canon_spk)

            entry = {
                "part_id": len(script) + 1,
                "type": "narrator",
                "speaker": "narrator",
                "voice": narrator_voice,
                "gender": "male",
                "text": text,
            }
            if para.get("italic"):
                entry["italic"] = True  # курсив: LLM решит, мысль ли это персонажа
            if para.get("pid"):
                entry["pid"] = para["pid"]
            script.append(entry)
            continue

        # ДИАЛОГ: Определение говорящего
        hint = para.get("attribution_hint", "")
        final_spk = None
        gen = None

        # 0. Правило русской пунктуации: если прямая речь начинается со строчной буквы (после разрыва ремаркой) — это прямое продолжение того же оратора!
        clean_text = text.lstrip("-—– \t")
        if clean_text and clean_text[0].islower() and last_dialogue_speaker:
            final_spk = last_dialogue_speaker
            gen = character_genders.get(last_dialogue_speaker)

        # 1. Если предшествующий сегмент автора кончался на двоеточие — он явно вводит эту речь!
        if not final_spk and i > 0 and paragraphs[i-1]["type"] == "narrator" and paragraphs[i-1]["text"].rstrip().endswith(":"):
            prev_spk, prev_gen, _ = extract_speaker_smart(paragraphs[i-1]["text"], is_leading=True)
            if prev_spk and prev_spk not in ("он", "она"):
                final_spk = ALIASES.get(prev_spk, prev_spk)
                gen = prev_gen
            elif prev_spk in ("он", "она"):
                req_g = "female" if prev_spk == "она" else "male"
                if current_scene_subject and character_genders.get(current_scene_subject) == req_g:
                    final_spk = current_scene_subject
                else:
                    final_spk = next((x for x in recent_speakers if character_genders.get(x) == req_g), current_scene_subject)
                gen = req_g

        # 2. Если есть ремарка (hint) и она атрибутирует эту реплику
        if not final_spk and hint:
            is_leading_hint = False
            if i > 0 and paragraphs[i-1]["type"] == "narrator" and paragraphs[i-1]["text"].strip() == hint.strip():
                is_leading_hint = True

            spk, h_gen, addr = extract_speaker_smart(hint, is_leading=is_leading_hint)
            if spk and spk not in ("он", "она"):
                final_spk = ALIASES.get(spk, spk)
                gen = h_gen
            elif spk in ("он", "она"):
                req_g = "female" if spk == "она" else "male"

                # 2.1: Антецедент в предшествующем нарративе (если там был введен персонаж)
                if i > 0 and paragraphs[i-1]["type"] == "narrator":
                    prev_spk, p_gen, _ = extract_speaker_smart(paragraphs[i-1]["text"], is_leading=True)
                    if prev_spk and p_gen == req_g and prev_spk not in ("он", "она"):
                        final_spk = ALIASES.get(prev_spk, prev_spk)

                # 2.2: Если активный субъект текущей сцены соответствует требуемому полу
                if not final_spk and current_scene_subject and character_genders.get(current_scene_subject) == req_g:
                    final_spk = current_scene_subject

                # 2.3: В диалоге: если предыдущую реплику сказал собеседник A, то ответная реплика с местоимением относится ко ВТОРОМУ собеседнику!
                if not final_spk and last_dialogue_speaker:
                    other_spk = next((x for x in recent_speakers if x != last_dialogue_speaker and character_genders.get(x) == req_g), None)
                    if other_spk:
                        final_spk = other_spk
                    elif character_genders.get(last_dialogue_speaker) == req_g:
                        final_spk = last_dialogue_speaker

                # 2.4: Недавний персонаж требуемого пола
                if not final_spk:
                    final_spk = next((x for x in recent_speakers if character_genders.get(x) == req_g), current_scene_subject)
                gen = req_g

        # 3. Чередование собеседников
        if not final_spk:
            if last_dialogue_speaker:
                other_spk = next((x for x in recent_speakers if x != last_dialogue_speaker), None)
                if other_spk:
                    final_spk = other_spk
                    gen = character_genders.get(final_spk)
            if not final_spk and current_scene_subject:
                final_spk = current_scene_subject
                gen = current_scene_gender
            elif not final_spk and recent_speakers:
                final_spk = recent_speakers[0]
                gen = character_genders.get(final_spk)

        # 4. Если говорящий всё ещё не определён — смотрим вперёд (look-ahead)
        if not final_spk:
            for fwd in range(i + 1, min(i + 6, len(paragraphs))):
                f_txt = paragraphs[fwd].get("text", "")
                f_hint = paragraphs[fwd].get("attribution_hint", "")
                for ft in (f_hint, f_txt):
                    if ft:
                        f_spk, f_g, _ = extract_speaker_smart(ft, is_leading=False)
                        if f_spk and f_spk not in ("он", "она"):
                            final_spk = ALIASES.get(f_spk, f_spk)
                            gen = f_g
                            break
                if final_spk:
                    break

        final_spk = ALIASES.get(final_spk, final_spk or UNKNOWN_SPEAKER)

        # Регистрация нового персонажа на лету при необходимости
        if final_spk not in character_voices:
            char_gender = character_genders.get(final_spk, gen or "male")
            if char_gender == "female":
                v = female_pool[female_idx % len(female_pool)]
                female_idx += 1
            else:
                v = male_pool[male_idx % len(male_pool)]
                male_idx += 1
            character_voices[final_spk] = v
            character_genders[final_spk] = char_gender
            print(f"    Новый персонаж на лету: {final_spk} ({char_gender}) -> {v}", flush=True)

        voice = character_voices[final_spk]
        assigned_gender = character_genders.get(final_spk, "male")

        # Обновление стека недавних ораторов
        if final_spk in recent_speakers:
            recent_speakers.remove(final_spk)
        recent_speakers.insert(0, final_spk)
        last_dialogue_speaker = final_spk

        # Мысль: мысленная речь «+ ... +», ремарка «подумал он» / «мелькнула мысль», или такое слово в самой реплике
        from src.parser_txt import is_thought_hint
        is_thought = bool(para.get("mind")) or is_thought_hint(hint or "") or bool(
            re.search(r"\b(подумал|подумала|подумалось|в мыслях|про себя|мысленно)\b", text, re.IGNORECASE))
        entry = {
            "part_id": len(script) + 1,
            "type": "dialogue",
            "speaker": final_spk,
            "voice": voice,
            "gender": assigned_gender,
            "text": text,
            "is_thought": is_thought,
        }
        is_tele_hint = bool(
            hint and re.search(
                r"\b(телепатич|(?:раздал\w*|прозвучал\w*|вспыхнул\w*|послышал\w*)\s+в\s+(?:его\s+|её\s+|ее\s+|их\s+)?(?:голове|мозгу|разуме|сознании)|в\s+(?:его\s+|её\s+|ее\s+|их\s+)?(?:голове|мозгу|разуме|сознании)\s+(?:прозвучал|раздал|вспыхнул|послышал|голос)|мысленно\s+(?:передал|послал|ответил|произнёс|произнес)|вокс-мысл)",
                hint, re.IGNORECASE,
            )
        )
        if para.get("mind") or is_tele_hint:
            entry["mind"] = True
            entry["is_telepathy"] = True
            entry["is_thought"] = True
        if para.get("pid"):
            entry["pid"] = para["pid"]
        script.append(entry)

    # Lenin Audio Books 0.4: финальная раздача голосов (главным героям самые непохожие голоса)
    from src.casting import cast_voices
    cast_voices(script, narrator_voice, excluded_voices)
    for k in scene_breaks:
        if k < len(script) and script[k].get("type") != "chapter_title":
            script[k]["scene_start"] = True

    return script


def save_script(script: List[Dict], filepath: str):
    """Сохраняет сценарий разметки в JSON."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(script, f, ensure_ascii=False, indent=2)


def load_script(filepath: str) -> List[Dict]:
    """Загружает проверенный сценарий из JSON."""
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)
