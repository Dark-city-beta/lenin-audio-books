"""
Парсер TXT файлов для Lenin Audio Books.
Интеллектуальная сегментация художественного текста на реплики персонажей
и слова автора с поддержкой пунктуации прямой речи, многострочных реплик и хинтов.
"""

import itertools
import re
from typing import List, Dict

_SPEECH_VERB_RE = re.compile(
    r"\b("
    r"сказ(ал|ала|али|ано|ать|у|ешь|ет|ем|ете|ут)|"
    r"говор(ит|ят|ил|ила|или|ить|я)|"
    r"молв(ит|ят|ил|ила|или|ить)|"
    r"ответ(ил|ила|или|ить|ит|ят)|отвеч(ает|ают|ал|ала|али|ать)|"
    r"спрос(ил|ила|или|ить|ит|ят)|спрашив(ает|ают|ал|ала|али|ать)|"
    r"крикн(ул|ула|ули|уть)|крич(ит|ат|ал|ала|али|ать)|закрич(ал|ала|али)|"
    r"шепн(ул|ула|ули|уть)|шепч(ет|ут)|шепт(ал|ала|али|ать)|прошепт(ал|ала|али)|"
    r"воскликн(ул|ула|ули|уть)|восклиц(ает|ают|ал|ала|али|ать)|"
    r"проговор(ил|ила|или|ить|ит|ят)|"
    r"произнес(ти|ла|ло|ли|)|произнос(ит|ят|ил|ила|или)|"
    r"попрос(ил|ила|или|ить|ит|ят)|прос(ит|ят|ил|ила|или|ить)|"
    r"приказ(ал|ала|али|ать|ывает|ывают)|"
    r"добав(ил|ила|или|ить|ит|ят)|добавля(ет|ют|л|ла|ли|ть)|"
    r"замет(ил|ила|или|ить|ит|ят)|замеч(ает|ают|ал|ала|али|ать)|"
    r"встав(ил|ила|или|ить|ит|ят)|вставля(ет|ют|л|ла|ли|ть)|"
    r"возраз(ил|ила|или|ить|ит|ят)|возраж(ает|ают|ал|ала|али|ать)|"
    r"переб(ил|ила|или|ить)|перебив(ает|ают|ал|ала|али|ать)|"
    r"подтверд(ил|ила|или|ить|ит|ят)|"
    r"поясн(ил|ила|или|ить|ит|ят)|поясня(ет|ют|л|ла|ли|ть)|"
    r"удив(ился|илась|ились|иться)|удивля(ется|ются|лся|лась|лись)|"
    r"отозв(ался|алась|ались|аться)|отзыв(ается|аются|ался|алась|ались)|"
    r"проворч(ал|ала|али)|ворч(ит|ат|ал|ала|али)|"
    r"буркн(ул|ула|ули)|пробурч(ал|ала|али)|"
    r"подум(ал|ала|али)|дум(ает|ают|ал|ала|али)|"
    r"вскрич(ал|ала|али)|взмол(ился|илась|ились)|"
    r"зап(ел|ела|ели)|подал(а|о|и|)|обрат(ился|илась|ились)|"
    r"нач(ал|ала|али)|продолж(ал|ала|али)|объяв(ил|ила|или)|"
    # глаголы ремарок без «речи» в значении: «— Вешайте, — согласился художник»
    r"соглас(ился|илась|ились)|подхват(ил|ила|или)|осведом(ился|илась|ились)|"
    r"похвал(ил|ила|или)|попрос(ился|илась|ились)|доконч(ил|ила|или)|законч(ил|ила|или)|"
    r"прерв(ал|ала|али)|примолв(ил|ила|или)|пробормот(ал|ала|али)|бормот(ал|ала|али)|"
    r"отрез(ал|ала|али)|зарев(ел|ела|ели)|рявкн(ул|ула|ули)|вздохн(ул|ула|ули)|"
    r"усмехн(улся|улась|улись)|улыбн(улся|улась|улись)|поморщ(ился|илась|ились)|"
    r"окликн(ул|ула|ули)|позв(ал|ала|али)|повтор(ил|ила|или|ял|яла)|уточн(ил|ила|или)|"
    r"напомн(ил|ила|или)|признал(ся|ась|ись)|пожаловал(ся|ась|ись)|прошипел(а|и)?|"
    r"простонал(а|и)?|всхлипн(ул|ула)|согласил(ся|ась)|хмыкн(ул|ула)|буркнул(а)?|"
    r"пискн(ул|ула)|выдохн(ул|ула)|сообщ(ил|ила|или)|предлож(ил|ила|или)|приказал(а|и)?|"
    r"обраща(ется|ются|лся|лась|лись)|гроз(ит|ят|ил|ила|или)|пригроз(ил|ила|или)|"
    r"начина(ет|ют|л|ла|ли)|продолжа(ет|ют)|замет(ит|ят)|кивн(ул|ула)|"
    # 0.8: частые в переводной фантастике, в том числе телепатия («послал Игнис»)
    r"произн[её]с(ла|ли|)|изр[её]к(ла|ли|)|прорыч(ал|ала|али)|пообещ(ал|ала|али)|"
    r"посл(ал|ала|али)|перед(ал|ала|али)|продолж(ил|ила|или)|прохрип(ел|ела|ели)|"
    r"процед(ил|ила|или)|пророкот(ал|ала|али)|прогрем(ел|ела|ели)|провозглас(ил|ила|или)|"
    r"парир(овал|овала|овали)|отмет(ил|ила|или)|откликн(улся|улась|улись)|заор(ал|ала|али)|"
    r"огрызн(улся|улась|улись)|рыкн(ул|ула|ули)|выдав(ил|ила|или)|поправ(ил|ила|или)|"
    r"раздал(ся|ась|ось|ись)|разда(ётся|ется|ются|вался|валась|валось|вались)|"
    r"прозвучал(а|о|и)?|послышал(ся|ась|ось|ись)|дон[её]с(ся|лась|лось|лись)|"
    r"врезал(ся|ась|ось|ись)|отдал(ся|ась|ось|ись)"
    r")\b",
    re.IGNORECASE,
)


def parse_txt(filepath: str) -> List[Dict]:
    # Кодировку определяем сами: книги часто приходят в windows-1251, KOI8-R, UTF-16
    from src.book_import import decode_text
    with open(filepath, "rb") as file:
        raw_text, _enc = decode_text(file.read())
    raw_text = normalize_dashes(raw_text.replace("\r\n", "\n").replace("\r", "\n"))

    paragraphs = _split_into_paragraphs(raw_text)
    segments: List[Dict] = []
    mind_open = False

    for para in paragraphs:
        p_type = para.get("type", "paragraph")
        p_text = para.get("text", "").strip()
        if not p_text:
            continue

        if p_type in ("chapter_title", "empty_line"):
            segments.append(para)
            if p_type == "chapter_title":
                mind_open = False
        else:
            segs, mind_open = segment_paragraph(p_text, mind_open)
            segments.extend(segs)

    _link_attribution_hints(segments)
    return _cleanup_segments(segments)


# ─── Общая разбивка абзаца (TXT и FB2) ──────────────────────────────────

# Все виды длинного тире приводим к «—»: в разных изданиях одной серии речь бывает и через «―»
_DASHES = str.maketrans({"―": "—", "‒": "—", "⸺": "—"})
# Мысленная речь (телепатия) «+ Ты слышишь меня? + послал он»: плюс, не касающийся букв и цифр.
# Знак ударения «з+амок» всегда стоит вплотную к гласной и сюда не попадает.
_MIND_PLUS = re.compile(r"(?<![А-Яа-яЁёA-Za-z0-9+])\+(?![А-Яа-яЁёA-Za-z0-9+])")
_THINK_RE = re.compile(
    r"\b(по)?дума(л|ла|ли|ло|лось|ет|ют|ешь|ю|я)\b|\bмысл|\bпро себя\b|\bв голове\b|\bв разуме\b|"
    r"\bв сознании\b|\bпронеслось\b|\bмелькнул|\bпослал(а|и)?\b|\bтелепат",
    re.IGNORECASE,
)


def normalize_dashes(text: str) -> str:
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\u00a0", " ")
    text = re.sub(r"([.,!?;:])[\[(\{]\d{1,3}[\])\}](?=[А-Яа-яЁёA-Za-z])", r"\1 ", text)  # note_nospace
    text = re.sub(r"(?<=[А-Яа-яЁёA-Za-z.,!?;:])[\[(\{]\d{1,3}[\])\}]", "", text)
    text = re.sub(r"\s*[\[(]\s*прим\.?\s*пер(?:ев)?\.?\s*[\])]", "", text, flags=re.IGNORECASE)
    if "+++" in text:
        text = re.sub(r"(?:^|\s)\+{3,}\s*|\s*\+{3,}(?:$|\s)", " ", text)
    if "\u201e" in text:
        text = text.replace("\u201e", "«").replace("\u201c", "»")
    if "--" in text:
        text = re.sub(r"(?<!-)-{2,3}(?!-)", "\u2014", text)
    return text.translate(_DASHES)


def is_thought_hint(text: str) -> bool:
    """Ремарка о мысли («подумал он», «мелькнула мысль»): смотрим только её первое предложение."""
    if not text:
        return False
    t = text.strip(" —–-,")
    parts = re.split(r"(?<=[.!?…])\s", t)
    # Ремарка перед двоеточием вводит реплику своим последним предложением, после реплики первым
    clause = parts[-1] if t.endswith(":") else parts[0]
    think = _THINK_RE.search(clause)
    if not think or re.search(r"\bвслух\b", clause, re.IGNORECASE):  # «думает вслух городовой» это речь
        return False
    # «сказал Манилов, которому понравилась такая мысль»: глагол речи раньше слова о мысли, это речь
    for m in _SPEECH_VERB_RE.finditer(clause[:think.start()]):
        if not m.group(0).lower().startswith(("подум", "дум")):
            return False
    return True


_LETTER = re.compile(r"[А-Яа-яЁёA-Za-z0-9]")


def _plus_marks(text: str) -> List[tuple]:
    """
    Знаки «+» мысленной речи: (позиция, 'open' | 'close' | '?').
    «+Нет+, – сказал я» и «+ Хелекфон? + послал я»: открывающий плюс стоит перед словом,
    закрывающий после слова или знака препинания. Плюс между двумя буквами (з+амок) это ударение.
    """
    marks = []
    for m in re.finditer(r"\+", text):
        i = m.start()
        b = text[i - 1] if i > 0 else ""
        a = text[i + 1] if i + 1 < len(text) else ""
        if (b and _LETTER.match(b) and a and _LETTER.match(a)) or b == "+" or a == "+":
            continue
        b_open = not b or b.isspace() or b in "«\"„“(—–-"
        a_close = not a or a.isspace() or a in ".,!?…:;»\"“”)—–-"
        if b_open and not a_close:
            kind = "open"
        elif not b_open and a_close:
            kind = "close"
        elif not b:
            kind = "open"
        elif not a:
            kind = "close"
        else:
            kind = "?"
        marks.append((i, kind))
    return marks


_PID = itertools.count(1)


def segment_paragraph(text: str, mind_open: bool = False):
    """Как _segment_paragraph, плюс номер абзаца pid у каждого сегмента (по нему видно, где кончается абзац)."""
    segs, inside = _segment_paragraph(text, mind_open)
    pid = next(_PID)
    for s in segs:
        s["pid"] = pid
    return segs, inside


def _segment_paragraph(text: str, mind_open: bool = False):
    """
    Абзац -> сегменты речи и слов автора. Возвращает (сегменты, mind_open):
    mind_open = мысленная речь «+ ...» не закрылась и продолжается в следующем абзаце.
    """
    text = normalize_dashes(text).strip()
    if not text:
        return [], False
    marks = _plus_marks(text)
    if not marks:  # мысленная речь без плюсов на следующий абзац не переносится
        return _parse_paragraph(text), False
    if mind_open and marks[0][1] == "open":
        mind_open = False  # прошлый абзац просто не закрыл плюс

    pieces, pos = [], 0
    for i, _k in marks:
        pieces.append(text[pos:i])
        pos = i + 1
    pieces.append(text[pos:])
    segments: List[Dict] = []
    inside = mind_open
    for k, piece in enumerate(pieces):
        piece = piece.strip()
        if k > 0:  # знак перед этим куском открывает или закрывает мысленную речь
            kind = marks[k - 1][1]
            inside = True if kind == "open" else False if kind == "close" else not inside
        if piece and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", piece):
            if inside:
                # «+ Покоришься, — пообещал Берущий Клятвы. — Ты силен +»: ремарку читает рассказчик
                segments.extend(_speech_with_remarks(piece.strip(" «»"), mind=True)
                                or [{"type": "dialogue", "text": "«" + piece.strip(" «»") + "»",
                                     "attribution_hint": None, "mind": True}])
            elif k > 0 and segments and segments[-1].get("mind") and re.match(r"^[-—–]\s*[а-яё]", piece):
                # «+Он дал её?+ — спросил Калитиедиес. — А ты?»: после мысленной речи тире открывает
                # ремарку, а не реплику; дальше по тире снова чередуются речь и ремарка
                toks = re.split(r"(?<=[.!?…,:])\s+[-—–]\s+", re.sub(r"^[-—–]\s*", "", piece), maxsplit=1)
                segments.append({"type": "narrator", "text": toks[0].strip(), "attribution_hint": None})
                if len(toks) > 1 and toks[1].strip():
                    segments.extend(_parse_dash_dialogue("— " + toks[1].strip()))
            else:
                segments.extend(_parse_paragraph(piece))
    # Ремарка к мысленной речи: «+ Ариман? + послал он» или «Он послал: + ... +»
    for idx, seg in enumerate(segments):
        if seg.get("mind") and not seg.get("attribution_hint"):
            nxt = segments[idx + 1] if idx + 1 < len(segments) else None
            prv = segments[idx - 1] if idx > 0 else None
            if prv and prv["type"] == "narrator" and prv["text"].rstrip().endswith(":"):
                seg["attribution_hint"] = prv["text"]
            elif nxt and nxt["type"] == "narrator" and len(nxt["text"]) < 300:
                seg["attribution_hint"] = nxt["text"]
            elif prv and prv["type"] == "narrator":
                seg["attribution_hint"] = prv["text"]
    return segments, inside


def _split_into_paragraphs(raw_text: str) -> List[Dict]:
    """
    Разбивает сырой текст на смысловые параграфы с учётом:
    1. Пустых строк
    2. Красной строки (отступ 2+ пробела или таб)
    3. Начала реплики диалога (тире -/—/– или кавычки при сбалансированных кавычках)
    4. Заголовков глав
    """
    lines = raw_text.split("\n")
    paragraphs = []
    curr = []
    prev_empty = False

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            if curr:
                p_text = " ".join(curr).strip()
                paragraphs.append({"type": _detect_chapter(p_text), "text": p_text})
                curr = []
            if not prev_empty and paragraphs:
                paragraphs.append({"type": "empty_line", "text": ""})
            prev_empty = True
            continue

        prev_empty = False

        # Признаки начала нового параграфа:
        is_new = False
        if raw_line.startswith("  ") or raw_line.startswith("\t"):
            is_new = True
        elif stripped.startswith("*") or stripped.lower().startswith("глава ") or stripped.lower().startswith("часть "):
            is_new = True
        else:
            # Проверяем баланс кавычек в уже накопленном тексте
            curr_text = " ".join(curr)
            quotes_balanced = (curr_text.count("«") == curr_text.count("»"))

            if quotes_balanced:
                if _starts_with_dash_dialogue(raw_line):
                    is_new = True
                elif stripped.startswith(("«", "“")):
                    is_new = True

        if is_new and curr:
            p_text = " ".join(curr).strip()
            paragraphs.append({"type": _detect_chapter(p_text), "text": p_text})
            curr = []

        curr.append(stripped)

    if curr:
        p_text = " ".join(curr).strip()
        paragraphs.append({"type": _detect_chapter(p_text), "text": p_text})

    return paragraphs


def _detect_chapter(text: str) -> str:
    first = text.split("\n")[0].strip()
    if first.lower().startswith("глава ") or first.lower().startswith("часть "):
        return "chapter_title"
    if len(first) < 50 and first.isupper() and re.search(r"[А-ЯA-Z]", first):
        return "chapter_title"
    if first.startswith("*") and first.endswith("*") and len(first) < 60:
        return "chapter_title"
    return "paragraph"


def _starts_with_dash_dialogue(text: str) -> bool:
    t = text.strip()
    if t.startswith("- "):
        return True
    return len(t) > 1 and t[0] in ("\u2014", "\u2013") and (len(t) == 1 or t[1] == " " or t[1] != "-")


def _parse_paragraph(text: str) -> List[Dict]:
    """
    Разбирает текст одного параграфа на фрагменты речи и рассказчика.
    """
    text = text.strip()
    if not text:
        return []

    # 1. Диалог с начальным тире (кавычки внутри него это цитаты в речи: «Сын отечества»)
    if _starts_with_dash_dialogue(text):
        return _parse_dash_dialogue(text)

    # 1b. Пропущенное открывающее тире в FB2: «Какое из них? - уточнил Магнус.»
    m_miss = re.match(r"^[^«\"\n]{2,320}[,!?\u2026]\s*[\u2014\u2013-]\s+([а-яё][^\n]{1,140})", text)
    if m_miss and not text.startswith("«"):
        tail_r = m_miss.group(1).strip()
        first_w = tail_r.split()[0].lower().strip(",.!?;:") if tail_r else ""
        if first_w not in ("и", "а", "но", "что", "как", "когда", "если", "ведь", "чтобы") and _SPEECH_VERB_RE.search(tail_r[:60]):
            return _parse_dash_dialogue("- " + text)

    # 2. Диалог в кавычках-ёлочках «...»
    if "«" in text and "»" in text:
        return _parse_inline(text)

    # 3. Обычное повествование
    return [{"type": "narrator", "text": text, "attribution_hint": None}]


def _parse_dash_dialogue(text: str) -> List[Dict]:
    """
    Разбирает диалог с тире:
    — Реплика, — сказал автор. — Продолжение реплики.
    Поддерживает двоеточия перед тире прямой речи.
    """
    clean_speech = re.sub(r"^[-—–]\s*", "", text).strip()
    tokens = re.split(r"(?<=[.!?\u2026,:])(?:\s+[-\u2014\u2013]|\s*[\u2014\u2013])\s+", clean_speech)

    if len(tokens) == 1:
        return [{"type": "dialogue", "text": "- " + tokens[0].strip(), "attribution_hint": None}]

    tokens = _repair_missing_dash(tokens)
    tokens = _collapse_false_remarks(tokens)
    # «— Что? — спросил Ариман. Демон дрожал. «Он распадается», — прошептал он»: после ремарки
    # речь идёт в кавычках, и чередование по тире ломается. С первой такой ремарки разбираем по кавычкам
    # Так же, если в ремарке кавычки открылись и закрываются дальше: «— Мы готовы? — сказал Сильван.
    # «Зачем я говорю? — спросил себя он. — Он не хочет...»» (мысль с ремарками внутри кавычек)
    cut = next((i for i in range(1, len(tokens), 2)
                if "«" in tokens[i] and ("»" in tokens[i] or tokens[i].count("«") > tokens[i].count("»"))), len(tokens))
    segments = []
    for idx, tok in enumerate(tokens[:cut]):
        tok = tok.strip()
        if not tok:
            continue
        if idx % 2 == 0:
            # Реплика диалога
            hint = None
            if idx > 0 and tokens[idx - 1].strip().endswith(":"):
                hint = tokens[idx - 1].strip()
            elif idx + 1 < len(tokens):
                hint = tokens[idx + 1].strip()
            elif idx > 0:
                hint = tokens[idx - 1].strip()
            # «— ...и это связывает нас. «Но чего ради, Ариман?»»: кавычки в самом конце реплики после
            # законченной фразы обычно мысль или чужие слова, отдельная строка (решит Qwen)
            tail_q = re.match(r"^(.*?[.!?…])\s+(«[^«»]+»)[.!?…]?$", tok, re.S)
            if tail_q:
                segments.append({"type": "dialogue", "text": "- " + tail_q.group(1).strip(), "attribution_hint": hint})
                segments.append({"type": "dialogue", "text": tail_q.group(2), "attribution_hint": None})
                continue
            segments.append({"type": "dialogue", "text": "- " + tok, "attribution_hint": hint})
        else:
            # Ремарка автора
            segments.append({"type": "narrator", "text": tok, "attribution_hint": None})

    if cut < len(tokens):
        tail = _parse_inline(" — ".join(t.strip() for t in tokens[cut:]))
        for k, seg in enumerate(tail):
            # «…», — прошептала она. — Скоро.  Ремарка после кавычек, за ней снова речь через тире
            split = _remark_then_speech(seg["text"]) if seg["type"] == "narrator" and k > 0 \
                and tail[k - 1]["type"] == "dialogue" else None
            segments.extend(split or [seg])
    return segments


def _remark_then_speech(text: str):
    toks = re.split(r"(?<=[.!?\u2026,:])(?:\s+[-\u2014\u2013]|\s*[\u2014\u2013])\s+", text.strip().lstrip(",\u2014\u2013- ").strip())
    if len(toks) < 2 or not _SPEECH_VERB_RE.search(toks[0][:80]):
        return None
    return [{"type": "dialogue", "text": "- " + t.strip(), "attribution_hint": toks[i - 1].strip()} if i % 2
            else {"type": "narrator", "text": t.strip(), "attribution_hint": None}
            for i, t in enumerate(toks) if t.strip()]


_ptxt_morph = []


def _is_verb_token(word: str) -> bool:
    w = re.sub(r"[^а-яёА-ЯЁ]", "", word or "").lower()
    if len(w) < 2:
        return False
    if not _ptxt_morph:
        try:
            import pymorphy3
            _ptxt_morph.append(pymorphy3.MorphAnalyzer())
        except Exception:
            _ptxt_morph.append(None)
    m = _ptxt_morph[0]
    if m is None:
        return False
    ps = m.parse(w)
    return bool(ps) and (ps[0].tag.POS in ("VERB", "GRND") or any(p.tag.POS == "VERB" and p.score >= 0.35 for p in ps[:2]))


def _action_remark_match(text: str) -> bool:
    m = _ACTION_REMARK.match(text)
    if not m:
        return False
    # Защита от ложных срабатываний на существительных на -ла/-ли («куски металла»)
    last_w = m.group(0).split()[-1]
    return _is_verb_token(last_w)


def _looks_like_remark(tok: str) -> bool:
    t = tok.strip()
    if not t or len(t) > 180 or any(ch in t for ch in ("?", "!", "\u2026")):
        return False
    if _SPEECH_VERB_RE.search(t[:100]) or _action_remark_match(t):
        return True
    # Настоящая ремарка после запятой-тире часто начинается с редкого глагола («смирился Ариман», «окончил Магнус», «заявил он»)
    ws = t.split()[:3]
    if ws and ws[0][:1].islower():
        if _is_verb_token(ws[0]):
            return True
        if len(ws) >= 2 and ws[1][:1].islower() and _is_verb_token(ws[1]):
            return True
    return False


def _collapse_false_remarks(tokens: List[str]) -> List[str]:
    """Склеивает ложную ремарку внутри речи (после запятой и тире без глагола речи/действия)."""
    out = list(tokens)
    # Проверяем и tokens[1]: вставное тире внутри реплики («- Да, то, что сотворили здесь, - мерзко...»)
    while len(out) > 1 and out[0].rstrip().endswith(",") and out[1].lstrip()[:1].islower() and not _looks_like_remark(out[1]):
        out[0] = out[0].rstrip() + " - " + out[1].lstrip()
        out.pop(1)
        if len(out) > 1 and not _looks_like_remark(out[1]):
            out[0] = out[0].rstrip() + " - " + out[1].lstrip()
            out.pop(1)
    i = 3
    while i < len(out):
        if not _looks_like_remark(out[i]):
            out[i - 1] = out[i - 1].rstrip() + " - " + out[i].lstrip()
            out.pop(i)
            if i < len(out) and not _looks_like_remark(out[i]):
                out[i - 1] = out[i - 1].rstrip() + " - " + out[i].lstrip()
                out.pop(i)
                continue
        i += 2
    return out


def _repair_missing_dash(tokens: List[str]) -> List[str]:
    """
    Опечатка издания: «— О, вы не знаете его, — отвечал Манилов, у него много остроумия...
    Фемистоклюс, — продолжал он, — хочешь?» После «отвечал Манилов,» пропущено тире, и дальше
    реплики и ремарки меняются местами. Признак: на месте реплики стоит ремарка («продолжал он,»),
    а предыдущая ремарка начинается с глагола речи и после запятой продолжается речью.
    """
    tokens = list(tokens)
    i = 2
    while i < len(tokens):
        cur, prev = tokens[i].strip(), tokens[i - 1].strip()
        if (cur and cur[0].islower() and len(cur) < 120 and cur[-1] in ",:"
                and _SPEECH_VERB_RE.match(cur) and _SPEECH_VERB_RE.match(prev)
                and re.match(r"^\w+\s+\w+", cur)):  # «продолжал он,», «обращается надзиратель к городовому,»
            cut = _remark_end(prev)
            if cut:
                tokens[i - 1:i] = [prev[:cut].strip(), prev[cut:].strip()]  # дальше чётность восстанавливается сама
                i += 3
                continue
        i += 2
    return tokens


_GERUND = re.compile(r"^[а-яё]+(я|в|вши|вшись|ясь|аясь|учи|ючи)$")


def _remark_end(remark: str) -> int:
    """
    Где кончается ремарка, после которой в издании пропущено тире:
    «отвечал Манилов, | у него много остроумия», «говорит Очумелов строго, кашляя и шевеля
    бровями. | Хорошо... Чья собака?». Деепричастия («кашляя») и «и/а/но» ремарку продолжают.
    Возвращает позицию начала речи или 0.
    """
    for m in re.finditer(r"([,.!?…]+)\s+(\S+)", remark[:200]):
        punct, word = m.group(1), m.group(2).strip("«\"(")
        if "," in punct:
            if _GERUND.match(word) or word in ("и", "а", "но", "не", "что", "как", "когда"):
                continue
            return m.start(2)
        if word[:1].isupper():
            return m.start(2)
    return 0


def _parse_inline(text: str) -> List[Dict]:
    segments: List[Dict] = []
    pos = 0

    while pos < len(text):
        open_pos = text.find("\u00ab", pos)
        if open_pos == -1:
            remainder = text[pos:].strip()
            if remainder and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", remainder):
                segments.append({"type": "narrator", "text": remainder, "attribution_hint": None, "_span": (pos, len(text))})
            break

        before = text[pos:open_pos].strip()
        if before and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", before):
            segments.append({"type": "narrator", "text": before, "attribution_hint": None, "_span": (pos, open_pos)})

        close_pos = _find_closing_guillemet(text, open_pos)
        if close_pos == -1:
            quoted = text[open_pos:].strip()
            # Кавычки не закрыты (опечатка издания): «Ты не должен слушать, — сказал он себе. Он отворил...
            # Речь до ремарки, ремарка и всё дальше это слова автора
            m_open = re.match(r"^«(?P<speech>.*?[,.!?…])\s+[-—–]\s+(?P<rest>.+)$", quoted, re.S)
            if m_open and (_SPEECH_VERB_RE.search(m_open.group("rest")[:60]) or _ACTION_REMARK.match(m_open.group("rest"))):
                segments.append({"type": "dialogue", "text": "«" + m_open.group("speech").rstrip(",").strip() + "»",
                                 "attribution_hint": m_open.group("rest")[:200]})
                segments.append({"type": "narrator", "text": m_open.group("rest").strip(), "attribution_hint": None})
                break
            if quoted:
                seg_type = "dialogue" if _is_inline_dialogue(before, quoted, "") else "narrator"
                segments.append({"type": seg_type, "text": quoted, "attribution_hint": None})
            break

        quoted = text[open_pos : close_pos + 1].strip()
        after = text[close_pos + 1 :].strip()
        if quoted:
            seg_type = "dialogue" if _is_inline_dialogue(before, quoted, after) else "narrator"
            if seg_type == "dialogue":
                inner = quoted.strip().strip("«").rstrip("».").strip()
                # Ремарка автора внутри кавычек: «Его зовут Гелио, — отозвался Ариман. — Помнишь его?»
                split = _speech_with_remarks(inner)
                if split:
                    segments.extend(split)
                else:
                    seg = {"type": "dialogue", "text": quoted, "attribution_hint": None}
                    if before and before.rstrip().endswith(":"):
                        seg["attribution_hint"] = before
                    segments.append(seg)
            else:
                segments.append({"type": "narrator", "text": quoted, "attribution_hint": None,
                                 "_span": (open_pos, close_pos + 1)})

        pos = close_pos + 1

    # Слова автора, разрезанные кавычками («Он читал «Войну и мир» и газету «Правда» каждый вечер»),
    # снова одна часть, как в книге, с запятыми между кусками: иначе каждый кусок читался отдельно,
    # с паузой, а «и» и запятые между названиями пропадали
    merged: List[Dict] = []
    for seg in segments:
        sp, prev = seg.get("_span"), (merged[-1] if merged else None)
        if (sp and prev and prev.get("_span") and seg["type"] == prev["type"] == "narrator"
                and not re.search(r"[А-ЯЁа-яёA-Za-z0-9]", text[prev["_span"][1]:sp[0]])):
            a = prev["_span"][0]
            merged[-1] = {"type": "narrator", "text": text[a:sp[1]].strip(), "attribution_hint": None, "_span": (a, sp[1])}
        else:
            merged.append(seg)
    # Точка после закрывающей кавычки в конце («Корабль назывался «Дщерь Хель».») остаётся во фразе:
    # без неё синтез не опускает интонацию в конце
    last = merged[-1] if merged else None
    if last and last.get("_span") and last["type"] == "narrator":
        rest = text[last["_span"][1]:]
        if rest.strip() and not re.search(r"[А-ЯЁа-яёA-Za-z0-9«]", rest):
            last["text"] = (last["text"] + rest).strip()
    for seg in merged:
        seg.pop("_span", None)
    segments = merged

    _link_attribution_hints(segments)
    return _cleanup_segments(segments)


_ACTION_REMARK = re.compile(r"^[а-яё]+(?:\s+[А-ЯЁа-яё]+){0,2}\s+[а-яё]+(?:ал|ял|ил|ел|ул|ыл|ол|ла|ли|лся|лась|лись)\b")
# Ремарка кончается знаком препинания перед тире: «— его голос оборвался, Кармента ощутила страх — он
# казался тёплым. — Я не хочу...»: тире без знака перед ним (страх — он) ремарку не заканчивает
_INNER_REMARK = re.compile(r"^(?P<first>.*?[,.!?…])\s*[-—–]\s+(?P<remark>.*?[,.!?…:;])\s+[-—–]\s+(?P<second>.*)$", re.DOTALL)


def split_inner_remarks(inner: str) -> List[tuple]:
    """
    Речь в кавычках с ремаркой автора внутри -> [("speech", ...), ("remark", ...), ("speech", ...)].
    «Покоришься, — пообещал Берущий Клятвы. — Ты силен» -> «Покоришься», «пообещал Берущий Клятвы.», «Ты силен».
    Без ремарки: [("speech", inner)].
    """
    m = _INNER_REMARK.match(inner.strip())
    if m:
        first, remark, second = (m.group(k).strip() for k in ("first", "remark", "second"))
        # Ремарка: глагол речи или «кто + действие в прошедшем» с маленькой буквы
        # («она остановилась», «навигатор покачал головой»); «это важно» внутри речи не ремарка
        if first and second and len(remark) < 300 and (_SPEECH_VERB_RE.search(remark) or _ACTION_REMARK.match(remark)):
            return [("speech", first.rstrip(",").strip()), ("remark", remark)] + split_inner_remarks(second)
    return [("speech", inner.strip())]


def _speech_with_remarks(inner: str, mind: bool = False) -> List[Dict]:
    """Сегменты речи и ремарок из split_inner_remarks; пустой список, если ремарки внутри нет."""
    parts = split_inner_remarks(inner)
    if len(parts) < 2:
        return []
    out: List[Dict] = []
    for i, (kind, text) in enumerate(parts):
        if kind == "remark":
            out.append({"type": "narrator", "text": text, "attribution_hint": None})
            continue
        near = [t for k, t in parts[i + 1:i + 2] + parts[max(0, i - 1):i] if k == "remark"]
        seg = {"type": "dialogue", "text": "«" + text + "»", "attribution_hint": near[0] if near else None}
        if mind:
            seg["mind"] = True
        out.append(seg)
    return out


def _find_closing_guillemet(text: str, open_pos: int) -> int:
    depth = 0
    index = open_pos
    while index < len(text):
        if text[index] == "\u00ab":
            depth += 1
        elif text[index] == "\u00bb":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def _is_inline_dialogue(before: str, speech: str, after: str) -> bool:
    before = before.strip()
    after = after.strip()
    inner = speech.strip().strip("\u00ab").strip("\u00bb").strip()
    if not inner:
        return False

    if before.rstrip().endswith(":"):
        # После двоеточия одиночное строчное слово в кавычках внутри фразы («просто: «думы» людей...») - не реплика
        if len(inner.split()) == 1 and inner[0].islower() and not re.search(r"[!?\u2026]", inner) and re.match(r"^\s*[а-яё]", after):
            return False
        return True
    after_remark_early = bool(
        after and (
            re.match(r"^\s*,\s*[\u2014\u2013-]\s+", after)
            or (after[0] in (",", "\u2014", "\u2013", "-") and _SPEECH_VERB_RE.search(after[:80]))
            or (after[0] == "." and re.match(r"^\.\s+[а-яё]", after) and _SPEECH_VERB_RE.search(after[:80]))
        )
    )
    # Одиночное слово в кавычках без !/?/... и без ремарки после («думы», «Носорога», «Претор») - термин или название
    if not after_remark_early and len(inner.split()) == 1 and not re.search(r"[!?\u2026]", inner):
        return False
    # Название в кавычках, после которого авторская фраза продолжается (запятая без тире или строчная
    # буква) без глагола речи: «Дщерь Хель», «Грозовой вирм» и «Молот старки» были крупнейшими. Не реплика
    tail = after.lstrip()
    if (len(inner.split()) <= 4 and not re.search(r"[.!?…]", inner)
            and re.match(r"(,(?!\s*[-—–])|[а-яё])", tail)
            and not _SPEECH_VERB_RE.search(tail[:120])
            # «Да», кивнул он: ремарка-действие; но «и/а/но» после названия продолжают фразу автора
            # («глушилки» и устроили радиомолчание)
            and not (_ACTION_REMARK.match(tail.lstrip(", ")) and not re.match(r"(и|а|но|или)\s", tail))):
        return False
    after_remark = bool(after and after[0] in (",", ".", "—", "–", "-") and _SPEECH_VERB_RE.search(after[:120]))
    # Слово или название в кавычках посреди авторской фразы: «сказал ему даже один раз «вы»»,
    # «почитаешь «Сын отечества»». Это не реплика
    if not after_remark and len(inner.split()) <= 2 and not re.search(r"[.!?…,]", inner) \
            and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", before):
        return False
    # Название в конце фразы автора без двоеточия и без глагола речи: «Он прочёл «Войну и мир».»
    # Речь после слов автора в русской вёрстке идёт через двоеточие
    if (not after_remark and len(inner.split()) <= 4 and not re.search(r"[.!?…,]", inner)
            and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", before) and not _SPEECH_VERB_RE.search(before[-80:])
            and not re.search(r"[-—–:]\s*$", before)  # «…палубы под ногами. — «Ты выжил ради мести».»
            and not re.search(r"(я|ты|мы|вы|мне|тебе|мой|моя|наше|ваше|пора|надо)", inner, re.IGNORECASE)
            and not re.search(r"[А-ЯЁа-яёA-Za-z0-9]", after)):
        return False
    if bool(before and _SPEECH_VERB_RE.search(before)):
        return True
    if bool(after and after[0] in (",", ".", "\u2014", "\u2013", "-") and _SPEECH_VERB_RE.search(after[:120])):
        return True
    if re.search(r"[!?…]$", inner):
        return True
    if re.search(r"\b(я|ты|мы|вы|мне|тебе|мой|моя|наше|ваше|пора|надо)\b", inner, re.IGNORECASE):
        return True

    has_words_before = bool(re.search(r"[А-ЯЁа-яёA-Za-z0-9]", before))
    has_words_after = bool(re.search(r"[А-ЯЁа-яёA-Za-z0-9]", after))
    return not (has_words_before and has_words_after)


def _link_attribution_hints(segments: List[Dict]):
    for index, seg in enumerate(segments):
        if seg["type"] != "dialogue":
            continue

        # 1. Если предшествующий нарратор кончается на двоеточие — это сильнейший интродуктор!
        if index > 0 and segments[index - 1]["type"] == "narrator":
            prev = segments[index - 1]["text"].rstrip()
            if prev.endswith(":"):
                seg["attribution_hint"] = prev
                continue

        # 2. Если хинт ещё не задан, смотрим следующий сегмент
        if not seg.get("attribution_hint"):
            if index + 1 < len(segments) and segments[index + 1]["type"] == "narrator":
                nxt = segments[index + 1]["text"].strip()
                if nxt and nxt[0] in ("\u2014", "\u2013", "-", ","):
                    seg["attribution_hint"] = nxt


# Разделитель сцен в тексте: «* * *», «***», «# # #», «~~~», «⁂»
_SCENE_SEPARATOR = re.compile(r"^[\s*#~•⁂]*[*#~•⁂][\s*#~•⁂]*$")


def _cleanup_segments(segments: List[Dict]) -> List[Dict]:
    cleaned: List[Dict] = []

    for seg in segments:
        text = re.sub(r"\s+", " ", seg.get("text", "")).strip()
        # Разрыв сцены (пустая строка FB2 или «* * *») сохраняем одной отметкой: по нему длиннее пауза
        # и разметка ролей не переносит говорящих в новую сцену. Подряд идущие сливаются.
        sep = bool(text) and bool(_SCENE_SEPARATOR.match(text))  # и «заголовок» из одних звёздочек
        if seg.get("type") == "empty_line" or sep:
            if cleaned and cleaned[-1].get("type") not in ("empty_line", "chapter_title"):
                cleaned.append({"type": "empty_line", "text": "", "sep": sep or bool(seg.get("sep"))})
            elif cleaned and cleaned[-1].get("type") == "empty_line" and (sep or seg.get("sep")):
                cleaned[-1]["sep"] = True
            continue
        if not text:
            continue

        item = dict(seg)
        if item.get("type") == "narrator":
            # ремарка после реплики в кавычках: «Я здесь», — сказал он -> «сказал он»
            text = re.sub(r"^[,\s]*[—–-]\s+", "", text) or text
        item["text"] = text
        if item.get("attribution_hint"):
            cleaned_hint = re.sub(r"\s+", " ", item["attribution_hint"]).strip()
            item["attribution_hint"] = cleaned_hint or None

        if item["type"] == "narrator" and not re.search(r"[А-ЯЁа-яёA-Za-z0-9]", text):
            continue

        cleaned.append(item)

    return cleaned
