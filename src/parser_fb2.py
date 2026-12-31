"""
Парсер FB2 файлов для Lenin Audio Books 0.3.
FB2 — это XML-формат. Извлекаем текст, оглавление, метаданные книги и обложку.
"""
from lxml import etree
from typing import List, Dict, Optional
import os
import re
import base64
import io

try:
    from PIL import Image
except ImportError:
    Image = None

# Пространство имён FB2
FB2_NS = "http://www.gribuser.ru/xml/fictionbook/2.0"
NS = {"fb": FB2_NS}


def _parse_xml(filepath: str):
    """Читает FB2 с recover=True (спасает книги с битым XML)."""
    parser = etree.XMLParser(recover=True, huge_tree=True)
    return etree.parse(filepath, parser)


def parse_fb2(filepath: str) -> List[Dict]:
    """
    Парсит FB2 файл и возвращает сегменты, как парсер TXT:
    {"type": "chapter_title" | "narrator" | "dialogue" | "empty_line", "text": "...",
     "attribution_hint": ремарка к реплике, "italic": абзац целиком курсивом, "mind": мысленная речь}

    Абзац с прямой речью делится на реплику и слова автора («— Пошли, — сказала она. Она встала.»:
    «Пошли» читает персонаж, остальное рассказчик).
    """
    from src.parser_txt import _link_attribution_hints, _cleanup_segments, normalize_dashes
    from src.text_normalizer import unglue_titles

    tree = _parse_xml(filepath)
    root = tree.getroot()

    paragraphs = []

    bodies = root.findall(f".//{{{FB2_NS}}}body")

    for body in bodies:
        body_name = body.get("name", "")
        if body_name in ("notes", "footnotes"):
            continue
        _process_sections(body, paragraphs, {"mind_open": False})

    # Слипшиеся строки заголовков («ГЛАВА IIПОСОЛЬСТВО»): сомнительные правятся, только если точные склейки
    # есть по всей книге, поэтому все строки заголовков разом
    heads = [p for p in paragraphs if p.get("title_lines")]
    flat = unglue_titles([x for p in heads for x in p["title_lines"]])
    k = 0
    for p in heads:
        new = flat[k:k + len(p["title_lines"])]
        k += len(new)
        if new != p["title_lines"]:
            p["text"] = normalize_dashes(_join_title(new))
    for p in paragraphs:
        p.pop("title_lines", None)

    paragraphs = [p for p in paragraphs if p["text"].strip() or p["type"] == "empty_line"]
    _link_attribution_hints(paragraphs)
    out = _cleanup_segments(paragraphs)
    # В части книг пустая строка стоит после каждого абзаца: это вёрстка, а не разрывы сцен.
    # Тогда оставляем только явные разделители («* * *», подзаголовки)
    n_empty = sum(1 for p in out if p["type"] == "empty_line" and not p.get("sep"))
    n_paras = len({p.get("pid") for p in out if p["type"] != "empty_line"})
    if n_empty > max(5, 0.4 * n_paras):
        out = [p for p in out if p["type"] != "empty_line" or p.get("sep")]
    # Удаляем паразитные пустые строки (не явные разделители сцен), разорвавшие соседние реплики диалога
    cleaned_out = []
    for idx, seg in enumerate(out):
        if seg.get("type") == "empty_line" and not seg.get("sep"):
            next_t = out[idx + 1].get("type") if idx + 1 < len(out) else None
            if next_t == "dialogue" and cleaned_out:
                prev_seg = cleaned_out[-1]
                prev_pid = prev_seg.get("pid")
                prev_is_dlg = prev_seg.get("type") == "dialogue" or (
                    prev_pid is not None and any(
                        x.get("type") == "dialogue" and x.get("pid") == prev_pid for x in cleaned_out[-4:]
                    )
                )
                if prev_is_dlg:
                    continue
        cleaned_out.append(seg)
    out = cleaned_out

    # Многоабзацные курсивные блоки (>=3 подряд narrator-абзаца, как Пролог Аримана / сон Каллисты):
    # снимаем флаг italic, чтобы на 20-абзацный пролог не навешивался фильтр мыслей
    run_idxs = []
    for idx, seg in enumerate(out):
        if seg.get("italic") and seg.get("type") == "narrator":
            run_idxs.append(idx)
        else:
            if len(run_idxs) >= 3:
                for ri in run_idxs:
                    out[ri]["italic"] = False
                    out[ri]["italic_block"] = True
            run_idxs = []
    if len(run_idxs) >= 3:
        for ri in run_idxs:
            out[ri]["italic"] = False
            out[ri]["italic_block"] = True
    return out


def extract_fb2_sequences(filepath: str) -> List[str]:
    """Серии книги из <title-info><sequence name=...>."""
    try:
        root = _parse_xml(filepath).getroot()
        ti = root.find(f".//{{{FB2_NS}}}title-info")
        return [s.get("name", "").strip() for s in ti.findall(f"{{{FB2_NS}}}sequence") if s.get("name")] if ti is not None else []
    except Exception:
        return []


def extract_fb2_metadata(filepath: str) -> Dict[str, str]:
    """Извлекает название книги и автора из <description> FB2."""
    meta = {"title": "", "author": "Неизвестный автор", "sequences": extract_fb2_sequences(filepath)}
    try:
        tree = _parse_xml(filepath)
        root = tree.getroot()
        
        # Название
        book_title = root.find(f".//{{{FB2_NS}}}book-title")
        if book_title is not None and book_title.text:
            meta["title"] = book_title.text.strip()
            
        # Автор
        first_name = root.find(f".//{{{FB2_NS}}}author/{{{FB2_NS}}}first-name")
        last_name = root.find(f".//{{{FB2_NS}}}author/{{{FB2_NS}}}last-name")
        author_parts = []
        if first_name is not None and first_name.text:
            author_parts.append(first_name.text.strip())
        if last_name is not None and last_name.text:
            author_parts.append(last_name.text.strip())
            
        if author_parts:
            meta["author"] = " ".join(author_parts)
    except Exception as e:
        print(f"  [FB2 META] Ошибка чтения метаданных: {e}", flush=True)

    if not meta["title"]:
        meta["title"] = os.path.splitext(os.path.basename(filepath))[0]

    return meta


def extract_fb2_cover(filepath: str, output_image_path: str) -> Optional[str]:
    """
    Извлекает изображение обложки из FB2, конвертирует в валидный JPEG
    (макс 1000x1000 RGB) и сохраняет в output_image_path.
    """
    try:
        tree = _parse_xml(filepath)
        root = tree.getroot()

        # 1. Ищем id обложки в coverpage
        cover_id = None
        cover_image = root.find(f".//{{{FB2_NS}}}coverpage/{{{FB2_NS}}}image")
        if cover_image is not None:
            href = cover_image.get("{http://www.w3.org/1999/xlink}href", "")
            if href.startswith("#"):
                cover_id = href[1:]

        # 2. Ищем элемент <binary>
        binary_elem = None
        if cover_id:
            binary_elem = root.find(f".//{{{FB2_NS}}}binary[@id='{cover_id}']")

        if binary_elem is None:
            # Fallback: ищем любой binary с 'cover' в id
            for b in root.findall(f".//{{{FB2_NS}}}binary"):
                bid = b.get("id", "").lower()
                if "cover" in bid:
                    binary_elem = b
                    break

        if binary_elem is None or not binary_elem.text:
            return None

        # 3. Декодируем base64
        raw_b64 = re.sub(r"\s+", "", binary_elem.text)
        img_bytes = base64.b64decode(raw_b64)

        if Image:
            # Валидация и нормализация через Pillow
            img = Image.open(io.BytesIO(img_bytes))
            if img.mode != "RGB":
                img = img.convert("RGB")
            # Ограничиваем размер до 1000x1000
            img.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
            os.makedirs(os.path.dirname(output_image_path) or ".", exist_ok=True)
            img.save(output_image_path, format="JPEG", quality=90)
        else:
            with open(output_image_path, "wb") as f:
                f.write(img_bytes)

        print(f"  [FB2 COVER] Обложка успешно извлечена: {output_image_path}", flush=True)
        return output_image_path
    except Exception as e:
        print(f"  [FB2 COVER] Предупреждение: не удалось извлечь обложку: {e}", flush=True)
        return None


def _join_title(lines: list) -> str:
    """Строки заголовка («Джон Френч» / «Ариман: Рука Праха») через точку, а не слитно."""
    text = ""
    for line in (x for x in lines if x):
        text += (" " if not text or text[-1] in ".!?…:" else ". ") + line if text else line
    return text


_NOTE_BODY_RE = re.compile(r"^\s*(?:[\[(\{]?\d{1,4}[\])\}]?|[*†‡]+)\s*$")


def _extract_xml_text(element) -> str:
    """Извлекает текст узла FB2, безопасно удаляя теги сносок <a type="note"> и <sup>1</sup>.
    Не съедает примыкающее слово («Агхору[3]» -> «Агхору») и вставляет пробел,
    если сноска разделяла знак препинания и следующее слово («Терры.[1]Вероятно» -> «Терры. Вероятно»)."""
    parts = []
    if element.text:
        parts.append(element.text)
    for child in element:
        tag = child.tag.split("}", 1)[1].lower() if isinstance(child.tag, str) and "}" in child.tag else str(child.tag).lower()
        is_note = (tag == "a" and (child.get("type") or "").lower() == "note")
        if not is_note and tag == "sup":
            sup_t = "".join(child.itertext())
            if _NOTE_BODY_RE.match(sup_t):
                is_note = True
        if is_note:
            tail = child.tail or ""
            prev_ch = "".join(parts)[-1:] if parts else ""
            next_ch = tail[:1]
            if not next_ch:
                nxt = child.getnext()
                if nxt is not None:
                    next_ch = "".join(nxt.itertext()).lstrip()[:1]
            if prev_ch in ".,!?;:" and next_ch and next_ch.isalpha():
                parts.append(" ")
            if tail:
                parts.append(tail)
        else:
            parts.append(_extract_xml_text(child))
            if child.tail:
                parts.append(child.tail)
    return "".join(parts)


def _get_all_text(element) -> str:
    return _clean_text(_extract_xml_text(element))


def _italic_share(p) -> float:
    """Доля текста абзаца внутри <emphasis> (курсив)."""
    total = len(re.sub(r"\s+", "", "".join(p.itertext())))
    if not total:
        return 0.0
    em = sum(len(re.sub(r"\s+", "", "".join(e.itertext())))
             for e in p.iter(f"{{{FB2_NS}}}emphasis") if not any(a.tag == f"{{{FB2_NS}}}emphasis" for a in e.iterancestors()))
    return min(1.0, em / total)


_SERVICE_SEC_RE = re.compile(
    r"^\s*(?:действующие\s+лица|список\s+персонажей|персонажи|глоссарий|словарь|об\s+авторе|о\s+переводчике)\b",
    re.IGNORECASE,
)


def _process_sections(element, paragraphs: list, st: dict):
    from src.parser_txt import segment_paragraph, normalize_dashes
    in_service = bool(st.get("in_service", False))
    seen_cite_in_service = False
    for child in element:
        tag = child.tag
        if not isinstance(tag, str):
            continue
        if tag.startswith("{"):
            tag = tag.split("}")[1]

        if tag == "section":
            sub_st = {"mind_open": st.get("mind_open", False), "in_service": False}
            _process_sections(child, paragraphs, sub_st)
            st["mind_open"] = sub_st.get("mind_open", False)
        elif tag == "title":
            lines = [x for x in (_get_all_text(p) for p in child if isinstance(p.tag, str) and p.tag.endswith("}p")) if x]
            text = _join_title(lines) or _get_all_text(child)
            if text:
                head = {"type": "chapter_title", "text": normalize_dashes(text)}
                if lines:
                    head["title_lines"] = lines  # для unglue_titles в parse_fb2, потом убирается
                paragraphs.append(head)
                in_service = bool(_SERVICE_SEC_RE.search(text))
                seen_cite_in_service = False
            st["mind_open"] = False
        elif tag == "p":
            text = _get_all_text(child)
            if text:
                # Внутри секции «Действующие лица» после <cite> или списка может начаться скрытый Пролог (длинный абзац)
                if in_service and (seen_cite_in_service or len(text) > 180) and not re.match(r"^[А-ЯЁ][^\u2014\u2013-]{1,50}\s+[\u2014\u2013-]\s+", text):
                    in_service = False
                if in_service:
                    paragraphs.append({"type": "narrator", "text": normalize_dashes(text), "attribution_hint": None})
                else:
                    segs, st["mind_open"] = segment_paragraph(text, st["mind_open"])
                    if _italic_share(child) >= 0.9:
                        for s in segs:
                            s["italic"] = True
                    paragraphs.extend(segs)
        elif tag == "empty-line":
            paragraphs.append({"type": "empty_line", "text": ""})
        elif tag == "subtitle":
            # Подзаголовок внутри главы («Два года спустя…», «* * *») начинает новую сцену; текст читает рассказчик
            text = _get_all_text(child)
            paragraphs.append({"type": "empty_line", "text": "", "sep": True})
            if re.search(r"[А-ЯЁа-яёA-Za-z0-9]", text):
                paragraphs.append({"type": "narrator", "text": normalize_dashes(text)})
                paragraphs.append({"type": "empty_line", "text": "", "sep": True})
            st["mind_open"] = False
        elif tag == "poem":
            poem_lines = []
            for stanza in child.findall(f".//{{{FB2_NS}}}stanza"):
                for v in stanza.findall(f".//{{{FB2_NS}}}v"):
                    text = _get_all_text(v)
                    if text:
                        poem_lines.append(text)
            if poem_lines:
                paragraphs.append({"type": "narrator", "text": normalize_dashes("\n".join(poem_lines))})
        elif tag in ("epigraph", "cite"):
            if tag == "cite" and in_service:
                seen_cite_in_service = True
            # Эпиграф и цитата читает рассказчик, даже если там кавычки
            for p in child.findall(f".//{{{FB2_NS}}}p"):
                text = _get_all_text(p)
                if text:
                    paragraphs.append({"type": "narrator", "text": normalize_dashes(text)})


_FB2_HYPH_PREFIXES = {
    "по", "из", "во", "кое", "пол", "полу", "экс", "вице", "пси", "вокс", "кин", "био", "ауг",
    "нео", "суб", "авто", "фото", "гипер", "мега", "микро", "макро", "ультра", "анти", "контр",
    "квази", "псевдо", "архи", "обер", "эко", "веб", "топ", "пресс", "блок", "мини", "макси",
    "спец", "гос", "воен", "глав", "зам", "нач", "штаб", "астро", "техно", "магно", "пиро",
    "крио", "термо", "электро", "гидро", "аэро", "космо", "нейро", "хроно", "гено", "ксено",
    "варп", "грав", "лаз", "болт", "мелт", "плазм", "турбо", "мульти", "поли", "моно", "люмен",
    "темно", "тёмно", "светло", "ярко", "бледно", "сине", "красно", "черно", "чёрно", "бело",
    "серо", "зелено", "желто", "жёлто", "юго", "северо", "восточно", "западно", "все", "само",
}
_FB2_HYPH_SUFFIXES = {"то", "либо", "нибудь", "таки", "ка", "де", "с"}
_FB2_BROKEN_ENDINGS = {
    "ста", "стов", "сту", "стом", "сте", "сты", "ном", "ной", "ным", "ных", "ную", "ное",
    "ные", "ный", "ная", "ого", "его", "ому", "ему", "ами", "ями", "ах", "ях", "хору", "хора",
}
_FB2_HYPH_RE = re.compile(r"\b([А-ЯЁа-яё]{2,})-([а-яё]{2,})\b")
_FB2_SPLIT_END_RE = re.compile(
    r"\b(примарх|легионер|командир|император|капитан|библиарий|сержант|астартес)\s+([ауеы])\b"
    r"(?![,\s]+(?:не|он|она|они|мы|вы|я|ты|это|вот|тут|там|потом|затем))",
    re.IGNORECASE,
)
_fb2_morph = []


def _fix_ocr_breaks(text: str) -> str:
    """Склеивает мягкие переносы, разорванные дефисом слова («культи-ста») и оторванное окончание («примарх а»)."""
    if not text:
        return text
    text = text.replace("\u00ad", "")
    if "-" in text:
        if not _fb2_morph:
            try:
                import pymorphy3
                _fb2_morph.append(pymorphy3.MorphAnalyzer())
            except Exception:
                _fb2_morph.append(None)
        morph = _fb2_morph[0]
        if morph is not None:
            def _join_hyph(m):
                l, r = m.group(1), m.group(2)
                ll, rl = l.lower(), r.lower()
                if ll in _FB2_HYPH_PREFIXES or rl in _FB2_HYPH_SUFFIXES:
                    return m.group(0)
                joined = l + r
                if (rl in _FB2_BROKEN_ENDINGS and len(ll) >= 3 and ll not in _FB2_HYPH_PREFIXES) or (
                    not morph.word_is_known(ll) and morph.word_is_known(joined.lower()) and (not morph.word_is_known(rl) or len(rl) <= 3)
                ):
                    return joined
                return m.group(0)
            text = _FB2_HYPH_RE.sub(_join_hyph, text)
    text = _FB2_SPLIT_END_RE.sub(r"\1\2", text)
    return text


_EXTRA_HYPH_SAFE = {
    "не", "бог", "мир", "генно", "железо", "шай", "дежа", "ба", "вокс", "варп", "пси",
    "инфо", "энерго", "броне", "техно", "кибер", "грави", "плазмо", "мельта", "лаз",
    "серво", "аугмет", "астро", "ксено", "гено", "ультра", "сверх", "контр", "псевдо",
    "квази", "транс", "суб", "мега", "макро", "микро", "авто", "мото", "фото", "авиа",
    "аэро", "гидро", "эко", "экс", "вице", "эль", "аль", "он", "так",
}
_FB2_HYPH_PREFIXES.update(_EXTRA_HYPH_SAFE)

_TEXT_NOTE_NOSPACE_RE = re.compile(r"([.,!?;:])[\[(\{]\d{1,3}[\])\}](?=[А-Яа-яЁёA-Za-z])")
_TEXT_NOTE_TIGHT_RE = re.compile(r"(?<=[А-Яа-яЁёA-Za-z.,!?;:])[\[(\{]\d{1,3}[\])\}]")
_PRIM_PER_RE = re.compile(r"\s*[\[(]\s*прим\.?\s*пер(?:ев)?\.?\s*[\])]", re.IGNORECASE)
_VOX_PLUS_FRAME_RE = re.compile(r"(?:^|\s)\+{3,}\s*|\s*\+{3,}(?:$|\s)")
# Склейка после удаления сноски на стыке тегов: «Терры.Вероятно», «Ормузда,и» (не трогает 004.M31, 3.14, т.е., URL)
_PUNCT_GLUE_RE = re.compile(r"(?<!\.)([А-Яа-яЁё]{2,}[.,!?;:])([А-Яа-яЁё])")


def _clean_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\u00a0", " ")
    text = _TEXT_NOTE_NOSPACE_RE.sub(r"\1 ", text)
    text = _TEXT_NOTE_TIGHT_RE.sub("", text)
    text = _PRIM_PER_RE.sub("", text)
    # Рамки вокс/астропатических передач «+++ текст +++»: убираем только плюсы, текст оставляем
    if "+++" in text:
        text = _VOX_PLUS_FRAME_RE.sub(" ", text)
    text = _PUNCT_GLUE_RE.sub(r"\1 \2", text)
    text = re.sub(r'\s+', ' ', text)
    return _fix_ocr_breaks(text.strip())
