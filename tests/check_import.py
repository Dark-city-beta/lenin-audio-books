"""Проверка приёма книг: кодировки, форматы, испорченные файлы (запуск: venv/bin/python3 tests/check_import.py).
Все образцы делаются в памяти, внешние файлы не нужны. Печатает OK/FAIL по каждому случаю."""
import io
import atexit, shutil
import os
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from src.book_import import import_book, BookImportError, decode_text  # noqa: E402
from src.parser_fb2 import parse_fb2, extract_fb2_metadata  # noqa: E402

TEXT = ("Спасибо, что скачали книгу в бесплатной электронной библиотеке Royallib.com: https://royallib.com\n"
        "Приятного чтения!\n\n"
        "Глава 1\n\n"
        "  Утро выдалось холодным. Пётр Иванович вышел на крыльцо и долго смотрел на дорогу.\n"
        "  — Ты слышал? — спросила Анна.\n"
        "  — Слышал, — ответил он. — Пора собираться в путь, ждать больше нечего.\n\n"
        "Глава 2\n\n"
        "  Дорога шла через лес, и к вечеру они добрались до реки «Быстрая».\n")
WANT = "Пётр Иванович вышел на крыльцо"
fails = 0


def check(name, ok, info=""):
    global fails
    fails += 0 if ok else 1
    print(f"{'OK  ' if ok else 'FAIL'} {name} {info}")


def run(name, filename, data, expect_error=False):
    d = tempfile.mkdtemp(prefix="lb_check_")
    atexit.register(shutil.rmtree, d, True)  # не оставлять папки в /tmp
    src = os.path.join(d, filename)
    with open(src, "wb") as f:
        f.write(data)
    try:
        r = import_book(src, d, d)
    except BookImportError as e:
        check(name, expect_error, f"-> отказ: {str(e)[:70]}")
        return None
    if expect_error:
        check(name, False, f"-> ожидался отказ, а получилось {r['path']}")
        return None
    with open(r["path"], "rb") as f:
        out = f.read().decode("utf-8")
    if r["path"].endswith(".fb2"):
        out = " ".join(p["text"] for p in parse_fb2(r["path"]))
    good = WANT in out and "royallib" not in out.lower() and "Приятного чтения" not in out
    check(name, good, f"-> {os.path.basename(r['path'])}: {'; '.join(r['notes'])}"[:150])
    return r


u = TEXT.encode("utf-8")
run("txt utf-8", "a.txt", u)
run("txt utf-8 BOM", "a.txt", b"\xef\xbb\xbf" + u)
run("txt cp1251", "a.txt", TEXT.encode("cp1251"))
run("txt koi8-r", "a.txt", TEXT.replace("«", '"').replace("»", '"').replace("—", "-").encode("koi8_r"))
run("txt cp866", "a.txt", TEXT.replace("«", '"').replace("»", '"').replace("—", "-").encode("cp866"))
run("txt utf-16 BOM", "a.txt", TEXT.encode("utf-16"))
run("txt utf-16le без BOM", "a.txt", TEXT.encode("utf-16-le"))
run("txt кракозябры (UTF-8 прочитан как cp1251)", "a.txt", u.decode("cp1251", errors="replace").encode("utf-8"))
run("txt случайные байты", "a.txt", os.urandom(4000), expect_error=True)
run("txt знаки � вместо букв", "a.txt", ("�" * 6 + " ") .encode("utf-8") * 300, expect_error=True)
run("txt пустой", "a.txt", b"   \n  ", expect_error=True)

paras = [p.strip() for p in TEXT.split("\n") if p.strip()]
html = ("<html><head><meta charset='windows-1251'><title>Тест</title><meta name='author' content='Иван Петров'></head><body>"
        + "".join(f"<h2>{p}</h2>" if p.startswith("Глава") else f"<p>{p}</p>" for p in paras) + "</body></html>")
run("html windows-1251", "a.html", html.encode("cp1251"))
rtf_body = "".join(("\\par " if i else "") + "".join(f"\\u{ord(c)}?" if ord(c) > 127 else c for c in p)
                   for i, p in enumerate(paras))
run("rtf \\uN", "a.rtf", ("{\\rtf1\\ansi\\ansicpg1251 " + rtf_body + "\\par}").encode("ascii"))
rtf_hex = "".join(("\\par " if i else "") + "".join(f"\\'{b:02x}" if b > 127 else chr(b) for b in p.encode("cp1251"))
                  for i, p in enumerate(paras))
run("rtf \\'hh cp1251", "a.rtf", ("{\\rtf1\\ansi\\ansicpg1251 " + rtf_hex + "\\par}").encode("ascii"))
run("rtf с расширением .doc", "a.doc", ("{\\rtf1\\ansi\\ansicpg1251 " + rtf_hex + "\\par}").encode("ascii"))

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("mimetype", "application/epub+zip")
    z.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
               '<rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
    z.writestr("OEBPS/content.opf", '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<metadata><dc:title>Тест EPUB</dc:title><dc:creator>Иван Петров</dc:creator></metadata>'
               '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
               '<spine><itemref idref="c1"/></spine></package>')
    z.writestr("OEBPS/c1.xhtml", '<?xml version="1.0" encoding="UTF-8"?>' + html.replace("windows-1251", "utf-8"))
r = run("epub", "a.epub", buf.getvalue())
if r:
    meta = extract_fb2_metadata(r["path"])
    check("epub: название и автор", meta["title"] == "Тест EPUB" and meta["author"] == "Иван Петров", str(meta))

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("Книга.txt", TEXT.encode("cp1251"))
    z.writestr("Перейти на сайт.url", "[InternetShortcut]\nURL=https://royallib.com/\n")
run("zip с txt cp1251 внутри (как royallib)", "Книга - royallib.com.txt.zip", buf.getvalue())

fb2_bad = ('<?xml version="1.0" encoding="UTF-8"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
           '<body><section>' + "".join(f"<p>{p}</p>" for p in paras) + '</section></body></FictionBook>').encode("cp1251")
run("fb2 объявлен UTF-8, а внутри cp1251", "a.fb2", fb2_bad)
fb2_broken = fb2_bad.decode("cp1251").encode("utf-8").decode("utf-8")
fb2_broken = "".join("�" if "а" <= c.lower() <= "я" else c for c in fb2_broken).encode("utf-8")
run("fb2 после calibre (знаки �)", "a.fb2", fb2_broken, expect_error=True)

buf = io.BytesIO()
xxe = ('<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
       '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
       '<metadata><dc:title>&x;</dc:title></metadata><manifest><item id="c1" href="c1.xhtml" '
       'media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c1"/></spine></package>')
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("mimetype", "application/epub+zip")
    z.writestr("OEBPS/content.opf", xxe)
    z.writestr("OEBPS/c1.xhtml", html.replace("windows-1251", "utf-8"))
r = run("epub с внешней сущностью (XXE)", "x.epub", buf.getvalue())
if r:
    with open("/etc/hostname") as f:
        host = f.read().strip()
    title = extract_fb2_metadata(r["path"])["title"]
    check("XXE: файл сервера не попал в книгу", host not in title, repr(title))

enc = decode_text("Привет, мир. Ёжик в тумане. ".encode("cp1251") * 20)[1]
check("короткий текст cp1251 не путается с Mac", enc == "cp1251", enc)
enc = decode_text("Привет, мир. ".encode("cp1251") * 20)[1]
check("повтор без пробела на стыке", enc == "cp1251", enc)

# Титры любительских переводов и строки-ссылки не озвучиваем (каталог Warhammer, 12.12.2026), текст книги не трогаем
from src.book_import import _is_site_ad  # noqa: E402
for line, want in [("Вёрстка и оформление: Urbasian", True), ("Перевод: Йорик (https://vk.com/club1)", True),
                   ("Перевод выполнен командой телеграм-канала", True), ("Технические редакторы Йорик, Сай", True),
                   ("Переводчик – Евгений К.", True), ("Редактура, форматирование: Сай", True),
                   ("https://t.me/warhammer_books", True), ("wiki.warpfrog.wtf", True),
                   ("Источник: https://wiki.warpfrog.wtf/", True),
                   ("Перевод — дело тонкое, сказал магос.", False), ("Перевод занял у астропата три дня.", False),
                   ("Источник: Кодекс Астартес, том третий", False), ("- Редактор? - переспросил он.", False)]:
    check(f"титры и ссылки: {line!r}", _is_site_ad(line) == want)
print("ИТОГ:", "все проверки пройдены" if not fails else f"ошибок: {fails}")
sys.exit(1 if fails else 0)
