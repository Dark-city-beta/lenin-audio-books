#!/usr/bin/env python3
"""Потоковый read-only аудит и майнинг корпуса книг Warhammer 40k.

Поддерживает форматы: .fb2, .fb2.zip, .epub, .txt, .rtf, .docx, .zip (и инвентаризирует .pdf/.cbr).
Исходные файлы НИКОГДА не изменяются (строго read-only).

Использование:
    python tools/mine_wh40k_corpus.py "<путь_к_папке_Книги>" "<папка_вывода>"
"""
import argparse
import collections
import html
import io
import json
import os
import re
import sys
import time
import zipfile
from typing import Dict, Iterable, List, Optional, Tuple

from lxml import etree
from lxml import html as lxml_html
import pymorphy3
from rapidfuzz.distance import Levenshtein


# --- Регулярные выражения ---
RE_BINARY_TAG = re.compile(rb"<binary\b[^>]*>.*?</binary>", re.S | re.I)
RE_XML_ENC = re.compile(rb"encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]", re.I)
RE_HTML_ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]{1,12});")

RE_CYR_TOKEN = re.compile(r"[А-Яа-яЁё]+(?:[-'\u2019`][А-Яа-яЁё]+)*")
RE_APOS_WORD = re.compile(r"\b[А-Яа-яЁё]+['\u2019`][А-Яа-яЁё]+(?:[-'\u2019`][А-Яа-яЁё]+)*\b")
RE_HYPHEN_WORD = re.compile(r"\b[А-Яа-яЁё]{2,}-[А-Яа-яЁё]{2,}(?:-[А-Яа-яЁё]+)*\b")
RE_HOMOGLYPH = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё])"
    r"(?:[А-Яа-яЁё]+[A-Za-z][А-Яа-яЁёA-Za-z]*|[A-Za-z][А-Яа-яЁё][А-Яа-яЁёA-Za-z]*)"
    r"(?![A-Za-zА-Яа-яЁё])"
)
RE_LATIN_PHRASE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё])"
    r"(?:[A-Za-z]{2,}(?:\.[ \t]?[IVXLCDM0-9]+)?(?:\s+[A-Za-z]{2,}(?:\.[ \t]?[IVXLCDM0-9]+)?){0,4})"
    r"(?![A-Za-zА-Яа-яЁё])"
)
RE_BINARY_CANT = re.compile(r"(?<![0-9])[01]{8,}(?![0-9])")

# Римские цифры и техно-индексы в контексте
RE_ROMAN_CTX = re.compile(
    r"(?:(?:[А-Яа-яЁё]{2,18}\s+)?\b(?:M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3}))\b(?:\s+[А-Яа-яЁё]{2,18})?)"
)
RE_ROMAN_STRICT = re.compile(
    r"\b(?:Глава|Часть|Книга|Том|Акт|Mk\.?|Марк|Легион|Легиона|Легиону|Легионом|Легионе|Рота|Роты|Роте|Роту)\s+[IVXLCDM]{1,7}\b"
    r"|\b[IVXLCDM]{2,7}\s+(?:легион[а-яё]*|рот[а-яё]*|флот[а-яё]*|корпус[а-яё]*|полк[а-яё]*|экспедиц[а-яё]*|орден[а-яё]*|крестов[а-яё]*|век[а-яё]*|тысячелет[а-яё]*|когорт[а-яё]*|братств[а-яё]*)\b"
    r"|\bMk\.?\s*[IVXLCDM0-9]{1,5}\b",
    re.I,
)
RE_IMP_DATE = re.compile(r"\b\d{1,3}\.?[MМ]\d{2}\b|\b[MМ]\d{2}\b")
RE_TECH_CODE = re.compile(r"\b\d+-\d+-[А-Яа-яЁёA-Za-z0-9]+\b|\b[А-ЯЁ]{2,5}-\d{1,4}\b")
RE_UNITS = re.compile(r"(?:[+-]?\d+(?:[.,]\d+)?\s*(?:G|g|км/ч|м/с|мм|см|км|кг|°C|°С|МГц|ГГц|кВт|МВт)\b)")
RE_ABBR_RU = re.compile(r"(?<![А-Яа-яЁё])[А-ЯЁ]{2,6}(?![А-Яа-яЁё])")

# Дефекты сносок и OCR
RE_NOTE_TIGHT = re.compile(r"[А-Яа-яЁё][\[(\{]\d{1,3}[\])\}]")
RE_NOTE_NOSPACE = re.compile(r"[.,!?;:][\[(\{]\d{1,3}[\])\}][А-Яа-яЁёA-Za-z]")
RE_PRIM_PER = re.compile(r"[\[(]\s*прим\.?\s*пер(?:ев)?\.?\s*[\])]", re.I)
RE_STAR_NOTE = re.compile(r"[А-Яа-яЁё]\*(?!\s*\*)")
RE_PAGE_NUM = re.compile(r"^\s*[-–\u2014]?\s*\d{1,4}\s*[-–\u2014]?\s*$")
RE_REDACTED = re.compile(r"\[(?:УДАЛЕНО|ДАННЫЕ\s+ПОВРЕЖДЕНЫ|ЗАСЕКРЕЧЕНО|ВЫРЕЗАНО|ЦЕНЗУРА)[^\]]*\]|█{2,}|\+{3,}", re.I)
RE_CAPS_PHRASE = re.compile(r"(?<![А-Яа-яЁё])[А-ЯЁ]{4,}(?:\s+[А-ЯЁ]{2,}){1,6}(?![А-Яа-яЁё])")
RE_CAPS_LONG = re.compile(r"(?<![А-Яа-яЁё])[А-ЯЁ]{6,}(?![А-Яа-яЁё])")
RE_STUTTER = re.compile(r"\b([А-Яа-яЁё])-\1[а-яё]{2,}\b", re.I)
RE_STRETCH = re.compile(r"\b[А-Яа-яЁё]*([аеёиоуыэюя])\1{3,}[а-яё]*\b", re.I)
RE_SPLIT_ENDING = re.compile(r"\b([А-Яа-яЁё]{4,})\s+([аеёийуыюя])\b(?![-'\u2019])")
RE_SCENE_SEP = re.compile(r"^\s*(?:\*\s*\*\s*\*|[*~#=_-]{3,})\s*$")
RE_TELEPATHY_PLUS = re.compile(r"(?:^|\s)\+[^+\n]{3,300}\+")
RE_STAR_THOUGHT = re.compile(r"(?<!\*)\*[А-Яа-яЁё][^*\n]{4,240}\*(?!\*)")
RE_DASH_LINE = re.compile(r"^\s*([-–\u2014]|--)\s+\S")

# Заглавная в середине предложения (не после конца предложения и не после открывающей речи)
RE_MID_CAP = re.compile(
    r"(?<=[а-яё,;)])\s+([А-ЯЁ][а-яё]+(?:[-'\u2019`][А-Яа-яЁё]+)*)"
)

WH_HYPHEN_PREFIXES = (
    "вокс-", "пси-", "кин-", "люмен-", "астро-", "экзо-", "грави-", "плазмо-",
    "магно-", "техно-", "бинар-", "серво-", "мельта-", "болтер-", "лаз-", "варп-",
    "когит-", "аугмет-", "броне-", "инфо-", "хроно-", "крио-", "пиро-", "био-",
    "нейро-", "энерго-", "сило-", "ксено-", "гено-", "архео-", "прото-", "термо-",
    "электро-", "радио-", "мио-", "дерма-", "аэро-", "орбито-", "анти-", "ультра-",
    "сверх-", "полу-", "контр-", "квази-", "псевдо-", "транс-", "суб-", "мега-",
)

SPECIAL_SECTION_RE = {
    "cast_list": re.compile(r"^\s*(?:действующие\s+лица|список\s+персонажей|персонажи|герои|драматис\s+персон[ае])\b", re.I),
    "glossary": re.compile(r"^\s*(?:глоссарий|словарь|термины|терминология)\b", re.I),
    "notes": re.compile(r"^\s*(?:примечания|сноски|комментарии)\b", re.I),
    "afterword": re.compile(r"^\s*(?:послесловие|от\s+автора|благодарности|слово\s+автора)\b", re.I),
    "about_author": re.compile(r"^\s*(?:об\s+авторе|о\s+переводчике)\b", re.I),
}

# Базовые окончания для схлопывания падежей одного и того же OOV-слова
RU_ENDINGS = (
    "ами", "ями", "ыми", "ими", "ого", "его", "ому", "ему", "иям", "иях", "ией",
    "ов", "ев", "ам", "ям", "ах", "ях", "ом", "ем", "ём", "ой", "ей", "ую", "юю",
    "ый", "ий", "ое", "ее", "ая", "яя", "ые", "ие", "ых", "их", "ым", "им", "ии",
    "ий", "ия", "ию", "ие", "а", "я", "у", "ю", "е", "и", "ы", "о", "ь",
)

# Известные канонические конфликты WH40k, где редакционное расстояние велико (например Хорус / Гор)
KNOWN_CANON_SEEDS = [
    ("хорус", "гор"),
    ("жиллиман", "гиллиман", "гуллиман", "рубиллиман"),
    ("тзинч", "цинтч", "тзинтч", "дзинч"),
    ("лендрейдер", "лэндрейдер", "ленд-рейдер", "лэнд-рейдер"),
    ("сангвиний", "сангвиниус"),
    ("абаддон", "абадон"),
    ("эйзенхорн", "эйзенгорн"),
    ("фенрис", "фэнрис"),
    ("астартес", "астартэс"),
    ("тизка", "тиска"),
    ("пирриды", "пириды", "пиррид", "пирид"),
    ("психнойен", "психоноен", "психнойэн"),
    ("ультизарна", "ултизарна"),
    ("хорн", "кхорн"),
    ("малкадор", "малькадор"),
    ("дорн", "дорн"),
    ("лоргар", "лоргер"),
    ("мортарион", "мортарьон"),
    ("пертурабо", "пертураб"),
    ("конрад", "конрад"),
    ("керз", "кёрз", "кюрз", "курз"),
    ("вулкан", "вулькан"),
    ("феррус", "фэррус"),
    ("альфарий", "альфариус"),
    ("омегон", "омегон"),
    ("джагатай", "ягатай"),
    ("коракс", "коракс"),
    ("леман", "лиман", "леманн"),
    ("русс", "рус"),
    ("ариман", "ахриман"),
    ("калибан", "калибан"),
    ("просперо", "просперо"),
    ("кадия", "кадиа"),
    ("инквизиция", "инквизиция"),
    ("терра", "тэрра"),
    ("варп", "варп"),
    ("эльдар", "элдар", "аэльдари", "эльдары"),
    ("тиранид", "тираниид"),
    ("некрон", "некрон"),
    ("орки", "орк"),
    ("механикус", "механикум"),
    ("экклезиархия", "эклезиархия"),
    ("комиссар", "комисар"),
    ("примарх", "примарх"),
    ("болтер", "болтэр"),
    ("дредноут", "дрэдноут"),
    ("империум", "империя"),
    ("астрономикон", "астрономикан"),
    ("омниссия", "омнисия", "омниссиа"),
    ("вокс", "вокс"),
    ("люмен", "лумен"),
    ("псайкер", "псайкэр", "псикер"),
    ("апотекарий", "апотекариус"),
    ("библиарий", "библиариус", "либрариус"),
    ("капеллан", "капелан"),
    ("технодесантник", "техмарин"),
    ("кустодий", "кустодес", "кустодиан"),
    ("ультрамарин", "ультрадесантник"),
    ("сестры", "сёстры"),
    ("ересь", "ересь"),
    ("криг", "крига"),
    ("катачан", "катачан"),
    ("таллиарн", "талларн"),
    ("вальхалла", "валхалла", "вальхала"),
    ("танит", "танит"),
    ("гаунт", "гонт"),
    ("каин", "каин"),
    ("юрген", "юрген"),
    ("инквизитор", "инквизитор"),
    ("экстерминатус", "экстэрминатус"),
    ("еретик", "еретик"),
    ("хаос", "хаос"),
    ("слаанеш", "сланеш", "слаанешь"),
    ("нургл", "нургль", "нёргл"),
    ("ктан", "к'тан", "к’тан"),
    ("тау", "т'ау", "т’ау"),
    ("шова", "о'шова", "о’шова"),
]


def _localname(tag) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _detect_and_decode(raw: bytes) -> Tuple[str, str]:
    """Определяет кодировку байтов и возвращает (text, encoding_name)."""
    enc_hint = None
    m = RE_XML_ENC.search(raw[:512])
    if m:
        enc_hint = m.group(1).decode("ascii", "ignore").lower()
    candidates = []
    if enc_hint:
        candidates.append(enc_hint)
    candidates.extend(["utf-8-sig", "utf-8", "windows-1251", "cp866", "koi8-r", "latin1"])
    seen = set()
    for enc in candidates:
        if enc in seen:
            continue
        seen.add(enc)
        try:
            txt = raw.decode(enc)
            # Проверка, что cp1251 не декодирован как latin1 и есть кириллица или валидный UTF
            if enc == "utf-8-sig":
                return txt, "utf-8"
            return txt, enc
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _strip_rtf(raw_text: str) -> List[str]:
    """Лёгкий потоковый стриппер RTF без внешних зависимостей."""
    text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1251", "replace"), raw_text)
    text = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) & 0xFFFF), text)
    text = re.sub(r"\\par\b", "\n", text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = text.replace("{", "").replace("}", "")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _extract_fb2_from_bytes(raw: bytes) -> Dict:
    """Парсит FB2 байты, вырезая <binary> для экономии RAM и скорости."""
    raw_nobin = RE_BINARY_TAG.sub(b"", raw)
    txt, enc = _detect_and_decode(raw_nobin)
    entities = collections.Counter(RE_HTML_ENTITY.findall(txt))
    broken_xml = False
    root = None
    try:
        root = etree.fromstring(raw_nobin)
    except Exception:
        broken_xml = True
        try:
            parser = etree.XMLParser(recover=True, huge_tree=True)
            root = etree.fromstring(raw_nobin, parser=parser)
        except Exception:
            root = None

    paragraphs: List[str] = []
    meta = {
        "encoding": enc,
        "broken_xml": broken_xml,
        "entities": entities,
        "emphasis_short": 0,
        "emphasis_full_para": 0,
        "emphasis_multi_block": 0,
        "note_tags": 0,
        "sup_tags": 0,
        "multiline_titles": 0,
        "subtitles": 0,
        "epigraphs": 0,
        "cites": 0,
        "poems": 0,
        "empty_line_in_dialogue": 0,
        "special_sections": collections.Counter(),
        "hidden_prologue_in_cast": 0,
    }
    if root is None:
        # Фолбек: вытащить текст regex-ом
        clean = html.unescape(re.sub(r"<[^>]+>", "\n", txt))
        paragraphs = [ln.strip() for ln in clean.splitlines() if ln.strip()]
        return {"paragraphs": paragraphs, "meta": meta, "raw_text_lines": paragraphs}

    bodies = [el for el in root if _localname(el.tag) == "body"]
    # Игнорируем body name="notes" при основном текстовом анализе, но считаем его
    main_bodies = []
    for b in bodies:
        bname = (b.get("name") or "").lower()
        if "note" in bname:
            meta["special_sections"]["notes"] += 1
        else:
            main_bodies.append(b)
    if not main_bodies:
        main_bodies = bodies

    def _walk_section(sec, in_cast: bool = False):
        nonlocal meta
        sec_title = ""
        consec_emph_paras = 0
        prev_was_dash = False
        pending_empty = False
        in_cast_here = in_cast
        seen_cite_in_cast = False

        for ch in sec:
            ln = _localname(ch.tag)
            if ln == "title":
                ps = ["".join(p.itertext()).strip() for p in ch if _localname(p.tag) == "p"]
                ps = [x for x in ps if x]
                if len(ps) >= 2:
                    meta["multiline_titles"] += 1
                sec_title = " / ".join(ps) if ps else "".join(ch.itertext()).strip()
                if sec_title:
                    paragraphs.append(sec_title)
                    for sk, sre in SPECIAL_SECTION_RE.items():
                        if sre.search(sec_title):
                            meta["special_sections"][sk] += 1
                            if sk == "cast_list":
                                in_cast_here = True
            elif ln == "subtitle":
                meta["subtitles"] += 1
                t = "".join(ch.itertext()).strip()
                if t:
                    paragraphs.append(t)
            elif ln == "epigraph":
                meta["epigraphs"] += 1
                for sub in ch.iter():
                    if _localname(sub.tag) == "p":
                        t = "".join(sub.itertext()).strip()
                        if t:
                            paragraphs.append(t)
            elif ln == "cite":
                meta["cites"] += 1
                if in_cast_here:
                    seen_cite_in_cast = True
                for sub in ch.iter():
                    if _localname(sub.tag) == "p":
                        t = "".join(sub.itertext()).strip()
                        if t:
                            paragraphs.append(t)
            elif ln == "poem":
                meta["poems"] += 1
                for sub in ch.iter():
                    if _localname(sub.tag) == "v":
                        t = "".join(sub.itertext()).strip()
                        if t:
                            paragraphs.append(t)
            elif ln == "empty-line":
                if prev_was_dash:
                    pending_empty = True
            elif ln == "p":
                # Считаем <a type="note">, <sup>, <emphasis>
                for sub in ch.iter():
                    sln = _localname(sub.tag)
                    if sln == "a" and (sub.get("type") or "").lower() == "note":
                        meta["note_tags"] += 1
                    elif sln == "sup":
                        meta["sup_tags"] += 1
                full_t = "".join(ch.itertext()).strip()
                if not full_t:
                    continue
                if in_cast_here and seen_cite_in_cast and len(full_t) > 180:
                    meta["hidden_prologue_in_cast"] += 1
                    in_cast_here = False
                # Анализ emphasis
                emphs = [sub for sub in ch.iter() if _localname(sub.tag) == "emphasis"]
                if emphs:
                    emph_text = "".join("".join(e.itertext()) for e in emphs).strip()
                    if len(emph_text) >= 0.85 * len(full_t) and len(full_t) >= 15:
                        meta["emphasis_full_para"] += 1
                        consec_emph_paras += 1
                        if consec_emph_paras == 3:
                            meta["emphasis_multi_block"] += 1
                    else:
                        if consec_emph_paras > 0:
                            consec_emph_paras = 0
                        for e in emphs:
                            et = "".join(e.itertext()).strip()
                            if et and len(et.split()) <= 4:
                                meta["emphasis_short"] += 1
                else:
                    consec_emph_paras = 0

                is_dash = bool(RE_DASH_LINE.match(full_t))
                if pending_empty and is_dash:
                    meta["empty_line_in_dialogue"] += 1
                pending_empty = False
                prev_was_dash = is_dash
                paragraphs.append(full_t)
            elif ln == "section":
                _walk_section(ch, in_cast=in_cast_here)

    for b in main_bodies:
        _walk_section(b, in_cast=False)

    return {"paragraphs": paragraphs, "meta": meta, "raw_text_lines": paragraphs}


def _extract_epub_from_bytes(raw: bytes) -> Dict:
    meta = {
        "encoding": "utf-8",
        "broken_xml": False,
        "entities": collections.Counter(),
        "emphasis_short": 0,
        "emphasis_full_para": 0,
        "emphasis_multi_block": 0,
        "note_tags": 0,
        "sup_tags": 0,
        "multiline_titles": 0,
        "subtitles": 0,
        "epigraphs": 0,
        "cites": 0,
        "poems": 0,
        "empty_line_in_dialogue": 0,
        "special_sections": collections.Counter(),
        "hidden_prologue_in_cast": 0,
    }
    paragraphs: List[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            html_names = [
                n for n in zf.namelist()
                if n.lower().endswith((".xhtml", ".html", ".htm"))
                and not n.startswith("__MACOSX/")
            ]
            html_names.sort()
            for name in html_names:
                try:
                    data = zf.read(name)
                except Exception:
                    meta["broken_xml"] = True
                    continue
                txt, enc = _detect_and_decode(data)
                meta["encoding"] = enc
                meta["entities"].update(RE_HTML_ENTITY.findall(txt))
                try:
                    doc = lxml_html.fromstring(txt)
                except Exception:
                    meta["broken_xml"] = True
                    continue
                consec_emph = 0
                for el in doc.iter():
                    ln = _localname(el.tag)
                    if ln in ("h1", "h2", "h3"):
                        t = " ".join("".join(el.itertext()).split())
                        if t:
                            paragraphs.append(t)
                            for sk, sre in SPECIAL_SECTION_RE.items():
                                if sre.search(t):
                                    meta["special_sections"][sk] += 1
                    elif ln == "sup":
                        meta["sup_tags"] += 1
                    elif ln == "p":
                        full_t = " ".join("".join(el.itertext()).split())
                        if not full_t:
                            continue
                        emphs = [sub for sub in el.iter() if _localname(sub.tag) in ("i", "em")]
                        if emphs:
                            et = "".join("".join(e.itertext()) for e in emphs).strip()
                            if len(et) >= 0.85 * len(full_t) and len(full_t) >= 15:
                                meta["emphasis_full_para"] += 1
                                consec_emph += 1
                                if consec_emph == 3:
                                    meta["emphasis_multi_block"] += 1
                            else:
                                consec_emph = 0
                                for e in emphs:
                                    st = "".join(e.itertext()).strip()
                                    if st and len(st.split()) <= 4:
                                        meta["emphasis_short"] += 1
                        else:
                            consec_emph = 0
                        paragraphs.append(full_t)
    except Exception:
        meta["broken_xml"] = True
    return {"paragraphs": paragraphs, "meta": meta, "raw_text_lines": paragraphs}


def _extract_docx_from_bytes(raw: bytes) -> Dict:
    meta = {
        "encoding": "utf-8",
        "broken_xml": False,
        "entities": collections.Counter(),
        "emphasis_short": 0,
        "emphasis_full_para": 0,
        "emphasis_multi_block": 0,
        "note_tags": 0,
        "sup_tags": 0,
        "multiline_titles": 0,
        "subtitles": 0,
        "epigraphs": 0,
        "cites": 0,
        "poems": 0,
        "empty_line_in_dialogue": 0,
        "special_sections": collections.Counter(),
        "hidden_prologue_in_cast": 0,
    }
    paragraphs: List[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            xml_bytes = zf.read("word/document.xml")
            root = etree.fromstring(xml_bytes)
            for p in root.iter():
                if _localname(p.tag) == "p":
                    t = "".join(p.itertext()).strip()
                    if t:
                        paragraphs.append(t)
    except Exception:
        meta["broken_xml"] = True
    return {"paragraphs": paragraphs, "meta": meta, "raw_text_lines": paragraphs}


def _extract_txt_from_bytes(raw: bytes, is_rtf: bool = False) -> Dict:
    txt, enc = _detect_and_decode(raw)
    entities = collections.Counter(RE_HTML_ENTITY.findall(txt))
    raw_lines = _strip_rtf(txt) if is_rtf else txt.splitlines()
    paragraphs = [ln.strip() for ln in raw_lines if ln.strip()]
    meta = {
        "encoding": enc,
        "broken_xml": False,
        "entities": entities,
        "emphasis_short": 0,
        "emphasis_full_para": 0,
        "emphasis_multi_block": 0,
        "note_tags": 0,
        "sup_tags": 0,
        "multiline_titles": 0,
        "subtitles": 0,
        "epigraphs": 0,
        "cites": 0,
        "poems": 0,
        "empty_line_in_dialogue": 0,
        "special_sections": collections.Counter(),
        "hidden_prologue_in_cast": 0,
        "txt_hard_wraps": sum(
            1 for i in range(len(raw_lines) - 1)
            if 60 <= len(raw_lines[i]) <= 85
            and raw_lines[i].strip()
            and not raw_lines[i].rstrip().endswith((".", "!", "?", "\u2026", ":", "\u00bb"))
            and raw_lines[i + 1].strip()
            and raw_lines[i + 1].lstrip()[0:1].islower()
        ),
    }
    return {"paragraphs": paragraphs, "meta": meta, "raw_text_lines": raw_lines}


def _iter_books(root_dir: str) -> Iterable[Tuple[str, str, int, Optional[bytes]]]:
    """Потоково обходит все файлы и вложенные zip-архивы.
    Возвращает (rel_path, ext, size_bytes, raw_bytes_or_None).
    """
    for dirpath, _dirnames, filenames in os.walk(root_dir):
        filenames.sort()
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root_dir)
            low = fn.lower()
            try:
                sz = os.path.getsize(full)
            except OSError:
                sz = 0

            if low.endswith(".fb2.zip"):
                try:
                    with zipfile.ZipFile(full, "r") as zf:
                        for name in zf.namelist():
                            if name.lower().endswith(".fb2"):
                                yield (f"{rel}::{name}", ".fb2.zip", sz, zf.read(name))
                except Exception:
                    yield (rel, ".fb2.zip", sz, b"")
            elif low.endswith(".zip"):
                try:
                    with zipfile.ZipFile(full, "r") as zf:
                        for name in zf.namelist():
                            nlow = name.lower()
                            for ext in (".fb2", ".epub", ".txt", ".rtf", ".docx"):
                                if nlow.endswith(ext):
                                    yield (f"{rel}::{name}", ext, sz, zf.read(name))
                                    break
                except Exception:
                    yield (rel, ".zip", sz, b"")
            elif low.endswith((".fb2", ".epub", ".txt", ".rtf", ".docx")):
                ext = os.path.splitext(low)[1]
                try:
                    with open(full, "rb") as f:
                        yield (rel, ext, sz, f.read())
                except Exception:
                    yield (rel, ext, sz, b"")
            else:
                ext = os.path.splitext(low)[1] or "(no_ext)"
                yield (rel, ext, sz, None)


def _phonetic_key(word: str) -> str:
    """Фонетический ключ без учёта е/э/ё, и/ы, удвоенных согласных, ь/ъ и дефисов."""
    w = word.lower().replace("ё", "е").replace("э", "е").replace("ы", "и")
    w = w.replace("ь", "").replace("ъ", "").replace("'", "").replace("\u2019", "").replace("`", "").replace("-", "")
    w = w.replace("дж", "ж").replace("тс", "ц").replace("тз", "ц").replace("дз", "ц")
    # Схлопывание удвоенных согласных
    w = re.sub(r"([бвгджзклмнпрстфхцчшщ])\1+", r"\1", w)
    return w


def _rough_stem(word: str) -> str:
    """Мягко снимает типичное русское падежное окончание (оставляя основу >= 4 букв)."""
    w = word.lower()
    if len(w) <= 4:
        return w
    for end in RU_ENDINGS:
        if len(w) - len(end) >= 4 and w.endswith(end):
            return w[: -len(end)]
    return w


def _cluster_oov_variants(
    oov_counter: collections.Counter,
    word_books: Dict[str, int],
    exact_caps: Dict[str, collections.Counter],
    all_word_freq: collections.Counter,
) -> Tuple[List[Dict], List[Dict]]:
    """
    1) Склеивает падежные формы одного и того же OOV-слова в парадигмы.
    2) Кластеризует разночтения разных переводчиков через rapidfuzz + фонетический ключ.
    """
    # Шаг 1: Группировка словоформ в парадигмы (общая точная основа >= 4 букв)
    stem_groups: Dict[str, List[str]] = collections.defaultdict(list)
    for w, cnt in oov_counter.items():
        if cnt < 3 or len(w) < 3:
            continue
        stem_groups[_rough_stem(w)].append(w)

    paradigms = []
    for stem, forms in stem_groups.items():
        forms.sort(key=lambda x: (-oov_counter[x], len(x)))
        # Представитель парадигмы — самая частая форма (или самая короткая среди топ-форм)
        rep = forms[0]
        total_freq = sum(oov_counter[f] for f in forms)
        max_books = max(word_books.get(f, 1) for f in forms)
        # Красивое написание (с учётом заглавной)
        rep_disp = exact_caps[rep].most_common(1)[0][0] if exact_caps.get(rep) else rep
        paradigms.append({
            "stem": stem,
            "rep": rep,
            "rep_disp": rep_disp,
            "total_freq": total_freq,
            "books": max_books,
            "phon": _phonetic_key(stem),
            "phon_rep": _phonetic_key(rep),
            "forms": [(f, oov_counter[f]) for f in forms[:20]],
        })

    paradigms.sort(key=lambda p: -p["total_freq"])

    # Шаг 2: Объединение разночтений разных переводчиков (Union-Find)
    # Ограничиваем кластеризацию топ-6000 самых частых OOV-парадигм (freq >= 5 или books >= 2)
    top_p = [p for p in paradigms if p["total_freq"] >= 5 and len(p["stem"]) >= 4][:6000]
    n = len(top_p)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            if top_p[ri]["total_freq"] >= top_p[rj]["total_freq"]:
                parent[rj] = ri
            else:
                parent[ri] = rj

    # 2a. Точное совпадение фонетического ключа (например, Абаддон/Абадон, Фенрис/Фэнрис, Астартес/Астартэс, Пирриды/Пириды)
    by_phon: Dict[str, List[int]] = collections.defaultdict(list)
    for idx, p in enumerate(top_p):
        if len(p["phon"]) >= 4:
            by_phon[p["phon"]].append(idx)
    for idxs in by_phon.values():
        if len(idxs) > 1:
            base = idxs[0]
            for j in idxs[1:]:
                union(base, j)

    # 2b. Блокировка по суффиксу (последние 4 символа фонетического ключа) и префиксу (первые 3 символа)
    # Ловит Жиллиман/Гиллиман, Тизка/Тиска, Эйзенхорн/Эйзенгорн, Тзинч/Цинтч, психнойен/психоноен
    buckets: Dict[str, List[int]] = collections.defaultdict(list)
    for idx, p in enumerate(top_p):
        ph = p["phon"]
        if len(ph) >= 5:
            buckets["P:" + ph[:3]].append(idx)
            buckets["S:" + ph[-4:]].append(idx)

    for bkey, idxs in buckets.items():
        if len(idxs) < 2 or len(idxs) > 140:
            continue
        for a_i in range(len(idxs)):
            i = idxs[a_i]
            pi = top_p[i]["phon"]
            for b_i in range(a_i + 1, len(idxs)):
                j = idxs[b_i]
                if find(i) == find(j):
                    continue
                pj = top_p[j]["phon"]
                if abs(len(pi) - len(pj)) > 2:
                    continue
                max_len = max(len(pi), len(pj))
                d = Levenshtein.distance(pi, pj, score_cutoff=2)
                # Строгий порог: dist==1 для длины >=5, dist==2 только для длины >=7 и совпадения 1-й или последних 3 букв
                if d == 1 and max_len >= 5:
                    union(i, j)
                elif d == 2 and max_len >= 7 and (pi[0] == pj[0] or pi[-3:] == pj[-3:]):
                    union(i, j)

    # Сбор кластеров разночтений
    grouped: Dict[int, List[Dict]] = collections.defaultdict(list)
    for idx, p in enumerate(top_p):
        grouped[find(idx)].append(p)

    discrepancy_clusters = []
    for root_i, members in grouped.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda m: -m["total_freq"])
        # Отфильтруем случайные опечатки (требуем хотя бы 2 варианта с freq >= 5 и books >= 2)
        solid = [m for m in members if m["total_freq"] >= 5 and m["books"] >= 2]
        if len(solid) < 2:
            continue
        total = sum(m["total_freq"] for m in solid)
        second_freq = solid[1]["total_freq"]
        discrepancy_clusters.append({
            "primary": solid[0]["rep_disp"],
            "total_freq": total,
            "second_freq": second_freq,
            "variants": [
                {
                    "word": m["rep_disp"],
                    "stem": m["stem"],
                    "freq": m["total_freq"],
                    "books": m["books"],
                    "top_forms": m["forms"][:6],
                }
                for m in solid[:8]
            ],
        })

    # Добавим проверку известных конфликтных пар WH40k (в т.ч. словарных, как Хорус/Гор)
    seen_pairs = set()
    for cl in discrepancy_clusters:
        for v in cl["variants"]:
            seen_pairs.add(v["word"].lower())

    known_seed_reports = []
    for group in KNOWN_CANON_SEEDS:
        uniq = list(dict.fromkeys(group))
        if len(uniq) < 2:
            continue
        found_vars = []
        for term in uniq:
            # Считаем по всем формам, начинающимся на основу (или точное совпадение для коротких слов вроде "гор")
            if len(term) <= 4:
                f_cnt = sum(all_word_freq.get(term + suf, 0) for suf in ("", "а", "у", "ом", "е", "ы", "ов"))
            else:
                st = _rough_stem(term)
                f_cnt = sum(cnt for w, cnt in all_word_freq.items() if w == term or (w.startswith(st) and len(w) <= len(st) + 4))
            if f_cnt >= 3:
                found_vars.append({"word": term, "freq": f_cnt, "books": word_books.get(term, 0)})
        if len(found_vars) >= 2:
            found_vars.sort(key=lambda x: -x["freq"])
            known_seed_reports.append({
                "primary": found_vars[0]["word"],
                "total_freq": sum(x["freq"] for x in found_vars),
                "second_freq": found_vars[1]["freq"],
                "variants": found_vars,
            })

    discrepancy_clusters.sort(key=lambda c: (-c["second_freq"], -c["total_freq"]))
    return paradigms, discrepancy_clusters, known_seed_reports


def mine_corpus(root_dir: str, out_dir: str) -> None:
    t0 = time.monotonic()
    os.makedirs(out_dir, exist_ok=True)
    morph = pymorphy3.MorphAnalyzer()

    # Счётчики инвентаризации
    ext_counts = collections.Counter()
    ext_bytes = collections.Counter()
    enc_counts = collections.Counter()
    broken_xml_files = []
    unreadable_files = []
    entity_counts = collections.Counter()
    invis_counts = collections.Counter()

    # Стили оформления
    style_books = collections.Counter()
    style_hits = collections.Counter()
    yo_books_list = []

    # Словари
    all_word_freq = collections.Counter()
    word_books = collections.Counter()
    exact_caps: Dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    mid_cap_freq = collections.Counter()
    hyphen_wh_freq = collections.Counter()
    apostrophe_freq = collections.Counter()
    apostrophe_chars = collections.Counter()
    latin_freq = collections.Counter()
    binary_cant_cnt = 0
    roman_ctx_freq = collections.Counter()
    imp_date_freq = collections.Counter()
    tech_code_freq = collections.Counter()
    units_freq = collections.Counter()
    abbr_ru_freq = collections.Counter()

    # Дефекты OCR и вёрстки
    defect_counts = collections.Counter()
    defect_examples: Dict[str, List[str]] = collections.defaultdict(list)
    homoglyph_words = collections.Counter()
    hyphen_break_candidates = collections.Counter()
    split_ending_candidates = collections.Counter()
    special_sections_total = collections.Counter()

    def _add_ex(key: str, text: str, book: str, limit: int = 8):
        if len(defect_examples[key]) < limit:
            snippet = " ".join(text.split())[:140]
            entry = f"{snippet}  [{book}]"
            if entry not in defect_examples[key]:
                defect_examples[key].append(entry)

    total_files = 0
    text_books = 0
    total_chars = 0
    total_words = 0

    for rel, ext, sz, raw in _iter_books(root_dir):
        total_files += 1
        ext_counts[ext] += 1
        ext_bytes[ext] += sz

        if raw is None:
            continue
        if not raw:
            unreadable_files.append(rel)
            continue

        if ext in (".fb2", ".fb2.zip"):
            parsed = _extract_fb2_from_bytes(raw)
        elif ext == ".epub":
            parsed = _extract_epub_from_bytes(raw)
        elif ext == ".docx":
            parsed = _extract_docx_from_bytes(raw)
        elif ext == ".txt":
            parsed = _extract_txt_from_bytes(raw, is_rtf=False)
        elif ext == ".rtf":
            parsed = _extract_txt_from_bytes(raw, is_rtf=True)
        else:
            continue

        text_books += 1
        meta = parsed["meta"]
        enc_counts[meta["encoding"]] += 1
        if meta["broken_xml"]:
            broken_xml_files.append(rel)
        entity_counts.update(meta["entities"])
        special_sections_total.update(meta["special_sections"])

        defect_counts["fb2_note_tags"] += meta["note_tags"]
        defect_counts["sup_tags"] += meta["sup_tags"]
        defect_counts["multiline_titles"] += meta["multiline_titles"]
        defect_counts["subtitles"] += meta["subtitles"]
        defect_counts["epigraphs"] += meta["epigraphs"]
        defect_counts["cites"] += meta["cites"]
        defect_counts["poems"] += meta["poems"]
        defect_counts["empty_line_in_dialogue"] += meta["empty_line_in_dialogue"]
        defect_counts["hidden_prologue_in_cast"] += meta["hidden_prologue_in_cast"]
        defect_counts["txt_hard_wraps"] += meta.get("txt_hard_wraps", 0)

        if meta["emphasis_short"]:
            style_books["emphasis_short"] += 1
            style_hits["emphasis_short"] += meta["emphasis_short"]
        if meta["emphasis_full_para"]:
            style_books["emphasis_full_para"] += 1
            style_hits["emphasis_full_para"] += meta["emphasis_full_para"]
        if meta["emphasis_multi_block"]:
            style_books["emphasis_multi_block"] += 1
            style_hits["emphasis_multi_block"] += meta["emphasis_multi_block"]

        paras = parsed["paragraphs"]
        book_words_set = set()
        book_e = 0
        book_yo = 0
        book_chars = 0
        book_styles = set()

        for p in paras:
            book_chars += len(p)
            # Невидимые символы
            for ch, cname in (("\u00ad", "soft_hyphen_00ad"), ("\u200b", "zwsp_200b"), ("\u00a0", "nbsp_00a0"), ("\ufeff", "bom_feff")):
                c_inv = p.count(ch)
                if c_inv:
                    invis_counts[cname] += c_inv

            # Подсчёт е/ё
            pl = p.lower()
            book_e += pl.count("е")
            book_yo += pl.count("ё")

            # Стили речи/мыслей
            if "\u00ab" in p and "\u00bb" in p:
                book_styles.add("guillemets_«»")
                style_hits["guillemets_«»"] += p.count("\u00ab")
            if '"' in p:
                book_styles.add("straight_quotes_\"")
                style_hits["straight_quotes_\""] += p.count('"') // 2
            if "\u201e" in p and "\u201c" in p:
                book_styles.add("german_quotes_„“")
                style_hits["german_quotes_„“"] += p.count("\u201e")
            if "+" in p:
                m_plus = RE_TELEPATHY_PLUS.findall(p)
                if m_plus:
                    book_styles.add("telepathy_+...+")
                    style_hits["telepathy_+...+"] += len(m_plus)
            if "*" in p:
                m_st = RE_STAR_THOUGHT.findall(p)
                if m_st:
                    book_styles.add("star_thought_*...*")
                    style_hits["star_thought_*...*"] += len(m_st)
            m_dash = RE_DASH_LINE.match(p)
            if m_dash:
                d_tok = m_dash.group(1)
                if d_tok == "-":
                    book_styles.add("dialogue_hyphen_-")
                    style_hits["dialogue_hyphen_-"] += 1
                elif d_tok == "--":
                    book_styles.add("dialogue_double_hyphen_--")
                    style_hits["dialogue_double_hyphen_--"] += 1
                elif d_tok == "\u2013":
                    book_styles.add("dialogue_endash_–")
                    style_hits["dialogue_endash_–"] += 1
                elif d_tok == "\u2014":
                    book_styles.add("dialogue_emdash")
                    style_hits["dialogue_emdash"] += 1

            # Дефекты сносок и OCR
            for m in RE_NOTE_TIGHT.finditer(p):
                defect_counts["note_tight_to_word"] += 1
                _add_ex("note_tight_to_word", p[max(0, m.start() - 18): m.end() + 20], rel)
            for m in RE_NOTE_NOSPACE.finditer(p):
                defect_counts["note_no_space_after_punct"] += 1
                _add_ex("note_no_space_after_punct", p[max(0, m.start() - 18): m.end() + 25], rel)
            for m in RE_PRIM_PER.finditer(p):
                defect_counts["prim_perev"] += 1
                _add_ex("prim_perev", p[max(0, m.start() - 25): m.end() + 25], rel)
            if "*" in p:
                for m in RE_STAR_NOTE.finditer(p):
                    defect_counts["star_note"] += 1
                    _add_ex("star_note", p[max(0, m.start() - 18): m.end() + 18], rel)
            if RE_PAGE_NUM.match(p):
                defect_counts["page_number_line"] += 1
                _add_ex("page_number_line", p, rel)
            for m in RE_REDACTED.finditer(p):
                defect_counts["redacted_or_blocks"] += 1
                _add_ex("redacted_or_blocks", p[max(0, m.start() - 15): m.end() + 20], rel)
            if RE_SCENE_SEP.match(p):
                defect_counts["scene_separator_stars"] += 1

            for m in RE_HOMOGLYPH.finditer(p):
                hw = m.group(0)
                defect_counts["ocr_homoglyphs"] += 1
                homoglyph_words[hw] += 1
                _add_ex("ocr_homoglyphs", f"{hw} :: {p[max(0, m.start()-15):m.end()+20]}", rel)

            for m in RE_CAPS_PHRASE.finditer(p):
                defect_counts["caps_lock_phrase"] += 1
                _add_ex("caps_lock_phrase", m.group(0), rel)
            for m in RE_STUTTER.finditer(p):
                defect_counts["stutter_words"] += 1
                _add_ex("stutter_words", m.group(0), rel)
            for m in RE_STRETCH.finditer(p):
                defect_counts["stretched_vowels"] += 1
                _add_ex("stretched_vowels", m.group(0), rel)
            for m in RE_SPLIT_ENDING.finditer(p):
                w1, ch2 = m.group(1), m.group(2)
                # Исключаем нормальные русские предлоги/союзы 'и', 'а', 'у', 'я'
                if ch2 not in ("и", "а", "у", "я", "о"):
                    split_ending_candidates[f"{w1} {ch2}"] += 1
                elif ch2 == "а" and w1.lower() in ("примарх", "легион", "император", "капитан", "космодесантник", "сержант", "инквизитор"):
                    split_ending_candidates[f"{w1} {ch2}"] += 1

            # Латиница, бинарный кант, римские цифры и техно-индексы
            for m in RE_LATIN_PHRASE.finditer(p):
                lp = m.group(0).strip()
                # Отсекаем одиночные римские цифры и 2-буквенный шум
                if len(lp) >= 3 and not re.fullmatch(r"[IVXLCDM]+", lp):
                    latin_freq[lp] += 1
            for _m in RE_BINARY_CANT.finditer(p):
                binary_cant_cnt += 1
            for m in RE_ROMAN_STRICT.finditer(p):
                roman_ctx_freq[" ".join(m.group(0).split())] += 1
            for m in RE_IMP_DATE.finditer(p):
                imp_date_freq[m.group(0)] += 1
            for m in RE_TECH_CODE.finditer(p):
                tech_code_freq[m.group(0)] += 1
            for m in RE_UNITS.finditer(p):
                units_freq[" ".join(m.group(0).split())] += 1
            for m in RE_ABBR_RU.finditer(p):
                ab = m.group(0)
                if len(ab) <= 5:
                    abbr_ru_freq[ab] += 1

            # Слова с апострофом и дефисом
            for m in RE_APOS_WORD.finditer(p):
                aw = m.group(0)
                apostrophe_freq[aw] += 1
                for ch in ("'", "\u2019", "`"):
                    if ch in aw:
                        apostrophe_chars[ch] += 1
            for m in RE_HYPHEN_WORD.finditer(p):
                hw = m.group(0)
                hwl = hw.lower()
                if hwl.startswith(WH_HYPHEN_PREFIXES):
                    hyphen_wh_freq[hwl] += 1
                else:
                    # Потенциальный OCR-разрыв переносом
                    if "-" in hwl and hwl.count("-") == 1:
                        hyphen_break_candidates[hwl] += 1

            # Заглавные в середине предложения
            for m in RE_MID_CAP.finditer(p):
                mid_cap_freq[m.group(1)] += 1

            # Общий поток кириллических слов (убираем мягкие переносы перед токенизацией)
            clean_p = p.replace("\u00ad", "")
            toks = RE_CYR_TOKEN.findall(clean_p)
            total_words += len(toks)
            for tok in toks:
                tl = tok.lower()
                all_word_freq[tl] += 1
                book_words_set.add(tl)
                if tok[0].isupper() or len(exact_caps[tl]) < 3:
                    exact_caps[tl][tok] += 1

        for bs in book_styles:
            style_books[bs] += 1
        for tl in book_words_set:
            word_books[tl] += 1

        total_chars += book_chars
        denom = book_e + book_yo
        yo_ratio = (book_yo / denom) if denom > 0 else 0.0
        yo_books_list.append({
            "file": rel,
            "ext": ext,
            "chars": book_chars,
            "e_count": book_e,
            "yo_count": book_yo,
            "yo_ratio_pct": round(yo_ratio * 100.0, 3),
        })

        if text_books % 200 == 0:
            print(f"  [mine] Обработано книг: {text_books} (файлов всего: {total_files}, слов: {total_words:,}, {time.monotonic()-t0:.1f}с)", flush=True)

    print(f"[mine] Проход по файлам завершён: {text_books} текстовых книг из {total_files} файлов, {total_words:,} слов за {time.monotonic()-t0:.1f}с", flush=True)

    # Проверка разорванных дефисом слов (если слитно знает pymorphy3, а с дефисом нет)
    ocr_hyphen_breaks = collections.Counter()
    for hw, cnt in hyphen_break_candidates.items():
        if cnt < 1:
            continue
        glued = hw.replace("-", "")
        if len(glued) >= 5 and not morph.word_is_known(hw) and morph.word_is_known(glued):
            # Исключаем нормальные русские дефисные конструкции с частицами/приставками
            p1, p2 = hw.split("-", 1)
            if p1 not in ("по", "кое", "пол", "полу") and p2 not in ("то", "либо", "нибудь", "таки", "ка", "де", "с"):
                ocr_hyphen_breaks[hw] = cnt
                defect_counts["ocr_broken_hyphen_words"] += cnt
                if len(defect_examples["ocr_broken_hyphen_words"]) < 15:
                    defect_examples["ocr_broken_hyphen_words"].append(f"{hw} -> {glued} (x{cnt})")

    # Проверка оторванных окончаний
    verified_split_endings = collections.Counter()
    for pair, cnt in split_ending_candidates.most_common(500):
        w1, ch2 = pair.split(" ")
        glued = (w1 + ch2).lower()
        if morph.word_is_known(glued) and not morph.word_is_known(w1.lower()):
            verified_split_endings[pair] = cnt
            defect_counts["ocr_split_endings"] += cnt
            if len(defect_examples["ocr_split_endings"]) < 15:
                defect_examples["ocr_split_endings"].append(f"{pair} -> {glued} (x{cnt})")

    # Отбор OOV-слов (freq >= 3) через кэшированный pymorphy3
    print("[mine] Фильтрация OOV через pymorphy3 и кластеризация rapidfuzz...", flush=True)
    oov_counter = collections.Counter()
    for w, cnt in all_word_freq.items():
        if cnt < 3 or len(w) < 3:
            continue
        if "'" in w or "\u2019" in w or "`" in w:
            oov_counter[w] = cnt
            continue
        if "-" in w:
            if not morph.word_is_known(w):
                parts = w.split("-")
                if w.startswith(WH_HYPHEN_PREFIXES) or any(len(pt) >= 3 and not morph.word_is_known(pt) for pt in parts):
                    oov_counter[w] = cnt
            continue
        if not morph.word_is_known(w):
            oov_counter[w] = cnt

    # Также добавим частотные имена собственные из середины предложения (даже если случайно есть в словаре, как "Магнус"/"Гор")
    mid_cap_proper = []
    for exact_w, mcnt in mid_cap_freq.most_common(2000):
        wl = exact_w.lower()
        tot = all_word_freq.get(wl, 0)
        if mcnt >= 10 and tot > 0 and (mcnt / tot) >= 0.45 and len(wl) >= 3:
            mid_cap_proper.append({
                "word": exact_w,
                "mid_cap_freq": mcnt,
                "total_freq": tot,
                "books": word_books.get(wl, 0),
                "oov": wl in oov_counter,
            })

    paradigms, discrepancy_clusters, known_seed_reports = _cluster_oov_variants(
        oov_counter, word_books, exact_caps, all_word_freq
    )

    # Классификация книг по ё
    yo_rich = [b for b in yo_books_list if b["chars"] >= 10000 and b["yo_ratio_pct"] > 0.5]
    yo_partial = [b for b in yo_books_list if b["chars"] >= 10000 and 0.05 <= b["yo_ratio_pct"] <= 0.5]
    yo_poor = [b for b in yo_books_list if b["chars"] >= 10000 and b["yo_ratio_pct"] < 0.05]
    yo_rich.sort(key=lambda b: (-b["yo_ratio_pct"], -b["chars"]))

    # --- Сохранение машиночитаемых артефактов ---
    # 1. oov_terms.tsv
    with open(os.path.join(out_dir, "oov_terms.tsv"), "w", encoding="utf-8") as f:
        f.write("word\tstem\ttotal_freq\tbooks\tforms\n")
        for p in paradigms[:15000]:
            fstr = ", ".join(f"{w}:{c}" for w, c in p["forms"][:10])
            f.write(f"{p['rep_disp']}\t{p['stem']}\t{p['total_freq']}\t{p['books']}\t{fstr}\n")

    # 2. oov_clusters.json
    with open(os.path.join(out_dir, "oov_clusters.json"), "w", encoding="utf-8") as f:
        json.dump({
            "total_oov_forms_ge3": len(oov_counter),
            "total_oov_paradigms": len(paradigms),
            "discrepancy_clusters_count": len(discrepancy_clusters),
            "known_canon_conflicts": known_seed_reports,
            "top_discrepancy_clusters": discrepancy_clusters[:300],
            "top_mid_cap_proper_nouns": mid_cap_proper[:400],
        }, f, ensure_ascii=False, indent=2)

    # 3. latin_inserts.tsv
    with open(os.path.join(out_dir, "latin_inserts.tsv"), "w", encoding="utf-8") as f:
        f.write("phrase\tfreq\n")
        for lp, cnt in latin_freq.most_common(1500):
            if cnt >= 2:
                f.write(f"{lp}\t{cnt}\n")

    # 4. tech_indices.tsv
    with open(os.path.join(out_dir, "tech_indices.tsv"), "w", encoding="utf-8") as f:
        f.write("kind\ttoken\tfreq\n")
        for k, cnt in roman_ctx_freq.most_common(500):
            if cnt >= 2:
                f.write(f"roman_ctx\t{k}\t{cnt}\n")
        for k, cnt in imp_date_freq.most_common(300):
            if cnt >= 2:
                f.write(f"imp_date\t{k}\t{cnt}\n")
        for k, cnt in tech_code_freq.most_common(300):
            if cnt >= 2:
                f.write(f"tech_code\t{k}\t{cnt}\n")
        for k, cnt in units_freq.most_common(300):
            if cnt >= 2:
                f.write(f"unit\t{k}\t{cnt}\n")
        for k, cnt in abbr_ru_freq.most_common(300):
            if cnt >= 5:
                f.write(f"abbr_ru\t{k}\t{cnt}\n")

    # 5. hyphen_and_apostrophe.tsv
    with open(os.path.join(out_dir, "hyphen_and_apostrophe.tsv"), "w", encoding="utf-8") as f:
        f.write("kind\tword\tfreq\n")
        for w, cnt in hyphen_wh_freq.most_common(1000):
            if cnt >= 2:
                f.write(f"wh_hyphen\t{w}\t{cnt}\n")
        for w, cnt in apostrophe_freq.most_common(1000):
            if cnt >= 2:
                f.write(f"apostrophe\t{w}\t{cnt}\n")

    # 6. yo_books.json
    with open(os.path.join(out_dir, "yo_books.json"), "w", encoding="utf-8") as f:
        json.dump({
            "summary": {
                "total_text_books": text_books,
                "yo_rich_gt_0_5pct": len(yo_rich),
                "yo_partial_0_05_to_0_5pct": len(yo_partial),
                "yo_poor_lt_0_05pct": len(yo_poor),
            },
            "top_yo_rich_books": yo_rich[:60],
            "all_books_count": len(yo_books_list),
        }, f, ensure_ascii=False, indent=2)

    # 7. defects_report.json
    with open(os.path.join(out_dir, "defects_report.json"), "w", encoding="utf-8") as f:
        json.dump({
            "inventory": {
                "total_files": total_files,
                "text_books_parsed": text_books,
                "total_chars": total_chars,
                "total_words": total_words,
                "ext_counts": dict(ext_counts),
                "ext_mb": {k: round(v / 1048576.0, 1) for k, v in ext_bytes.items()},
                "encodings": dict(enc_counts),
                "broken_xml_count": len(broken_xml_files),
                "broken_xml_sample": broken_xml_files[:25],
                "unreadable_count": len(unreadable_files),
                "top_html_entities": entity_counts.most_common(25),
                "invisible_chars": dict(invis_counts),
            },
            "styles": {
                "books_with_style": dict(style_books),
                "total_hits": dict(style_hits),
            },
            "defects": dict(defect_counts),
            "defect_examples": dict(defect_examples),
            "top_homoglyph_words": homoglyph_words.most_common(50),
            "top_ocr_hyphen_breaks": ocr_hyphen_breaks.most_common(60),
            "top_split_endings": verified_split_endings.most_common(40),
            "special_sections": dict(special_sections_total),
            "apostrophe_chars": {repr(k): v for k, v in apostrophe_chars.items()},
            "binary_cant_hits": binary_cant_cnt,
        }, f, ensure_ascii=False, indent=2)

    # 8. Человекочитаемый отчёт corpus_report.md
    elapsed = time.monotonic() - t0
    lines = [
        "# Аудит корпуса Warhammer 40k (Этап 1)",
        "",
        f"- **Источник (Read-Only):** `{root_dir}`",
        f"- **Время анализа:** {elapsed:.1f} с",
        f"- **Всего файлов:** {total_files:,} ({sum(ext_bytes.values())/1048576.0:.1f} МБ)",
        f"- **Разобрано текстовых книг:** {text_books:,} ({total_words:,} слов, {total_chars/1e6:.1f} млн символов)",
        "",
        "## 1. Инвентаризация форматов, кодировок и разметки",
        "",
        "| Расширение | Файлов | Объём (МБ) |",
        "| --- | ---: | ---: |",
    ]
    for ext, cnt in ext_counts.most_common():
        lines.append(f"| `{ext}` | {cnt} | {ext_bytes[ext]/1048576.0:.1f} |")

    lines += [
        "",
        f"- **Кодировки:** {', '.join(f'`{k}`: {v}' for k, v in enc_counts.most_common())}",
        f"- **Битый XML (восстановлен через recover):** {len(broken_xml_files)} книг",
        f"- **Нечитаемых файлов:** {len(unreadable_files)}",
        f"- **Невидимые символы:** {', '.join(f'`{k}`={v:,}' for k, v in invis_counts.most_common()) or 'нет'}",
        f"- **Топ HTML-сущностей:** {', '.join(f'`{k}` ({v:,})' for k, v in entity_counts.most_common(12)) or 'нет'}",
        "",
        "### Профиль стилей речи, мыслей и телепатии",
        "",
        "| Стиль | Книг | Всего вхождений |",
        "| --- | ---: | ---: |",
    ]
    for sk, sc in style_books.most_common():
        lines.append(f"| `{sk}` | {sc} | {style_hits[sk]:,} |")

    lines += [
        "",
        "### Индекс `ё`-богатых книг (среди книг >= 10 тыс. знаков)",
        "",
        f"- **`ё`-богатые (`> 0.5%`):** {len(yo_rich)} книг (отличная база для бенчмарка Этапа 3!)",
        f"- **Частично с `ё` (`0.05% - 0.5%`):** {len(yo_partial)} книг",
        f"- **Без `ё` (`< 0.05%`):** {len(yo_poor)} книг",
        "",
        "Топ-15 самых чистых `ё`-богатых книг:",
        "",
    ]
    for b in yo_rich[:15]:
        lines.append(f"- `{b['yo_ratio_pct']:.2f}%` ({b['yo_count']:,} `ё`, {b['chars']//1000}к зн.) - `{b['file']}`")

    lines += [
        "",
        "## 2. Детектор дефектов OCR и вёрстки",
        "",
        "| Класс дефекта / структуры | Вхождений | Примеры |",
        "| --- | ---: | --- |",
    ]
    for dk, dv in defect_counts.most_common():
        exs = "; ".join(defect_examples.get(dk, [])[:2]).replace("|", "/")
        lines.append(f"| `{dk}` | {dv:,} | {exs} |")

    lines += [
        "",
        f"- **Спецсекции:** {', '.join(f'`{k}`={v}' for k, v in special_sections_total.most_common()) or 'нет'}",
        f"- **Символы апострофа в именах:** {', '.join(f'`{k}`={v:,}' for k, v in apostrophe_chars.most_common()) or 'нет'}",
        f"- **Бинарный кант (`010101...`):** {binary_cant_cnt:,} вхождений",
        "",
        "Топ-20 OCR-гомоглифов (латиница внутри кириллицы):",
        ", ".join(f"`{w}` ({c})" for w, c in homoglyph_words.most_common(20)),
        "",
        "Топ-20 OCR-разрывов дефисом (`культи-ста`):",
        ", ".join(f"`{w}` ({c})" for w, c in ocr_hyphen_breaks.most_common(20)),
        "",
        "Топ-25 имён с апострофом:",
        ", ".join(f"`{w}` ({c})" for w, c in apostrophe_freq.most_common(25)),
        "",
        "Топ-30 составных WH40k-терминов через дефис:",
        ", ".join(f"`{w}` ({c})" for w, c in hyphen_wh_freq.most_common(30)),
        "",
        "Топ-30 латинских / высоготических вставок:",
        ", ".join(f"`{w}` ({c})" for w, c in latin_freq.most_common(30)),
        "",
        "Топ-25 римских цифр в контексте:",
        ", ".join(f"`{w}` ({c})" for w, c in roman_ctx_freq.most_common(25)),
        "",
        "Топ-20 дат Империума и техно-индексов:",
        ", ".join(f"`{w}` ({c})" for w, c in (imp_date_freq.most_common(12) + tech_code_freq.most_common(8))),
        "",
        "## 3. OOV-термины и Топ-100 кластеров разночтений переводов",
        "",
        f"- **Уникальных OOV-словоформ (`freq >= 3`):** {len(oov_counter):,}",
        f"- **OOV-парадигм (после схлопывания падежей):** {len(paradigms):,}",
        f"- **Найдено кластеров разночтений переводчиков:** {len(discrepancy_clusters):,}",
        "",
        "### Ключевые канонические конфликты WH40k (по всему корпусу)",
        "",
        "| # | Варианты написания (частота в корпусе) |",
        "| ---: | --- |",
    ]
    for i, kc in enumerate(known_seed_reports, 1):
        vs = " / ".join(f"**{v['word']}** ({v['freq']:,})" for v in kc["variants"])
        lines.append(f"| {i} | {vs} |")

    lines += [
        "",
        "### Топ-100 автоматических кластеров разночтений OOV (rapidfuzz + фонетический ключ)",
        "",
        "| # | Основной вариант | Варианты (частота / книг) |",
        "| ---: | --- | --- |",
    ]
    for i, cl in enumerate(discrepancy_clusters[:100], 1):
        vs = " / ".join(f"`{v['word']}` ({v['freq']:,}, {v['books']} кн.)" for v in cl["variants"])
        lines.append(f"| {i} | **{cl['primary']}** | {vs} |")

    lines += [
        "",
        "### Топ-50 самых частотных OOV-терминов корпуса",
        "",
        ", ".join(f"`{p['rep_disp']}` ({p['total_freq']:,})" for p in paradigms[:50]),
        "",
    ]

    with open(os.path.join(out_dir, "corpus_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"[mine] ГОТОВО за {elapsed:.1f}с! Отчёт: {os.path.join(out_dir, 'corpus_report.md')}", flush=True)


def main():
    ap = argparse.ArgumentParser(description="Read-only аудит и майнинг корпуса книг WH40k")
    ap.add_argument("root_dir", help="Путь к папке с книгами (строго read-only)")
    ap.add_argument("out_dir", help="Папка для сохранения артефактов (например data/corpus_audit)")
    args = ap.parse_args()
    mine_corpus(args.root_dir, args.out_dir)


if __name__ == "__main__":
    main()
