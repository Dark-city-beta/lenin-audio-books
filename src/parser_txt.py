"""
Парсер TXT файлов для Lenin Books.
Интеллектуальная сегментация художественного текста на реплики персонажей
и слова автора с поддержкой пунктуации прямой речи, многострочных реплик и хинтов.
"""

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
    r"нач(ал|ала|али)|продолж(ал|ала|али)|объяв(ил|ила|или)"
    r")\b",
    re.IGNORECASE,
)


def parse_txt(filepath: str) -> List[Dict]:
    # Кодировку определяем сами: книги часто приходят в windows-1251, KOI8-R, UTF-16
    from src.book_import import decode_text
    with open(filepath, "rb") as file:
        raw_text, _enc = decode_text(file.read())
    raw_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")

    paragraphs = _split_into_paragraphs(raw_text)
    segments: List[Dict] = []

    for para in paragraphs:
        p_type = para.get("type", "paragraph")
        p_text = para.get("text", "").strip()
        if not p_text:
            continue

        if p_type in ("chapter_title", "empty_line"):
            segments.append(para)
        else:
            segments.extend(_parse_paragraph(p_text))

    _link_attribution_hints(segments)
    return _cleanup_segments(segments)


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

    # 1. Диалог в кавычках-ёлочках «...»
    if "«" in text and "»" in text:
        return _parse_inline(text)

    # 2. Диалог с начальным тире
    if _starts_with_dash_dialogue(text):
        return _parse_dash_dialogue(text)

    # 3. Обычное повествование
    return [{"type": "narrator", "text": text, "attribution_hint": None}]


def _parse_dash_dialogue(text: str) -> List[Dict]:
    """
    Разбирает диалог с тире:
    — Реплика, — сказал автор. — Продолжение реплики.
    Поддерживает двоеточия перед тире прямой речи.
    """
    clean_speech = re.sub(r"^[-—–]\s*", "", text).strip()
    tokens = re.split(r"(?<=[.!?…,:])\s+[-—–]\s+", clean_speech)

    if len(tokens) == 1:
        return [{"type": "dialogue", "text": "- " + tokens[0].strip(), "attribution_hint": None}]

    segments = []
    for idx, tok in enumerate(tokens):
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
            segments.append({"type": "dialogue", "text": "- " + tok, "attribution_hint": hint})
        else:
            # Ремарка автора
            segments.append({"type": "narrator", "text": tok, "attribution_hint": None})

    return segments


def _parse_inline(text: str) -> List[Dict]:
    segments: List[Dict] = []
    pos = 0

    while pos < len(text):
        open_pos = text.find("\u00ab", pos)
        if open_pos == -1:
            remainder = text[pos:].strip()
            if remainder and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", remainder):
                segments.append({"type": "narrator", "text": remainder, "attribution_hint": None})
            break

        before = text[pos:open_pos].strip()
        if before and re.search(r"[А-ЯЁа-яёA-Za-z0-9]", before):
            segments.append({"type": "narrator", "text": before, "attribution_hint": None})

        close_pos = _find_closing_guillemet(text, open_pos)
        if close_pos == -1:
            quoted = text[open_pos:].strip()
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
                # Проверяем, есть ли внутри кавычек ремарка автора с глаголами речи через тире
                m_remark = re.match(
                    r"^(?P<first>.*?)(?:,\s*|\.\s*|!\s*|\?\s*)[-—–]\s+(?P<remark>.*?\S)\s+[-—–]\s+(?P<second>.*)$",
                    inner,
                    re.DOTALL
                )
                if m_remark and bool(_SPEECH_VERB_RE.search(m_remark.group("remark"))):
                    first_text = m_remark.group("first").strip()
                    remark_text = m_remark.group("remark").strip()
                    second_text = m_remark.group("second").strip()

                    segments.append({"type": "dialogue", "text": "«" + first_text + "»", "attribution_hint": remark_text})
                    segments.append({"type": "narrator", "text": remark_text, "attribution_hint": None})
                    segments.append({"type": "dialogue", "text": "«" + second_text + "»", "attribution_hint": remark_text})
                else:
                    seg = {"type": "dialogue", "text": quoted, "attribution_hint": None}
                    if before and before.rstrip().endswith(":"):
                        seg["attribution_hint"] = before
                    segments.append(seg)
            else:
                segments.append({"type": "narrator", "text": quoted, "attribution_hint": None})

        pos = close_pos + 1

    _link_attribution_hints(segments)
    return _cleanup_segments(segments)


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
        return True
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


def _cleanup_segments(segments: List[Dict]) -> List[Dict]:
    cleaned: List[Dict] = []

    for seg in segments:
        text = re.sub(r"\s+", " ", seg.get("text", "")).strip()
        if not text:
            continue

        item = dict(seg)
        item["text"] = text
        if item.get("attribution_hint"):
            cleaned_hint = re.sub(r"\s+", " ", item["attribution_hint"]).strip()
            item["attribution_hint"] = cleaned_hint or None

        if item["type"] == "narrator" and not re.search(r"[А-ЯЁа-яёA-Za-z0-9]", text):
            continue

        cleaned.append(item)

    return cleaned
