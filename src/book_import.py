"""
Lenin Audio Books 0.7: приём книги любого распространённого формата.

Что делает import_book():
  * распаковывает .zip (так отдают книги royallib и многие библиотеки), достаёт обложку из архива;
  * определяет кодировку текста (UTF-8, UTF-16, windows-1251, KOI8-R, CP866 и др.)
    и чинит «кракозябры» вида «РџСЂРёРІРµС‚», если файл уже был перекодирован неправильно;
  * переводит EPUB, DOCX, DOC, RTF, HTML в FB2 (UTF-8) с главами, названием, автором и обложкой;
  * TXT сохраняет как UTF-8 TXT (его разбирает свой парсер с диалогами);
  * FB2 с неверной кодировкой переписывает в UTF-8;
  * убирает рекламные строки библиотек (ссылки royallib и т. п.);
  * отказывается от файла, где текст уже испорчен (знаки «�» вместо букв) или текста нет.

Дальше конвейер работает только с .fb2 и .txt, как раньше.
Без внешних программ: только стандартная библиотека и lxml.
"""
import codecs
import io
import os
import re
import struct
import zipfile
from typing import Dict, List, Optional, Tuple

from lxml import etree, html as lxml_html

FB2_NS = "http://www.gribuser.ru/xml/fictionbook/2.0"
XLINK_NS = "http://www.w3.org/1999/xlink"

# Что принимаем на загрузку (бот и веб)
SUPPORTED_EXTS = (".fb2", ".txt", ".epub", ".rtf", ".doc", ".docx", ".html", ".htm", ".xhtml", ".zip")
SUPPORTED_HINT = "FB2, EPUB, TXT, RTF, DOC, DOCX, HTML, а также ZIP-архив с одним из них"
# Из архива берём книгу в этом порядке (FB2 лучше всего: главы, автор, обложка)
_ZIP_PRIORITY = (".fb2", ".epub", ".docx", ".doc", ".rtf", ".html", ".htm", ".xhtml", ".txt")
_MAX_UNPACKED = 300 * 1024 * 1024


class BookImportError(Exception):
    """Понятная пользователю причина, почему книгу нельзя взять в работу."""


def _safe_xml(recover: bool = False) -> etree.XMLParser:
    """XML из присланного файла: без внешних сущностей и сети (иначе файл мог бы подтянуть /etc/... в текст)."""
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True, recover=recover)


# ═══════════════════════════════════════════════════════════════════════════
# Кодировки
# ═══════════════════════════════════════════════════════════════════════════

# Частотность строчных русских букв (чем чаще буква, тем больше вес)
_FREQ = "оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё"
_W = {ch: 3.0 - 2.5 * i / len(_FREQ) for i, ch in enumerate(_FREQ)}
_OK_PUNCT = set("«»„“”‘’–—…№°·•\u00a0§©®™±×")
_CYR_CANDIDATES = ("cp1251", "koi8_r", "cp866", "mac_cyrillic", "iso8859_5")


def _score(text: str) -> float:
    """Насколько текст похож на нормальный русский (больше = лучше)."""
    s, prev_alpha = 0.0, False
    for ch in text:
        w = _W.get(ch)
        if w is not None:
            s += w
            prev_alpha = True
            continue
        if ch.lower() in _W:  # заглавная русская: нормальна в начале слова, подозрительна внутри
            s += 0.5 if not prev_alpha else -1.5
            prev_alpha = True
            continue
        prev_alpha = ch.isalpha()
        if "Ѐ" <= ch <= "ӿ":  # нерусская кириллица (ђ, ќ, ў...): признак чужой кодировки
            s -= 1
            continue
        if ch == "\ufffd":
            s -= 5
        elif ord(ch) >= 0x80 and ch not in _OK_PUNCT and not ch.isalpha():
            s -= 2
        elif ord(ch) < 0x20 and ch not in "\r\n\t\f":
            s -= 2
    return s


def _strip_bom_decode(data: bytes) -> Optional[Tuple[str, str]]:
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
                     (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                     (codecs.BOM_UTF16_BE, "utf-16-be")):
        if data.startswith(bom):
            return data[len(bom):].decode(enc, errors="replace"), enc
    return None


def decode_text(data: bytes) -> Tuple[str, str]:
    """Байты -> (текст, кодировка). Сам выбирает кодировку, чинит двойную перекодировку
    (тогда к названию кодировки добавляется «+repaired»)."""
    text, enc = _decode_raw(data)
    fixed = repair_mojibake(text)
    return (fixed, enc + "+repaired") if fixed is not text else (text, enc)


def _decode_raw(data: bytes) -> Tuple[str, str]:
    bom = _strip_bom_decode(data)
    if bom:
        return bom
    sample = data[:400_000]
    # UTF-16 без BOM: старший байт каждого символа почти всегда 0x00 (латиница, знаки) или 0x04 (кириллица)
    if len(sample) >= 64 and len(data) % 2 == 0:
        half = max(1, len(sample) // 2)
        hi_le = sum(sample[1::2].count(b) for b in (0, 4, 0x20)) / half
        hi_be = sum(sample[0::2].count(b) for b in (0, 4, 0x20)) / half
        if max(hi_le, hi_be) > 0.9 and (sample[1::2].count(0) + sample[0::2].count(0)) > half * 0.05:
            enc = "utf-16-le" if hi_le >= hi_be else "utf-16-be"
            return data.decode(enc, errors="replace"), enc
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError as e:
        # Обрезанный в середине символа хвост не повод отказываться от UTF-8
        if e.start >= len(data) - 3:
            return data.decode("utf-8", errors="ignore"), "utf-8"
    best = None
    for enc in _CYR_CANDIDATES:
        sc = _score(sample.decode(enc, errors="replace"))
        if best is None or sc > best[0]:
            best = (sc, enc)
    return data.decode(best[1], errors="replace"), best[1]


def repair_mojibake(text: str) -> str:
    """Чинит текст, который когда-то прочитали не в той кодировке («РџСЂРёРІРµС‚», «ÐŸÑ€Ð¸Ð²ÐµÑ‚»)."""
    sample = text[:200_000]
    letters = sum(1 for ch in sample if ch.isalpha())
    if letters < 20:
        return text
    rs = sample.count("Р") + sample.count("С")
    lat = sample.count("Ð") + sample.count("Ñ")
    tries = []
    if rs / letters > 0.2:
        tries.append("cp1251")
    if lat / letters > 0.2:
        tries.extend(["cp1252", "latin-1"])
    base = _score(sample)
    for enc in tries:
        fixed = _reencode(text, enc).decode("utf-8", errors="replace")
        if _score(fixed[:200_000]) > base * 1.2 + 10:
            return fixed
    return text


def _reencode(text: str, enc: str) -> bytes:
    """Обратно в байты той кодировки, в которой текст неверно прочитали.
    Байта 0x98 в windows-1251 нет: при чтении он стал «�» или U+0098, а это вторая половина буквы «И»."""
    try:
        return text.encode(enc)
    except UnicodeEncodeError:
        pass
    out = bytearray()
    for ch in text:
        try:
            out += ch.encode(enc)
        except UnicodeEncodeError:
            if enc == "cp1251" and ch in ("�", "\x98"):
                out += b"\x98"
            elif ord(ch) < 256:
                out.append(ord(ch))
            else:
                out += b"?"
    return bytes(out)


def text_problem(text: str) -> Optional[str]:
    """Причина, по которой текст нельзя озвучивать, или None, если всё в порядке."""
    nonspace = sum(1 for ch in text if not ch.isspace())
    if nonspace == 0:
        return "в файле нет текста"
    broken = text.count("\ufffd") + text.count("пїЅ") * 3
    if broken >= 20 and broken / nonspace > 0.01:
        return ("в файле вместо букв знаки «�»: текст испорчен ещё до загрузки "
                "(так бывает, если книгу конвертировали программой, которая не поняла кодировку, "
                "например calibre из TXT). Скачай книгу заново, лучше в FB2 или EPUB, и загрузи без переделки")
    controls = sum(1 for ch in text if ord(ch) < 0x20 and ch not in "\t\n\r\f\v")
    if controls > 0.005 * nonspace:
        return "это не текст книги (в файле двоичные данные), либо файл повреждён"
    letters = sum(1 for ch in text if ch.isalpha())
    if letters < 30:
        return "в файле почти нет текста (меньше 30 букв)"
    if letters / nonspace < 0.4:
        return "в файле почти нет букв, похоже на нечитаемые символы или неверную кодировку"
    return None


def looks_unreadable(text: str) -> bool:
    """Текст, прочитанный в угаданной однобайтной кодировке, всё равно не похож на русский."""
    sample = text[:50_000]
    letters = sum(1 for ch in sample if ch.isalpha())
    cyr = sum(1 for ch in sample if "а" <= ch.lower() <= "я" or ch.lower() == "ё")
    return cyr > 0.5 * max(1, letters) and _score(sample) / max(1, len(sample)) < 0.5


# ═══════════════════════════════════════════════════════════════════════════
# Модель книги и общие помощники
# ═══════════════════════════════════════════════════════════════════════════

def _new_book() -> Dict:
    # blocks: ("title", текст) | ("p", текст) | ("empty", "")
    return {"title": "", "author": "", "blocks": [], "cover": None, "lang": "ru"}


_WS_RE = re.compile(r"[ \t\r\n\f\v\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_INVISIBLE_RE = re.compile(r"[\u00ad\u200b-\u200d\u2060\ufeff]")


def _norm(s: str) -> str:
    return _WS_RE.sub(" ", _INVISIBLE_RE.sub("", s or "")).strip()


_SITE_DOMAIN_RE = re.compile(
    r"(royallib\.(com|ru)|litmir\.(me|net|club)|litres\.ru|flibusta\.|bookz\.ru|libking\.ru|rulit\.me|"
    r"loveread\.|knigogid\.ru|readli\.net|dom-knigi\.|libcat\.ru|e-reading\.)", re.I)
_SITE_PHRASE_RE = re.compile(
    r"(спасибо, что скачали книгу|оставить отзыв о книге|все книги автора|"
    r"эта же книга в других форматах|другие книги серии)", re.I)
# Титры любительских переводов отдельной строкой (каталог Warhammer: «Вёрстка и оформление: Urbasian» в 262 книгах,
# «Перевод: …», «Скрипторы: …», «Технический редактор …»). Только подпись с двоеточием или тире, чтобы
# «Перевод занял три дня» в тексте книги не пропал
_CREDIT_RE = re.compile(
    r"^(?:(?:вёрстка|верстка|редактура|редактор[ыа]?|корректура|корректор[ыа]?|сверка|скриптор[ыа]?|"
    r"переводчик[иа]?|над переводом работали)(?:\s+и\s+[а-яё]+|,\s*[а-яё]+)*\s*[:©–—]"
    r"|(?:перевод|оформление|обложка)(?:\s+и\s+[а-яё]+|,\s*[а-яё]+)*\s*[:©]"  # «Перевод — дело тонкое» не трогаем
    r"|технически[йе] редактор|перевод выполн|переведено (?:командой|группой|для)|книга загружена из)", re.I)
# Строка, где только ссылка: «https://t.me/…», «wiki.warpfrog.wtf», «Источник: https://…»
_LINK_LINE_RE = re.compile(
    r"^(?:источник[уа]?\s*:\s*)?(?:(?:https?://|www\.|t\.me/)\S+|[\w.-]+\.(?:ru|com|net|org|wtf|me|info|su|io|club|рф)"
    r"(?:/\S*)?)$", re.I)


def _is_site_ad(text: str) -> bool:
    """Рекламная строка библиотеки: ссылка на сайт или её типовая фраза отдельной строкой
    («Все книги автора», «Эта же книга в других форматах»: в EPUB/RTF ссылка спрятана в самой фразе);
    а ещё титры переводчиков и строки из одной ссылки (их не озвучиваем)."""
    t = text.strip()
    if not t:
        return False
    if _SITE_DOMAIN_RE.search(t) and len(t) < 400:
        return True
    if _SITE_PHRASE_RE.search(t) and ("http" in t or "www." in t or len(t) < 100):
        return True
    if len(t) < 200 and (_CREDIT_RE.match(t) or _LINK_LINE_RE.match(t)):
        return True
    return False


def _drop_site_ads(texts: List[str]) -> List[bool]:
    """Для каждой строки: убрать ли её. «Приятного чтения!» убираем только рядом с рекламой сайта."""
    drop = [_is_site_ad(t) for t in texts]
    ads = [i for i, d in enumerate(drop) if d]
    for i, t in enumerate(texts):
        if not drop[i] and t.strip().lower().strip(" !.") == "приятного чтения":
            drop[i] = any(abs(i - j) <= 15 for j in ads)
    return drop


def _clean_blocks(blocks: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    blocks = [(k, _norm(t) if k != "empty" else "") for k, t in blocks]
    drop = _drop_site_ads([t for _, t in blocks])
    out = []
    for (kind, text), dropped in zip(blocks, drop):
        if kind != "empty":
            if not text or dropped:
                continue
        elif out and out[-1][0] == "empty":
            continue
        out.append((kind, text))
    while out and out[0][0] == "empty":
        out.pop(0)
    while out and out[-1][0] == "empty":
        out.pop()
    return out


def _chapter_like(text: str) -> bool:
    """Заголовок главы в книге без разметки (DOC/RTF без стилей): «Глава 3», «ЧАСТЬ ПЕРВАЯ», «Пролог»."""
    t = text.strip()
    if not t or len(t) > 60:
        return False
    low = t.lower()
    if re.match(r"^(глава|часть|книга|том|пролог|эпилог|интерлюдия|послесловие|предисловие)\b", low):
        return True
    if re.match(r"^[ivxlc]+\.?$", low) or re.match(r"^\d{1,3}\.?$", t):
        return True
    return t.isupper() and len(t) < 50 and bool(re.search(r"[А-ЯЁA-Z]{3}", t)) and not t.endswith(("!", "?", ","))


def _mark_plain_chapters(blocks):
    """Если в книге нет ни одного заголовка, ищем главы по виду строки."""
    if any(k == "title" for k, _ in blocks):
        return blocks
    return [("title", t) if k == "p" and _chapter_like(t) else (k, t) for k, t in blocks]


def _sniff_image_mime(data: bytes) -> Optional[str]:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# ═══════════════════════════════════════════════════════════════════════════
# HTML / XHTML / EPUB
# ═══════════════════════════════════════════════════════════════════════════

_HTML_SKIP = {"script", "style", "head", "title", "noscript", "nav", "header", "footer", "aside",
              "form", "button", "select", "svg", "math", "iframe", "object", "template"}
_HTML_HEAD = {"h1", "h2", "h3", "h4"}
_HTML_BLOCK = {"p", "div", "li", "ul", "ol", "dd", "dt", "dl", "blockquote", "pre", "section", "article",
               "main", "body", "table", "tr", "td", "th", "tbody", "thead", "figure", "figcaption",
               "h5", "h6", "address", "center", "hr", "html"}


class _Collector:
    def __init__(self):
        self.blocks, self.cur = [], []

    def flush(self):
        t = _norm("".join(self.cur))
        self.cur = []
        if t:
            self.blocks.append(("p", t))


def _visit_html(node, st: _Collector) -> None:
    tag = node.tag.lower().split("}")[-1] if isinstance(node.tag, str) else ""
    if not tag or tag in _HTML_SKIP:
        return
    if tag in _HTML_HEAD:
        st.flush()
        t = _norm(node.text_content())
        if t:
            st.blocks.append(("title", t))
        return
    if tag == "br":
        st.flush()
        return
    if tag == "hr":
        st.flush()
        st.blocks.append(("empty", ""))
        return
    if tag == "sup" and node.find(".//a") is not None:  # сноски вида [1]
        return
    is_block = tag in _HTML_BLOCK
    if is_block:
        st.flush()
    if node.text:
        st.cur.append(node.text)
    for ch in node:
        _visit_html(ch, st)
        if ch.tail:
            st.cur.append(ch.tail)
    if is_block:
        st.flush()


_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.S)
_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_\-]+)""", re.I)
_XML_ENC_RE = re.compile(rb"""<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9_\-]+)["']""", re.I)


def _decode_markup(data: bytes) -> str:
    """HTML/XHTML: верим объявленной кодировке, только если с ней текст читается нормально."""
    head = data[:4096]
    m = _META_CHARSET_RE.search(head) or _XML_ENC_RE.search(head)
    auto_text, _ = decode_text(data)
    if m:
        enc = m.group(1).decode("ascii", "ignore").lower()
        try:
            declared = data.decode(enc)
            if _score(declared[:200_000]) >= _score(auto_text[:200_000]):
                return repair_mojibake(declared)
        except (LookupError, UnicodeDecodeError):
            pass
    return auto_text


def _parse_html_doc(text: str):
    text = _XML_DECL_RE.sub("", text, count=1)
    try:
        return lxml_html.document_fromstring(text)
    except (etree.ParserError, ValueError):
        return None


def _html_blocks(doc) -> List[Tuple[str, str]]:
    st = _Collector()
    body = doc.find(".//body")
    _visit_html(body if body is not None else doc, st)
    st.flush()
    return st.blocks


def read_html(data: bytes) -> Dict:
    book = _new_book()
    doc = _parse_html_doc(_decode_markup(data))
    if doc is None:
        raise BookImportError("не удалось разобрать HTML")
    t = doc.find(".//title")
    if t is not None:
        book["title"] = _norm(t.text_content())
    for meta in doc.iter("meta"):
        if (meta.get("name") or "").lower() in ("author", "dc.creator"):
            book["author"] = _norm(meta.get("content") or "")
    book["blocks"] = _html_blocks(doc)
    return book


def read_epub(data: bytes) -> Dict:
    book = _new_book()
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BookImportError("файл EPUB повреждён (это не ZIP-архив)")
    names = set(z.namelist())

    def read(name):
        return z.read(name) if name in names else None

    opf_path = None
    container = read("META-INF/container.xml")
    if container:
        try:
            croot = etree.fromstring(container, _safe_xml())
            rf = croot.find(".//{*}rootfile")
            if rf is not None:
                opf_path = rf.get("full-path")
        except etree.XMLSyntaxError:
            pass
    if not opf_path or opf_path not in names:
        opf_path = next((n for n in names if n.lower().endswith(".opf")), None)
    if not opf_path:
        raise BookImportError("в EPUB нет описания книги (content.opf)")
    base_dir = os.path.dirname(opf_path)
    opf = etree.fromstring(z.read(opf_path), _safe_xml(recover=True))

    def first_text(xpath):
        el = opf.find(xpath)
        return _norm("".join(el.itertext())) if el is not None else ""

    book["title"] = first_text(".//{*}metadata/{*}title")
    book["author"] = first_text(".//{*}metadata/{*}creator")
    lang = first_text(".//{*}metadata/{*}language")
    if lang:
        book["lang"] = lang[:2].lower()

    def full(href):
        from urllib.parse import unquote
        return os.path.normpath(os.path.join(base_dir, unquote(href.split("#")[0]))).replace("\\", "/")

    manifest = {}
    for it in opf.iterfind(".//{*}manifest/{*}item"):
        manifest[it.get("id")] = {"href": full(it.get("href", "")), "type": it.get("media-type", ""),
                                  "props": it.get("properties", "")}

    # Обложка: properties="cover-image", <meta name="cover">, или картинка со словом cover
    cover_item = next((m for m in manifest.values() if "cover-image" in m["props"]), None)
    if not cover_item:
        meta = opf.find(".//{*}metadata/{*}meta[@name='cover']")
        if meta is not None and meta.get("content") in manifest:
            cover_item = manifest[meta.get("content")]
    if not cover_item:
        cover_item = next((m for m in manifest.values()
                           if m["type"].startswith("image/") and "cover" in m["href"].lower()), None)
    if cover_item and cover_item["href"] in names:
        img = z.read(cover_item["href"])
        mime = _sniff_image_mime(img)
        if mime:
            book["cover"] = (img, mime)

    spine = [manifest[i.get("idref")] for i in opf.iterfind(".//{*}spine/{*}itemref")
             if i.get("idref") in manifest and i.get("linear", "yes") != "no"]
    if not spine:
        spine = [m for m in manifest.values() if "html" in m["type"]]
    blocks = []
    for item in spine:
        if item["href"] not in names or "html" not in (item["type"] or "html"):
            continue
        doc = _parse_html_doc(_decode_markup(z.read(item["href"])))
        if doc is None:
            continue
        part = _html_blocks(doc)
        if part:
            blocks.extend(part)
            blocks.append(("empty", ""))
    book["blocks"] = blocks
    return book


# ═══════════════════════════════════════════════════════════════════════════
# DOCX
# ═══════════════════════════════════════════════════════════════════════════

def read_docx(data: bytes) -> Dict:
    book = _new_book()
    z = zipfile.ZipFile(io.BytesIO(data))
    try:
        root = etree.fromstring(z.read("word/document.xml"), _safe_xml())
    except KeyError:
        raise BookImportError("в DOCX нет текста документа (word/document.xml)")
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    heading_styles = set()
    try:
        styles = etree.fromstring(z.read("word/styles.xml"), _safe_xml())
        for s in styles.iter(W + "style"):
            name = s.find(W + "name")
            nm = (name.get(W + "val") if name is not None else "") or ""
            if re.match(r"(heading|title|заголовок|название)", nm, re.I):
                heading_styles.add(s.get(W + "styleId"))
    except (KeyError, etree.XMLSyntaxError):
        pass
    for p in root.iter(W + "p"):
        parts = []
        for el in p.iter(W + "t", W + "tab", W + "br", W + "cr"):
            parts.append(el.text or "" if el.tag == W + "t" else " ")
        text = "".join(parts)
        ppr = p.find(W + "pPr")
        is_head = False
        if ppr is not None:
            st = ppr.find(W + "pStyle")
            if st is not None and (st.get(W + "val") in heading_styles or
                                   re.match(r"(heading|title|заголовок)", st.get(W + "val") or "", re.I)):
                is_head = True
            ol = ppr.find(W + "outlineLvl")
            if ol is not None and (ol.get(W + "val") or "9").isdigit() and int(ol.get(W + "val")) < 4:
                is_head = True
        if _norm(text):
            book["blocks"].append(("title" if is_head else "p", text))
        else:
            book["blocks"].append(("empty", ""))
    try:
        core = etree.fromstring(z.read("docProps/core.xml"), _safe_xml())
        t = core.find(".//{http://purl.org/dc/elements/1.1/}title")
        a = core.find(".//{http://purl.org/dc/elements/1.1/}creator")
        book["title"] = _norm(t.text) if t is not None and t.text else ""
        book["author"] = _norm(a.text) if a is not None and a.text else ""
    except (KeyError, etree.XMLSyntaxError):
        pass
    book["blocks"] = _mark_plain_chapters(book["blocks"])
    return book


# ═══════════════════════════════════════════════════════════════════════════
# RTF
# ═══════════════════════════════════════════════════════════════════════════

_RTF_TOKEN = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z'])|([{}])|[\r\n]+|([^\\{}\r\n]+)")
_RTF_SKIP_DEST = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "headerl", "headerr", "headerf",
    "footer", "footerl", "footerr", "footerf", "footnote", "fldinst", "listtable", "listoverridetable",
    "revtbl", "rsidtbl", "generator", "xmlnstbl", "themedata", "colorschememapping", "latentstyles",
    "datastore", "mmathPr", "pgdsctbl", "filetbl", "bkmkstart", "bkmkend", "pnseclvl", "pntext", "pntxta",
    "pntxtb", "docvar", "private", "userprops", "nonshppict", "shpinst", "sp", "sn", "sv", "xe", "tc",
    "atnid", "atnauthor", "annotation", "atrfstart", "atrfend", "comment", "listtext", "wgrffmtfilter",
    "fchars", "lchars", "operator", "company", "doccomm", "keywords", "subject", "hlinkbase", "category",
    "manager", "passwordhash", "blipuid", "defchp", "defpap", "aftnsep", "aftnsepc", "ftnsep", "ftnsepc",
    "ftncn", "aftncn", "protusertbl", "background", "shp", "picprop",
}
_RTF_SYMBOLS = {"emdash": "—", "endash": "–", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
                "bullet": "•", "emspace": " ", "enspace": " ", "qmspace": " ", "tab": " ", "line": " ",
                "zwj": "", "zwnj": "", "cell": " "}
_CHARSET_CP = {0: None, 1: None, 2: "cp1252", 77: "mac_roman", 128: "cp932", 129: "cp949", 134: "gbk",
               136: "big5", 161: "cp1253", 162: "cp1254", 163: "cp1258", 177: "cp1255", 178: "cp1256",
               186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250", 255: "cp437"}


def read_rtf(data: bytes) -> Dict:
    book = _new_book()
    default_cp = "cp1252"
    m = re.search(rb"\\ansicpg(\d+)", data[:4096])
    if m:
        default_cp = "cp" + m.group(1).decode()
    elif re.search(rb"\\fcharset204", data[:20000]):
        default_cp = "cp1251"
    try:
        codecs.lookup(default_cp)
    except LookupError:
        default_cp = "cp1251"

    fonts: Dict[int, str] = {}
    heading_styles = set()
    for fm in re.finditer(rb"\\f(\d+)[^{};]*?\\fcharset(\d+)", data[:200000]):
        cp = _CHARSET_CP.get(int(fm.group(2)))
        if cp:
            fonts[int(fm.group(1))] = cp
    ss = data.find(b"{\\stylesheet", 0, 200000)
    if ss >= 0:
        # {\s1 \qc\snext0\b\f0\fs32  heading 1;}: имя стиля идёт после последнего управляющего слова
        for st in re.finditer(rb"\{(?:\\\*)?\\s(\d+)[ \\]([^{}]*?);\}", data[ss:ss + 60000]):
            tail = st.group(2).rsplit(b"\\", 1)[-1]
            nm = re.sub(r"^[a-z]+-?\d*\s?", "", tail.decode("latin-1")).strip().lower()
            if re.match(r"(heading|title)", nm):
                heading_styles.add(int(st.group(1)))

    paras: List[Tuple[str, str]] = []
    cur: List[str] = []
    byte_buf = bytearray()
    stack = []
    g = {"skip": False, "cp": default_cp, "uc": 1, "info": None}
    info: Dict[str, List[str]] = {"title": [], "author": []}
    para_head = False
    pending_skip = 0
    first_in_group = False

    def flush_bytes():
        if byte_buf:
            out = bytes(byte_buf).decode(g["cp"], errors="replace")
            (info[g["info"]] if g["info"] else cur).append(out)
            byte_buf.clear()

    def end_para():
        nonlocal para_head
        flush_bytes()
        text = "".join(cur)
        cur.clear()
        if _norm(text):
            paras.append(("title" if para_head else "p", text))
        else:
            paras.append(("empty", ""))

    for tok in _RTF_TOKEN.finditer(data):
        word, arg, hexb, sym, brace, text = tok.groups()
        if brace == b"{":
            flush_bytes()
            stack.append(dict(g))
            first_in_group = True
            continue
        if brace == b"}":
            flush_bytes()
            if stack:
                g = stack.pop()
            first_in_group = False
            pending_skip = 0
            continue
        was_first, first_in_group = first_in_group, False
        if g["skip"]:
            continue
        if word is not None:
            w = word.decode("ascii")
            n = int(arg) if arg is not None else None
            if was_first and w in ("title", "author") and stack and stack[-1].get("in_info"):
                flush_bytes()
                g["info"] = w
                continue
            if w == "info":
                g["in_info"] = True
                continue
            if g.get("in_info") and g["info"] is None:
                continue
            if w in _RTF_SKIP_DEST:
                flush_bytes()
                g["skip"] = True
                continue
            if w == "u" and n is not None:
                flush_bytes()
                (info[g["info"]] if g["info"] else cur).append(chr(n + 65536 if n < 0 else n))
                pending_skip = g["uc"]
                continue
            pending_skip = 0
            if w == "uc" and n is not None:
                g["uc"] = n
            elif w in ("par", "sect", "page", "row"):
                if not g["info"]:
                    end_para()
            elif w == "pard":
                para_head = False
            elif w == "s" and n is not None:
                para_head = n in heading_styles
            elif w == "outlinelevel" and n is not None:
                para_head = n < 4
            elif w == "f" and n is not None:
                flush_bytes()
                g["cp"] = fonts.get(n, default_cp)
            elif w in _RTF_SYMBOLS:
                flush_bytes()
                (info[g["info"]] if g["info"] else cur).append(_RTF_SYMBOLS[w])
            continue
        if hexb is not None:
            if g.get("in_info") and g["info"] is None:
                continue
            if pending_skip:
                pending_skip -= 1
                continue
            byte_buf.append(int(hexb, 16))
            continue
        if sym is not None:
            if sym == b"*":
                if was_first:
                    flush_bytes()
                    g["skip"] = True
                continue
            if g.get("in_info") and g["info"] is None:
                continue
            flush_bytes()
            ch = {b"~": "\u00a0", b"-": "", b"_": "-", b"\\": "\\", b"{": "{", b"}": "}"}.get(sym)
            if ch is None and sym in (b"\n", b"\r"):
                if not g["info"]:
                    end_para()
                continue
            if ch is not None:
                (info[g["info"]] if g["info"] else cur).append(ch)
            continue
        if text is not None:
            if g.get("in_info") and g["info"] is None:
                continue
            if pending_skip:
                cut = min(pending_skip, len(text))
                text = text[cut:]
                pending_skip -= cut
            byte_buf.extend(text)
    end_para()
    book["title"] = _norm("".join(info["title"]))
    book["author"] = _norm("".join(info["author"]))
    book["blocks"] = _mark_plain_chapters(paras)
    return book


# ═══════════════════════════════════════════════════════════════════════════
# DOC (Word 97-2003): свой маленький читатель OLE-контейнера и таблицы кусков текста
# ═══════════════════════════════════════════════════════════════════════════

class _Ole:
    """Минимальный читатель Compound File Binary (как olefile, только чтение потоков)."""
    FREESECT, ENDOFCHAIN = 0xFFFFFFFF, 0xFFFFFFFE

    def __init__(self, data: bytes):
        if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise BookImportError("это не документ Word (нет подписи OLE)")
        self.data = data
        self.ssz = 1 << struct.unpack_from("<H", data, 0x1E)[0]
        self.mssz = 1 << struct.unpack_from("<H", data, 0x20)[0]
        n_fat = struct.unpack_from("<I", data, 0x2C)[0]
        dir_start = struct.unpack_from("<I", data, 0x30)[0]
        self.cutoff = struct.unpack_from("<I", data, 0x38)[0]
        minifat_start = struct.unpack_from("<I", data, 0x3C)[0]
        difat_start = struct.unpack_from("<I", data, 0x44)[0]
        n_difat = struct.unpack_from("<I", data, 0x48)[0]
        difat = [x for x in struct.unpack_from("<109I", data, 0x4C) if x < 0xFFFFFFFA]
        sec = difat_start
        for _ in range(n_difat):
            if sec >= 0xFFFFFFFA:
                break
            vals = struct.unpack_from(f"<{self.ssz // 4}I", self._sector(sec))
            difat.extend(v for v in vals[:-1] if v < 0xFFFFFFFA)
            sec = vals[-1]
        fat = bytearray()
        for s in difat[:n_fat]:
            fat += self._sector(s)
        self.fat = struct.unpack(f"<{len(fat) // 4}I", bytes(fat))
        dir_data = self._chain(dir_start)
        self.entries = {}
        root = None
        for off in range(0, len(dir_data) - 127, 128):
            name_len = struct.unpack_from("<H", dir_data, off + 0x40)[0]
            name = dir_data[off:off + max(0, name_len - 2)].decode("utf-16-le", errors="ignore")
            etype = dir_data[off + 0x42]
            start, size = struct.unpack_from("<II", dir_data, off + 0x74)
            if etype == 5:
                root = (start, size)
            elif etype == 2:
                self.entries[name] = (start, size)
        self.ministream = self._chain(root[0])[:root[1]] if root else b""
        mf = self._chain(minifat_start) if minifat_start < 0xFFFFFFFA else b""
        self.minifat = struct.unpack(f"<{len(mf) // 4}I", mf) if mf else ()

    def _sector(self, n: int) -> bytes:
        off = (n + 1) * self.ssz
        return self.data[off:off + self.ssz]

    def _chain(self, start: int) -> bytes:
        out, sec, seen = bytearray(), start, set()
        while sec < 0xFFFFFFFA and sec not in seen and sec < len(self.fat):
            seen.add(sec)
            out += self._sector(sec)
            sec = self.fat[sec]
        return bytes(out)

    def stream(self, name: str) -> Optional[bytes]:
        if name not in self.entries:
            return None
        start, size = self.entries[name]
        if size < self.cutoff:
            out, sec, seen = bytearray(), start, set()
            while sec < 0xFFFFFFFA and sec not in seen and sec < len(self.minifat):
                seen.add(sec)
                out += self.ministream[sec * self.mssz:(sec + 1) * self.mssz]
                sec = self.minifat[sec]
            return bytes(out[:size])
        return self._chain(start)[:size]


def _word_clean(raw: str) -> List[Tuple[str, str]]:
    """Служебные символы Word: поля \x13 код \x14 результат \x15, абзацы \r, ячейки \x07."""
    out, depth_code, chars = [], [], []
    for ch in raw:
        o = ord(ch)
        if o == 0x13:
            depth_code.append(True)
            continue
        if o == 0x14:
            if depth_code:
                depth_code[-1] = False
            continue
        if o == 0x15:
            if depth_code:
                depth_code.pop()
            continue
        if depth_code and depth_code[-1]:
            continue
        if ch in "\r\x0c\x0b":
            out.append("".join(chars))
            chars = []
        elif o == 0x07 or ch == "\t":
            chars.append(" ")
        elif o == 0x1e:
            chars.append("-")
        elif o == 0x1f:
            continue
        elif o >= 0x20:
            chars.append(ch)
    out.append("".join(chars))
    return [("p", t) if _norm(t) else ("empty", "") for t in out]


def read_doc(data: bytes) -> Dict:
    if data.lstrip()[:5] == b"{\\rtf":  # многие сайты отдают RTF с расширением .doc
        return read_rtf(data)
    if data[:2] == b"PK":
        return read_docx(data)
    if data.lstrip()[:1] == b"<":
        return read_html(data)
    book = _new_book()
    ole = _Ole(data)
    wd = ole.stream("WordDocument")
    if not wd or len(wd) < 0x200:
        raise BookImportError("в DOC нет основного текста (WordDocument)")
    ident, nfib = struct.unpack_from("<HH", wd, 0)
    flags = struct.unpack_from("<H", wd, 0x0A)[0]
    if flags & 0x0100:
        raise BookImportError("документ Word защищён паролем")
    if nfib < 101:  # Word 6/95: текст лежит одним куском в однобайтной кодировке
        fc_min, fc_mac = struct.unpack_from("<II", wd, 0x18)
        raw, _ = decode_text(wd[fc_min:fc_mac])
        book["blocks"] = _mark_plain_chapters(_word_clean(raw))
        return book
    table = ole.stream("1Table" if flags & 0x0200 else "0Table")
    ccp_text = struct.unpack_from("<i", wd, 0x4C)[0]
    fc_clx, lcb_clx = struct.unpack_from("<II", wd, 0x1A2)
    if not table or lcb_clx == 0 or fc_clx + lcb_clx > len(table):
        raise BookImportError("не удалось найти текст в DOC (нет таблицы кусков)")
    clx = table[fc_clx:fc_clx + lcb_clx]
    pos = 0
    while pos < len(clx) and clx[pos] == 0x01:  # Prc: пропускаем форматирование
        pos += 3 + struct.unpack_from("<H", clx, pos + 1)[0]
    if pos >= len(clx) or clx[pos] != 0x02:
        raise BookImportError("не удалось разобрать структуру DOC")
    lcb = struct.unpack_from("<I", clx, pos + 1)[0]
    plc = clx[pos + 5:pos + 5 + lcb]
    n = (lcb - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}i", plc, 0)
    parts, total = [], 0
    for i in range(n):
        if total >= ccp_text > 0:
            break
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * i + 2)[0]
        count = cps[i + 1] - cps[i]
        if ccp_text > 0:
            count = min(count, ccp_text - total)
        if count <= 0:
            continue
        if fc & 0x40000000:
            off = (fc & 0x3FFFFFFF) // 2
            parts.append(wd[off:off + count].decode("cp1252", errors="replace"))
        else:
            parts.append(wd[fc:fc + 2 * count].decode("utf-16-le", errors="replace"))
        total += count
    book["blocks"] = _mark_plain_chapters(_word_clean("".join(parts)))
    summary = ole.stream("\x05SummaryInformation")
    if summary:
        book["title"], book["author"] = _ole_summary(summary)
    return book


def _ole_summary(data: bytes) -> Tuple[str, str]:
    """Название (PID 2) и автор (PID 4) из SummaryInformation."""
    try:
        off = struct.unpack_from("<I", data, 0x2C)[0]
        n_props = struct.unpack_from("<I", data, off + 4)[0]
        res, cp = {}, "cp1252"
        props = [struct.unpack_from("<II", data, off + 8 + 8 * i) for i in range(n_props)]
        for pid, poff in props:
            if pid == 1:
                code = struct.unpack_from("<H", data, off + poff + 4)[0]
                cp = "utf-8" if code == 65001 else ("utf-16-le" if code == 1200 else f"cp{code}")
        for pid, poff in props:
            if pid in (2, 4):
                vt, = struct.unpack_from("<I", data, off + poff)
                ln = struct.unpack_from("<I", data, off + poff + 4)[0]
                raw = data[off + poff + 8: off + poff + 8 + (ln * 2 if vt == 0x1F else ln)]
                txt = raw.decode("utf-16-le" if vt == 0x1F else cp, errors="replace").split("\x00")[0]
                res[pid] = _norm(txt)
        return res.get(2, ""), res.get(4, "")
    except Exception:
        return "", ""


# ═══════════════════════════════════════════════════════════════════════════
# FB2: проверка и исправление кодировки
# ═══════════════════════════════════════════════════════════════════════════

def _fb2_body_text(root) -> str:
    parts = []
    for body in root.iter("{%s}body" % FB2_NS, "body"):
        if body.get("name") in ("notes", "footnotes"):
            continue
        parts.append(" ".join(body.itertext()))
    return "\n".join(parts)


def fix_fb2(data: bytes) -> Tuple[bytes, Optional[str]]:
    """Возвращает (байты FB2 в рабочем виде, заметка). Бросает BookImportError, если текст испорчен."""
    candidates = []
    parser = etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True)
    try:
        root = etree.fromstring(data, parser)
        candidates.append((data, root, None))
    except etree.XMLSyntaxError:
        pass
    text, enc = decode_text(data)
    fixed_text = _XML_DECL_RE.sub("", text, count=1)
    fixed = ('<?xml version="1.0" encoding="UTF-8"?>\n' + fixed_text.lstrip()).encode("utf-8")
    try:
        root2 = etree.fromstring(fixed, etree.XMLParser(huge_tree=True, recover=True, resolve_entities=False,
                                                        no_network=True))
        if root2 is not None:
            candidates.append((fixed, root2, f"кодировка FB2 исправлена ({enc} -> UTF-8)"))
    except etree.XMLSyntaxError:
        pass
    if not candidates:
        raise BookImportError("FB2 повреждён: это не XML")
    best = max(candidates, key=lambda c: _score(_fb2_body_text(c[1])[:200_000]))
    out_bytes, root, note = best
    problem = text_problem(_fb2_body_text(root))
    if problem:
        raise BookImportError(problem)
    # Рекламные абзацы сайтов-библиотек в тексте книги
    paras = [p for body in root.iter("{%s}body" % FB2_NS, "body") if body.get("name") not in ("notes", "footnotes")
             for p in body.iter("{%s}p" % FB2_NS, "p")]
    drop = _drop_site_ads([_norm("".join(p.itertext())) for p in paras])
    removed = 0
    for p, d in zip(paras, drop):
        if d and p.getparent() is not None:
            p.getparent().remove(p)
            removed += 1
    if removed:
        out_bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
        note = "; ".join(filter(None, [note, f"убраны строки рекламы, ссылок и титров: {removed}"]))
    return out_bytes, note


# ═══════════════════════════════════════════════════════════════════════════
# Запись FB2
# ═══════════════════════════════════════════════════════════════════════════

def write_fb2(book: Dict, path: str) -> None:
    E = lambda tag: "{%s}%s" % (FB2_NS, tag)
    root = etree.Element(E("FictionBook"), nsmap={None: FB2_NS, "l": XLINK_NS})
    desc = etree.SubElement(root, E("description"))
    ti = etree.SubElement(desc, E("title-info"))
    etree.SubElement(ti, E("genre")).text = "prose"
    author = etree.SubElement(ti, E("author"))
    names = (book.get("author") or "").split()
    if len(names) >= 2:
        etree.SubElement(author, E("first-name")).text = " ".join(names[:-1])
        etree.SubElement(author, E("last-name")).text = names[-1]
    elif names:
        etree.SubElement(author, E("last-name")).text = names[0]
    else:
        etree.SubElement(author, E("nickname")).text = "Неизвестный автор"
    etree.SubElement(ti, E("book-title")).text = book.get("title") or os.path.splitext(os.path.basename(path))[0]
    if book.get("cover"):
        cp = etree.SubElement(ti, E("coverpage"))
        etree.SubElement(cp, E("image")).set("{%s}href" % XLINK_NS, "#cover.img")
    etree.SubElement(ti, E("lang")).text = book.get("lang") or "ru"
    di = etree.SubElement(desc, E("document-info"))
    etree.SubElement(di, E("program-used")).text = "Lenin Audio Books book_import"

    body = etree.SubElement(root, E("body"))
    section = None
    for kind, text in book["blocks"]:
        if kind == "title":
            section = etree.SubElement(body, E("section"))
            t = etree.SubElement(section, E("title"))
            etree.SubElement(t, E("p")).text = text
            continue
        if section is None:
            section = etree.SubElement(body, E("section"))
        if kind == "empty":
            etree.SubElement(section, E("empty-line"))
        else:
            etree.SubElement(section, E("p")).text = text
    if section is None:
        etree.SubElement(body, E("section"))
    if book.get("cover"):
        import base64
        img, mime = book["cover"]
        b = etree.SubElement(root, E("binary"), id="cover.img")
        b.set("content-type", mime)
        b.text = base64.b64encode(img).decode("ascii")
    with open(path, "wb") as f:
        f.write(etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True))


# ═══════════════════════════════════════════════════════════════════════════
# Главная функция
# ═══════════════════════════════════════════════════════════════════════════

def book_base_name(filename: str) -> str:
    """«Книга - royallib.com.txt.zip» -> «Книга - royallib.com» (снимает и .zip, и формат)."""
    name = os.path.basename(filename)
    for _ in range(2):
        root, ext = os.path.splitext(name)
        if ext.lower() in SUPPORTED_EXTS:
            name = root
    return name.strip() or "book"


def _detect_kind(name: str, data: bytes) -> str:
    ext = os.path.splitext(name)[1].lower()
    head = data[:2048].lstrip()
    if data[:2] == b"PK":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            names = z.namelist()
            if "mimetype" in names and z.read("mimetype").strip() == b"application/epub+zip":
                return "epub"
            if any(n.lower().endswith(".opf") for n in names) and ext == ".epub":
                return "epub"
            if "word/document.xml" in names:
                return "docx"
            return "zip"
        except zipfile.BadZipFile:
            raise BookImportError("архив повреждён")
    if head[:5] == b"{\\rtf":
        return "rtf"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "doc"
    if b"<FictionBook" in data[:4096] or ext == ".fb2":
        return "fb2"
    if ext in (".html", ".htm", ".xhtml") or re.match(rb"(<\?xml[^>]*>\s*)?(<!doctype html|<html)", head[:300], re.I):
        return "html"
    if ext in (".doc", ".rtf", ".epub", ".docx"):
        return ext[1:]
    return "txt"


def _from_zip(data: bytes) -> Tuple[str, bytes, Optional[bytes]]:
    """Достаёт из архива файл книги (по приоритету форматов) и обложку, если есть."""
    z = zipfile.ZipFile(io.BytesIO(data))
    infos = [i for i in z.infolist() if not i.is_dir() and not os.path.basename(i.filename).startswith(".")
             and "__MACOSX" not in i.filename]
    if sum(i.file_size for i in infos) > _MAX_UNPACKED:
        raise BookImportError("архив слишком большой (больше 300 МБ после распаковки)")
    books = [i for i in infos if os.path.splitext(i.filename)[1].lower() in _ZIP_PRIORITY]
    if not books:
        raise BookImportError(f"в архиве нет книги (поддерживаются: {SUPPORTED_HINT})")
    books.sort(key=lambda i: (_ZIP_PRIORITY.index(os.path.splitext(i.filename)[1].lower()), -i.file_size))
    pick = books[0]
    cover = None
    imgs = [i for i in infos if os.path.splitext(i.filename)[1].lower() in (".jpg", ".jpeg", ".png")]
    imgs.sort(key=lambda i: (0 if "cover" in i.filename.lower() or "облож" in i.filename.lower() else 1, -i.file_size))
    if imgs:
        cover = z.read(imgs[0])
    raw_name = pick.filename
    if not (pick.flag_bits & 0x800):  # имя в архиве без флага UTF-8: обычно cp866 (Windows)
        try:
            raw_name = pick.filename.encode("cp437").decode("cp866")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return os.path.basename(raw_name), z.read(pick), cover


def _save_cover(img: bytes, path: str) -> bool:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(img))
        im = im.convert("RGB")
        im.thumbnail((1000, 1000))
        im.save(path, "JPEG", quality=90)
        return True
    except Exception:
        if _sniff_image_mime(img) == "image/jpeg":
            with open(path, "wb") as f:
                f.write(img)
            return True
    return False


def import_book(src_path: str, input_dir: str, output_dir: str, display_name: Optional[str] = None) -> Dict:
    """
    Готовит книгу к работе. src_path: файл, как его прислали. display_name: исходное имя файла.
    Возвращает {"path": путь к .fb2/.txt в input_dir, "format": исходный формат, "notes": [...]}.
    """
    os.makedirs(input_dir, exist_ok=True)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    name = display_name or os.path.basename(src_path)
    with open(src_path, "rb") as f:
        data = f.read()
    if not data.strip():
        raise BookImportError("файл пустой")
    base = book_base_name(name)
    notes: List[str] = []
    kind = _detect_kind(name, data)
    cover_from_zip = None
    if kind == "zip":
        inner_name, data, cover_from_zip = _from_zip(data)
        kind = _detect_kind(inner_name, data)
        if kind == "zip":
            raise BookImportError("в архиве ещё один архив, распакуй его и пришли книгу")
        notes.append(f"из архива взят файл «{inner_name}»")
    fmt = kind.upper()

    if kind == "fb2":
        out_path = os.path.join(input_dir, base + ".fb2")
        fixed, note = fix_fb2(data)
        if note:
            notes.append(note)
        _write_if_needed(out_path, fixed, src_path)
        if cover_from_zip:  # своя обложка FB2, если есть, при разметке перезапишет эту
            _save_cover(cover_from_zip, os.path.join(output_dir, base + "_cover.jpg"))
        return {"path": out_path, "format": fmt, "notes": notes}

    if kind == "txt":
        text, enc = decode_text(data)
        real_enc = enc.replace("+repaired", "")
        if real_enc != "utf-8":
            notes.append(f"кодировка {real_enc} переведена в UTF-8")
        if enc.endswith("+repaired"):
            notes.append("исправлены «кракозябры»: текст раньше был перекодирован неправильно")
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x85", "\n").replace(" ", "\n")
        lines = text.split("\n")
        drop = _drop_site_ads(lines)
        kept = [l for l, d in zip(lines, drop) if not d]
        if len(kept) < len(lines):
            notes.append(f"убраны строки рекламы, ссылок и титров: {len(lines) - len(kept)}")
        text = "\n".join(kept).strip("\n") + "\n"
        problem = text_problem(text)
        if not problem and real_enc in _CYR_CANDIDATES and looks_unreadable(text):
            problem = "не удалось определить кодировку файла: текст не похож на русский. Пришли книгу в другом формате"
        if problem:
            raise BookImportError(problem)
        out_path = os.path.join(input_dir, base + ".txt")
        _write_if_needed(out_path, text.encode("utf-8"), src_path)
        if cover_from_zip:
            _save_cover(cover_from_zip, os.path.join(output_dir, base + "_cover.jpg"))
        return {"path": out_path, "format": fmt, "notes": notes}

    readers = {"epub": read_epub, "docx": read_docx, "doc": read_doc, "rtf": read_rtf, "html": read_html}
    try:
        book = readers[kind](data)
    except BookImportError:
        raise
    except Exception as e:
        raise BookImportError(f"не удалось прочитать {fmt}: {type(e).__name__}: {e}")
    before = sum(1 for k, _ in book["blocks"] if k != "empty")
    book["blocks"] = _mark_plain_chapters(_clean_blocks(book["blocks"]))
    dropped = before - sum(1 for k, _ in book["blocks"] if k != "empty")
    if dropped:
        notes.append(f"убраны строки рекламы, ссылок и титров: {dropped}")
    if book["title"] and _is_site_ad(book["title"]):
        book["title"] = ""
    problem = text_problem("\n".join(t for _, t in book["blocks"]))
    if problem:
        raise BookImportError(problem)
    for key in ("title", "author"):
        if book[key] and text_problem(book[key] * 10):  # битое название не пишем в метаданные
            book[key] = ""
    if not book["cover"] and cover_from_zip and _sniff_image_mime(cover_from_zip):
        book["cover"] = (cover_from_zip, _sniff_image_mime(cover_from_zip))
    if not book["title"]:
        book["title"] = re.sub(r"\s*-\s*royallib\.(com|ru)$", "", base, flags=re.I)
    out_path = os.path.join(input_dir, base + ".fb2")
    tmp = out_path + ".tmp"
    write_fb2(book, tmp)
    os.replace(tmp, out_path)
    titles = sum(1 for k, _ in book["blocks"] if k == "title")
    notes.append(f"{fmt} переведён в FB2: глав {titles}, абзацев {sum(1 for k, _ in book['blocks'] if k == 'p')}")
    return {"path": out_path, "format": fmt, "notes": notes}


def _write_if_needed(out_path: str, content: bytes, src_path: str) -> None:
    if os.path.abspath(out_path) == os.path.abspath(src_path):
        with open(src_path, "rb") as f:
            if f.read() == content:
                return
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(content)
    os.replace(tmp, out_path)


if __name__ == "__main__":
    import sys
    import tempfile
    for p in sys.argv[1:]:
        d = tempfile.mkdtemp(prefix="lb_import_")
        try:
            r = import_book(p, d, d)
            print(f"OK  {p} -> {r['path']} [{r['format']}] {'; '.join(r['notes'])}")
        except BookImportError as e:
            print(f"ERR {p}: {e}")
