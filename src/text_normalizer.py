"""
Lenin Audio Books: нормализация текста перед синтезом.

Silero не читает цифры (молча пропускает их) и не раскрывает сокращения, поэтому
здесь всё это переводится в слова:
1. Авторские ударения (U+0301) превращаются в '+' перед гласной.
2. Сокращения: «т. е.», «и т. д.», «до н. э.», «г-н», «см.», «напр.».
3. Числа словами с согласованием по-русски:
   даты («5 мая 1812 г.», «05.12.2026»), годы и века («в 1812 году», «в XIX в.»),
   римские номера при словах («Глава IV», «Петра I»), порядковые («2-й этаж», «в 90-е»),
   число с единицей («5 ч. 30 мин.», «3 тыс. руб.», «50%», «3,5 км»), «стр. 25», «№ 5»,
   время «10:30», падеж по предлогу («около 5 км» -> «около пяти километров»).
   Оставшиеся цифры читаются количественным числительным, чтобы ничего не выпало.
4. Сокращения перед именами: «г. Москва», «ул. Ленина», «им. Пушкина», «св. Петра».
5. Контекстные ударения частых омографов.
"""

import re
from functools import lru_cache
from typing import Optional

try:
    from num2words import num2words
except ImportError:
    num2words = None


# ═══════════════════════════════════════════════════════════════════════════
# Морфология (pymorphy3) и числительные
# ═══════════════════════════════════════════════════════════════════════════

_MORPH = None


def _morph():
    global _MORPH
    if _MORPH is None:
        try:
            import pymorphy3
            _MORPH = pymorphy3.MorphAnalyzer()
        except Exception:
            _MORPH = False
    return _MORPH or None


_CASE_NORM = {"gen1": "gent", "gen2": "gent", "loc1": "loct", "loc2": "loct", "acc2": "accs", "voct": "nomn"}

_PREP_CASE = {}
for _w in ("без до из изо от ото около после у для кроме вокруг против среди свыше более менее "
           "больше меньше с со возле мимо вместо накануне "
           # составные: в течение, на протяжении, в возрасте, в количестве, в пределах ...
           "течение продолжение протяжении возрасте количестве размере пределах").split():
    _PREP_CASE[_w] = "gent"
for _w in "к ко благодаря согласно".split():
    _PREP_CASE[_w] = "datv"
for _w in "о об обо при".split():
    _PREP_CASE[_w] = "loct"
for _w in "между перед передо над надо".split():
    _PREP_CASE[_w] = "ablt"
for _w in "в во на за через про под по".split():
    _PREP_CASE[_w] = "accs"

_MONTHS_GEN = ("января февраля марта апреля мая июня июля августа сентября "
               "октября ноября декабря").split()

_PREV_WORD_RE = re.compile(r"([А-Яа-яЁё+]+)\.?[  ]+$")
_NEXT_WORD_RE = re.compile(r"[  ]+([А-Яа-яЁё+]+)")


def _prev_word(s: str, pos: int) -> str:
    m = _PREV_WORD_RE.search(s[max(0, pos - 30):pos])
    return m.group(1).replace("+", "") if m else ""


def _next_word(s: str, pos: int) -> str:
    m = _NEXT_WORD_RE.match(s, pos)
    return m.group(1).replace("+", "") if m else ""


def _prep_case(s: str, pos: int, default: Optional[str] = "nomn", place: bool = False) -> Optional[str]:
    """Падеж по предлогу перед позицией. place=True: «в/на» требуют предложного (в доме, на странице)."""
    w = _prev_word(s, pos).lower()
    if place and w in ("в", "во", "на"):
        return "loct"
    return _PREP_CASE.get(w, default)


@lru_cache(maxsize=20000)
def _noun_info(word: str):
    """Падеж, число, род и одушевлённость слова, если это существительное (первый разбор)."""
    m = _morph()
    if not m or not word:
        return None
    p = m.parse(word.replace("+", "").lower())[0]
    if p.tag.POS != "NOUN":
        return None
    gender = p.tag.gender
    if "ms-f" in p.tag:
        gender = "femn"  # «глава», «сирота»: для глав книги нужен женский род
    if gender is None:
        lemma = p.inflect({"sing", "nomn"})
        gender = lemma.tag.gender if lemma else None
    return {"case": _CASE_NORM.get(p.tag.case, p.tag.case) or "nomn",
            "number": p.tag.number or "sing",
            "gender": gender or "masc",
            "anim": p.tag.animacy,
            "name": any(t in p.tag for t in ("Name", "Surn", "Patr"))}


@lru_cache(maxsize=2000)
def _noun_parse(lemma: str):
    m = _morph()
    if not m:
        return None
    for p in m.parse(lemma):
        if p.tag.POS == "NOUN" and p.normal_form == lemma:
            return p
    return m.parse(lemma)[0]


_NOUN_FIXED = {
    ("человек", "gent", "plur"): "человек",      # пять человек, а не «людей»
    ("грамм", "gent", "plur"): "граммов",         # литературная норма
    ("килограмм", "gent", "plur"): "килограммов",
    ("год", "loct", "sing"): "году",              # в году, а не «в годе»
}


def _inflect_noun(lemma: str, tags) -> str:
    for (l, case, num), form in _NOUN_FIXED.items():
        if l == lemma and case in tags and num in tags:
            return form
    p = _noun_parse(lemma)
    if p is None:
        return lemma
    f = p.inflect(set(tags))
    return f.word if f else lemma


def _noun_gender(lemma: str) -> str:
    p = _noun_parse(lemma)
    return (p.tag.gender if p is not None else None) or "masc"


def _one(n: int) -> bool:
    return n % 10 == 1 and n % 100 != 11


def _few(n: int) -> bool:
    return n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)


def _count_form(lemma: str, n: int, case: str) -> str:
    """Существительное после числа: 1 минута, 2 минуты, 5 минут, около 5 минут."""
    if case in ("nomn", "accs"):
        if _one(n):
            return _inflect_noun(lemma, {case, "sing"})
        if _few(n):
            return _inflect_noun(lemma, {"gent", "sing"})
        return _inflect_noun(lemma, {"gent", "plur"})
    return _inflect_noun(lemma, {case, "sing" if _one(n) else "plur"})


def _inflect_adj(word: str, case: str, gender: str = "masc", number: str = "sing", anim=None) -> str:
    m = _morph()
    if not m:
        return word
    tags = {case}
    if number == "plur":
        tags.add("plur")
    else:
        tags |= {"sing", gender}
    variants = [tags]
    if case == "accs" and (number == "plur" or gender == "masc"):
        variants.insert(0, tags | {"anim" if anim == "anim" else "inan"})
    for p in m.parse(word):
        if p.tag.POS != "ADJF":
            continue
        for t in variants:
            f = p.inflect(t)
            if f:
                return f.word
    return word


def _inflect_numeral(word: str, case: str) -> str:
    m = _morph()
    if not m:
        return word
    for p in m.parse(word):
        if p.tag.POS in ("NUMR", "ADJF") or (p.tag.POS == "NOUN" and p.normal_form in ("ноль", "нуль")):
            f = p.inflect({case})
            if f:
                return f.word
    return word


_SCALES = (("тысяч", "тысяча"), ("миллиард", "миллиард"), ("миллион", "миллион"))


def _digits_words(digits: str) -> str:
    names = "ноль один два три четыре пять шесть семь восемь девять".split()
    return " ".join(names[int(d)] for d in digits)


def _cardinal(n: int, case: str = "nomn", gender: str = "masc") -> str:
    """Количественное числительное: _cardinal(21, 'gent', 'femn') -> «двадцати одной»."""
    if num2words is None:
        return str(n)
    if n >= 10 ** 12:
        return _digits_words(str(n))
    words = num2words(n, lang="ru").split()
    if len(words) > 1 and words[0] == "одна" and words[1] == "тысяча":
        words = words[1:]
    if gender in ("femn", "neut") and words[-1] in ("один", "два"):
        words[-1] = {"один": {"femn": "одна", "neut": "одно"},
                     "два": {"femn": "две", "neut": "два"}}[words[-1]][gender]
    if case == "nomn":
        return " ".join(words)
    if case == "accs":
        if words[-1] == "одна":
            words[-1] = "одну"
        return " ".join(words)
    out = []
    for i, w in enumerate(words):
        lemma = next((l for stem, l in _SCALES if w.startswith(stem)), None)
        if lemma:
            sing = i == 0 or words[i - 1] in ("один", "одна")
            out.append(_inflect_noun(lemma, {case, "sing" if sing else "plur"}))
        else:
            out.append(_inflect_numeral(w, case))
    return " ".join(out)


def _ordinal(n: int, case: str = "nomn", gender: str = "masc", number: str = "sing", anim=None) -> str:
    """Порядковое: _ordinal(1812, 'loct') -> «тысяча восемьсот двенадцатом»."""
    if num2words is None:
        return str(n)
    words = num2words(n, lang="ru", to="ordinal").split()
    words[-1] = _inflect_adj(words[-1], case, gender, number, anim)
    return " ".join(words)


def _ordinal_like(n: int, info) -> str:
    """Порядковое, согласованное с существительным (info из _noun_info)."""
    if not info:
        return _ordinal(n)
    return _ordinal(n, info["case"], info["gender"], info["number"], info["anim"])


def _decimal(int_part: str, frac: str) -> str:
    """3,5 -> «три целых пять десятых»."""
    if len(frac) > 3:
        return _cardinal(int(int_part)) + " и " + _digits_words(frac)
    whole, part = int(int_part), int(frac)
    stem = {1: "десят", 2: "сот", 3: "тысячн"}[len(frac)]
    return (f"{_cardinal(whole, 'nomn', 'femn')} {'целая' if _one(whole) else 'целых'} "
            f"{_cardinal(part, 'nomn', 'femn')} {stem}{'ая' if _one(part) else 'ых'}")


def _match_case(src: str, repl: str) -> str:
    return repl[:1].upper() + repl[1:] if src[:1].isupper() else repl


_SENT_NEXT_RE = re.compile(r"\s+[А-ЯЁA-Z«\"—–-]")


def _keep_period(m, repl: str, name_continues: bool = False) -> str:
    """Если сокращение с точкой стояло в конце предложения, точка остаётся.
    name_continues: после «1812 г.» или «XIX в.» имя с большой буквы обычно продолжает
    то же предложение («В 1812 г. Наполеон вошёл...»), точку тогда не ставим."""
    if m.group(0).endswith("."):
        rest = m.string[m.end():]
        if not rest.strip():
            return repl + "."
        if _SENT_NEXT_RE.match(rest):
            if name_continues:
                info = _noun_info(_next_word(m.string, m.end()) or "")
                if info and info["name"]:
                    return repl
            return repl + "."
    return repl


def _ci(pattern: str) -> str:
    """Первая буква шаблона в обоих регистрах, остальное как есть (чтобы «Т. Е. Лоуренс» не трогать)."""
    ch = pattern[0]
    return (f"[{ch}{ch.upper()}]" + pattern[1:]) if ch.isalpha() else pattern


# ═══════════════════════════════════════════════════════════════════════════
# 1. Сокращения без чисел
# ═══════════════════════════════════════════════════════════════════════════

_L = r"(?<![\w.+-])"  # слева не буква, не точка, не дефис («Слушаю-с.» не трогаем) и не знак ударения («мор+оз.»)

_PLAIN_ABBR = [
    (r"т\.\s?е\.", "то есть"),
    (r"т\.\s?к\.", "так как"),
    (r"т\.\s?н\.", "так называемый"),
    (r"т\.\s?о\.", "таким образом"),
    (r"в\s+т\.\s?ч\.", "в том числе"),
    (r"и\s+т\.\s?д\.", "и так далее"),
    (r"и\s+т\.\s?п\.", "и тому подобное"),
    (r"и\s+др\.", "и другие"),
    (r"и\s+пр\.", "и прочее"),
    (r"до\s+н\.\s?э\.", "до нашей эры"),
    (r"н\.\s?э\.", "нашей эры"),
    (r"напр\.", "например"),
    (r"прим\.", "примечание"),
    (r"СПб\.?", "Санкт-Петербург"),
    (r"ок\.(?=\s*\d)", "около"),
    (r"(?<!\d )(?<!\d )(?<!\d)см\.(?=\s)", "смотри"),
]
_PLAIN_ABBR = [(re.compile(_L + _ci(p)), r) for p, r in _PLAIN_ABBR]

_GOSP = {"н": "господин", "на": "господина", "ну": "господину", "ном": "господином", "не": "господине",
         "жа": "госпожа", "жи": "госпожи", "же": "госпоже", "жу": "госпожу", "жой": "госпожой"}
_GOSP_RE = re.compile(_L + r"([гГ])-(" + "|".join(sorted(_GOSP, key=len, reverse=True)) + r")\b")


def expand_abbreviations(text: str) -> str:
    for rx, repl in _PLAIN_ABBR:
        text = rx.sub(lambda m, r=repl: _keep_period(m, _match_case(m.group(0), r)), text)
    text = _GOSP_RE.sub(lambda m: _match_case(m.group(1), _GOSP[m.group(2)]), text)
    return text


# ═══════════════════════════════════════════════════════════════════════════
# 2. Даты, годы, века, римские цифры
# ═══════════════════════════════════════════════════════════════════════════

_THOUSANDS_RE = re.compile(r"(?<![\d.,])(\d{1,3})((?:[    ]\d{3})+)(?!\d)")


def _join_thousands(text: str) -> str:
    return _THOUSANDS_RE.sub(lambda m: m.group(1) + re.sub(r"\D", "", m.group(2)), text)


_DATE_RE = re.compile(r"(?<![\w.,])(\d{1,2})\s+(" + "|".join(_MONTHS_GEN) +
                      r")(?:\s+(\d{3,4})(?:\s*(?:г\.|года\b))?)?")
_DOT_DATE_RE = re.compile(r"(?<![\w.,])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d.,]\d)(\s*г\.)?")


def _day(n: int, case: str) -> str:
    return _ordinal(n, "nomn" if case == "accs" else case, "neut")


def _date_case(m) -> str:
    """Падеж числа в дате: по предлогу; без предлога в тексте «пятого мая» (когда?),
    а одна дата в абзаце (заголовок, запись дневника) читается «пятое мая»."""
    case = _prep_case(m.string, m.start(), default=None)
    if case:
        return case
    rest = re.sub(r"[\s«»\"'.,:;!?()—–-]", "", m.string[:m.start()] + m.string[m.end():])
    return "nomn" if not rest else "gent"


def _date(m) -> str:
    day = int(m.group(1))
    if not 1 <= day <= 31:
        return m.group(0)
    out = f"{_day(day, _date_case(m))} {m.group(2)}"
    if m.group(3):
        out += f" {_ordinal(int(m.group(3)), 'gent')} года"
    return _keep_period(m, out)


def _dot_date(m) -> str:
    day, month = int(m.group(1)), int(m.group(2))
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return m.group(0)
    out = (f"{_day(day, _date_case(m))} {_MONTHS_GEN[month - 1]} "
           f"{_ordinal(int(m.group(3)), 'gent')} года")
    return _keep_period(m, out) if m.group(4) else out


_GOD_FORMS = "год|года|году|годом|годе|годы|годов|годах|годам|годами"
_YEAR_WORD_RE = re.compile(r"(?<![\w.,])(\d{3,4})(?:\s*[–—-]\s*(\d{2,4}))?\s+(" + _GOD_FORMS + r")\b")
_YEAR_ABBR_RE = re.compile(r"(?<![\w.,])(\d{3,4})(?:\s*[–—-]\s*(\d{2,4}))?\s*(гг?\.)")
_YEAR_PREPS = set("в во с со до от после около к ко по из между за накануне".split())


def _range_tail(first: str, tail: Optional[str]) -> Optional[int]:
    if not tail:
        return None
    if len(tail) < len(first):
        tail = first[:len(first) - len(tail)] + tail
    return int(tail)


def _years(first: int, second: Optional[int], case: str) -> str:
    out = _ordinal(first, case)
    if second is not None:
        out += " - " + _ordinal(second, case)
    return out


def _year_word(m) -> str:
    n = int(m.group(1))
    info = _noun_info(m.group(3))
    single_oblique = m.group(3) in ("году", "годом", "годе")
    if n < 1000 and not (n >= 100 and single_oblique):
        return m.group(0)
    case = info["case"] if info else "nomn"
    second = _range_tail(m.group(1), m.group(2))
    return f"{_years(n, second, case)} {m.group(3)}"


def _year_case(s: str, pos: int) -> str:
    """Падеж года перед «г.»: в 1812 г. -> предложный; после существительного -> родительный."""
    prev = _prev_word(s, pos).lower()
    if prev in ("в", "во"):
        return "loct"
    if prev in _PREP_CASE:
        return _PREP_CASE[prev]
    if prev in _MONTHS_GEN or prev in ("летом", "зимой", "осенью", "весной"):
        return "gent"
    info = _noun_info(prev) if prev else None
    if info:
        return "gent"
    return "nomn"


def _year_abbr(m) -> str:
    n = int(m.group(1))
    prev = _prev_word(m.string, m.start()).lower()
    if n < 1000 and (n < 100 or prev not in _YEAR_PREPS):
        return m.group(0)  # «200 г.» это граммы
    case = _year_case(m.string, m.start())
    second = _range_tail(m.group(1), m.group(2))
    plural = second is not None or m.group(3) == "гг."
    noun = _inflect_noun("год", {case, "plur" if plural else "sing"})
    if case == "accs":
        noun = "годы" if plural else "год"
    return _keep_period(m, f"{_years(n, second, case)} {noun}", name_continues=True)


_ROMAN_VALUES = (("M", 1000), ("CM", 900), ("D", 500), ("CD", 400), ("C", 100), ("XC", 90),
                 ("L", 50), ("XL", 40), ("X", 10), ("IX", 9), ("V", 5), ("IV", 4), ("I", 1))


def _roman_to_int(s: str) -> Optional[int]:
    s = s.upper()
    if not set(s) & set("IVX"):
        return None  # «C», «CD», «DC» и т. п. скорее латиница, чем номер
    n, i = 0, 0
    for sym, val in _ROMAN_VALUES:
        while s.startswith(sym, i):
            n += val
            i += len(sym)
    if i != len(s) or not 0 < n < 4000:
        return None
    return n


_R = r"[IVXLCDM]+"
_CENTURY_RE = re.compile(r"(?<![\w.])(" + _R + r")(?:\s*[–—-]\s*(" + _R + r"))?\s*(вв?\.)")
_NOUN_ROMAN_RE = re.compile(r"(?<![\w.+])([А-Яа-яЁё+]+)\s+(" + _R + r")\b(?![\w.-]*[A-Za-z])")
_ROMAN_NOUN_RE = re.compile(r"(?<![\w.])(" + _R + r")\s+(?=[А-Яа-яЁё])")
_ROMAN_LEFT_RE = re.compile(r"(?<=[А-Яа-яЁё,] )(" + _R + r")\b(?!\s*[A-Za-z])")


def _century(m) -> str:
    a, b = _roman_to_int(m.group(1)), _roman_to_int(m.group(2)) if m.group(2) else None
    if a is None or (m.group(2) and b is None):
        return m.group(0)
    prev = _prev_word(m.string, m.start()).lower()
    case = "loct" if prev in ("в", "во") else _PREP_CASE.get(prev, "nomn")
    plural = b is not None or m.group(3) == "вв."
    noun = ("века" if plural else "век") if case in ("nomn", "accs") else _inflect_noun(
        "век", {case, "plur" if plural else "sing"})
    out = _ordinal(a, case)
    if b is not None:
        out += " - " + _ordinal(b, case)
    return _keep_period(m, f"{out} {noun}", name_continues=True)


def _noun_roman(m) -> str:
    n = _roman_to_int(m.group(2))
    info = _noun_info(m.group(1))
    if n is None or not info or m.group(1).lower().startswith(("букв", "литер")):
        return m.group(0)
    if not info["name"] and _noun_info(_next_word(m.string, m.end()) or ""):
        return m.group(0)  # «в 70-х годах XIX века»: номер относится к следующему слову
    return f"{m.group(1)} {_ordinal(n, info['case'], info['gender'], 'sing', info['anim'])}"


def _roman_noun(m) -> str:
    n = _roman_to_int(m.group(1))
    info = _noun_info(_next_word(m.string, m.end() - 1) or "")
    if n is None or not info:
        return m.group(0)
    return _ordinal_like(n, info) + " "


def _roman_left(m) -> str:
    n = _roman_to_int(m.group(1))
    if n is None or len(m.group(1)) == 1:
        return m.group(0)  # одиночная «I» или «V» без слова рядом скорее буква
    return _ordinal(n)


# Модели доспехов и техники: «Марк-IV», «Марк VII», «Mk II» читаются количественным числом: «Марк четыре»
_MARK_RE = re.compile(r"(?<![\w.])(Марк|МАРК|Mark|MARK|Mk\.?|Мк\.?)(?:\s*[-–]\s*|\s+)(" + _R + r")\b(?![\w-]*[A-Za-z])")


def _mark(m) -> str:
    n = _roman_to_int(m.group(2))
    if n is None:
        return m.group(0)
    word = m.group(1) if m.group(1).lower().startswith("марк") else "Марк"
    return f"{word} {_cardinal(n)}"


# Номер после названия мира читается как часть названия, количественным числом и без падежей:
# «на Истваане V» -> «на Истваане пять», «Круцис II» -> «Круцис два». Включается правилом «номер-название»
# в шапке словаря вселенной (Warhammer 40 000): в обычных книгах «Рамзес II» остаётся «Рамзес второй».
# Название: слово с большой буквы, которого нет в словаре русского языка (или географическое), но не имя человека.
_NAME_ROMAN_RE = re.compile(
    r"(?<![\w.])([А-ЯЁ][а-яё’']+(?:-[А-ЯЁа-яё][а-яё’']+)*)(\s+|-)(" + _R + r")\b(?![\w.-]*[A-Za-z])")


@lru_cache(maxsize=20000)
def _world_name(word: str) -> bool:
    m = _morph()
    if not m:
        return False
    parses = m.parse(word.lower())
    if any(t in p.tag for p in parses if p.is_known for t in ("Name", "Surn", "Patr")):
        return False
    first = parses[0]
    return not first.is_known or "Geox" in first.tag


def _name_roman(m) -> str:
    n = _roman_to_int(m.group(3))
    if n is None or not _world_name(m.group(1)):
        return m.group(0)
    return f"{m.group(1)} {_cardinal(n)}"


def roman_after_names(text: str) -> str:
    """«Истваан V» -> «Истваан пять» (см. _NAME_ROMAN_RE); «Марк-IV» и прочее решает normalize_romans."""
    if not text or not re.search(r"[IVXLC]", text):
        return text
    return _NAME_ROMAN_RE.sub(_name_roman, text)


# Римская цифра, которую не взяло ни одно правило выше («XIV» отдельной строкой, «Примечание 56.XXI», «XIX» в начале
# фразы), читается количественным числом: владелец проекта просил все римские цифры произносить, а не «КСИВ».
# Не трогаем: латинские фразы («I love»), одну букву после «буква/литера/символ/знак» и одну букву в кавычках («I»):
# её дальше читает транслитерация названием буквы («буква X» -> «буква икс»); «надпись «IV»» читается «четыре»
_ROMAN_REST_RE = re.compile(r"(?<![\w'’-])(" + _R + r")(?![\w'’-])")
_LETTER_WORDS = ("букв", "литер", "символ", "знак", "надпис", "рун")


def _near_words(s: str, start: int, end: int):
    prev = re.search(r"([A-Za-zА-Яа-яЁё]+)[^A-Za-zА-Яа-яЁё]*$", s[max(0, start - 80):start])
    nxt = re.match(r"[^A-Za-zА-Яа-яЁё]*([A-Za-zА-Яа-яЁё]+)", s[end:end + 80])
    return (prev.group(1) if prev else ""), (nxt.group(1) if nxt else "")


def _roman_rest(m) -> str:
    n = _roman_to_int(m.group(1))
    if n is None:
        return m.group(0)
    prev, nxt = _near_words(m.string, m.start(), m.end())
    if re.search(r"[A-Za-z]", prev + nxt) or (len(m.group(1)) == 1 and prev.lower().startswith(_LETTER_WORDS)):
        return m.group(0)
    if len(m.group(1)) == 1 and m.string[m.start() - 1:m.start()] in ("«", '"', "„", "“", "'", "‘"):
        return m.group(0)
    return _cardinal(n)


def normalize_romans(text: str) -> str:
    text = _MARK_RE.sub(_mark, text)
    text = _CENTURY_RE.sub(_century, text)
    text = _NOUN_ROMAN_RE.sub(_noun_roman, text)
    text = _ROMAN_NOUN_RE.sub(_roman_noun, text)
    text = _ROMAN_LEFT_RE.sub(_roman_left, text)
    text = _ROMAN_REST_RE.sub(_roman_rest, text)
    return text


# ═══════════════════════════════════════════════════════════════════════════
# Перед словарями: апостроф и латинские буквы среди русских (К1, К2 владельца проекта, 12.12.2026)
# ═══════════════════════════════════════════════════════════════════════════

# Прямой апостроф между буквами -> типографский: «шас'уи» и «шас’уи» одно слово для словарей
# (прямой раньше выбрасывался при очистке, и «Тау'ва» не находилось в словаре как «Тау’ва»)
_APOS_RE = re.compile(r"(?<=[A-Za-zА-Яа-яЁё])['`´ʼ‘](?=[A-Za-zА-Яа-яЁё])")
# Латинские буквы, похожие на русские
_LAT_LOOK, _CYR_LOOK = "AaBCcEeHKkMOoPpTXxy", "АаВСсЕеНКкМОоРрТХху"
_LAT2CYR = str.maketrans(_LAT_LOOK, _CYR_LOOK)
_CYR2LAT = str.maketrans(_CYR_LOOK, _LAT_LOOK)
_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:’[A-Za-zА-Яа-яЁё]+)*")
_LONE_LAT_RE = re.compile(r"(?<![\w’'-])([AaBCcEeHKkMOoPpTxy])(?![\w’'-])")


def _fix_token(m) -> str:
    t = m.group(0)
    # Римская цифра с русской «Х»: «IХ легион», «ХХ Легиона», «ХIV» -> латиница, дальше читается числом
    if "Х" in t and re.fullmatch(r"[IVXLCDMХ]+", t) and (re.search(r"[IVXLCDM]", t) or len(t) >= 2):
        roman = t.replace("Х", "X")
        if _roman_to_int(roman):
            return roman
    # Номер главы прилип к названию: «XVIIХолодные», «XXVПосле» -> «XVII. Холодные» (дальше читается числом)
    g = re.fullmatch(r"([IVXLCDMХ]+)([А-ЯЁ][а-яё]+)", t)
    if g and re.search(r"[IVXLCDM]", g.group(1)) and _roman_to_int(g.group(1).replace("Х", "X")):
        return g.group(1).replace("Х", "X") + ". " + g.group(2)
    # Слово из русских и латинских букв: «кoрпус», «X’дек» -> русские буквы («Х’дек», а не «КСдек»);
    # «Еxcommunicate» (русская Е в английском слове) -> латиница. Склеенное «ПЕРВАЯSanguis» не трогаем
    if re.search(r"[A-Za-z]", t) and re.search(r"[А-Яа-яЁё]", t):
        if all(c in _LAT_LOOK for c in re.sub(r"[^A-Za-z]", "", t)):
            return t.translate(_LAT2CYR)
        if all(c in _CYR_LOOK for c in re.sub(r"[^А-Яа-яЁё]", "", t)):
            return t.translate(_CYR2LAT)
    return t


def _lone_latin(m) -> str:
    # Опечатка-предлог латиницей: «c той же лёгкостью», «o том», «C корпусом» в начале предложения -> русская буква.
    # Остальное это буква («витамин C», «план B»): её читает транслитерация названием («цэ», «бэ»)
    ch = m.group(1)
    prev, nxt = _near_words(m.string, m.start(), m.end())
    if not re.fullmatch(r"[а-яё]+", nxt) or (prev and not re.search(r"[А-Яа-яЁё]", prev)):
        return ch
    if ch in "acoyk":
        return ch.translate(_LAT2CYR)
    before = re.sub(r"[\s«\"„“'(—–-]*$", "", m.string[max(0, m.start() - 40):m.start()])
    if ch in "ABCKO" and (not before or before[-1] in ".!?…:"):
        return ch.translate(_LAT2CYR)
    return ch


_MIXED_ROMAN_RE = re.compile(r"(?<![A-Za-zА-Яа-яЁё0-9])([IVXLCDMХСМІ]{2,7})(?![A-Za-zА-Яа-яЁё0-9])")
_ROMAN_CYR2LAT = str.maketrans("ХСМІ", "XCMI")


def _fix_mixed_roman(m) -> str:
    tok = m.group(1)
    # Только реально смешанные латиница+кириллица токены (ХV, ХII, IХ, VХ) -> чистая латиница
    if re.search(r"[IVXLCDM]", tok) and re.search(r"[ХСМІ]", tok):
        cand = tok.translate(_ROMAN_CYR2LAT)
        if _roman_to_int(cand) is not None:
            return cand
    return tok


def fix_glyphs(text: str) -> str:
    """Апостроф (', ’, `), смешанные римские (ХV, IХ) и латинские гомоглифы среди русских: до словарей и чисел."""
    if not text:
        return text
    text = _APOS_RE.sub("’", text).replace("`", "’")
    if re.search(r"[A-Za-z]", text):
        text = _MIXED_ROMAN_RE.sub(_fix_mixed_roman, text)
        text = _TOKEN_RE.sub(_fix_token, text)
        text = _LONE_LAT_RE.sub(_lone_latin, text)
    return text


# ─── Опечатка «Он» вместо «Она» ────────────────────────────────────────
# В переводах встречается «Он грохнула наружу дверью» (Митчелл, «Смерть или слава», гл. 18): буква «а» пропала,
# озвучка читает мужское местоимение при женском глаголе. В корпусе WH40k «он» + глагол прошедшего времени женского
# рода 192 раза; почти всегда это «она», но бывает и наоборот, опечатка в глаголе («Объект не перемещался…, он
# перемещалась», «Он была накрыт»). Поэтому «Он» -> «Она» только если ни после глагола в том же предложении, ни
# ближе всего перед ним (в этом и двух прежних абзацах) нет мужского глагола или краткого причастия. Иначе текст
# как в книге.
_HE_RE = re.compile(r"(?<![А-Яа-яЁё+\-])([Оо]н)(\s+)([а-яё]+)(?![А-Яа-яЁё+\-])")
_WORD_RE = re.compile(r"[А-Яа-яЁё]+")
_SENT_STOP_RE = re.compile(r"[.!?…]")


@lru_cache(maxsize=8192)
def _past_gender(word: str) -> Optional[str]:
    """«femn», если все разборы слова: глагол прошедшего времени ж.р. ед.ч.; «masc», если все разборы: глагол
    прошедшего времени или краткое причастие/прилагательное м.р. ед.ч.; иначе None."""
    m = _morph()
    if not m or len(word) < 3:
        return None
    ps = m.parse(word.lower())
    if not ps:
        return None
    if all("VERB" in p.tag and "past" in p.tag and "femn" in p.tag and "sing" in p.tag for p in ps):
        return "femn"
    if all(("VERB" in p.tag and "past" in p.tag or "PRTS" in p.tag) and "masc" in p.tag and "sing" in p.tag for p in ps):
        return "masc"
    return None


def fix_he_she(text: str, before: str = "") -> str:
    """«Он грохнула» -> «Она грохнула» (см. выше). before: текст прежних абзацев для решения по смыслу."""
    if not text or "н" not in text or not _morph():
        return text
    out, last = [], 0
    for m in _HE_RE.finditer(text):
        if _past_gender(m.group(3)) != "femn":
            continue
        stop = _SENT_STOP_RE.search(text, m.end())
        after = text[m.end():stop.start() if stop else len(text)]
        if any(_past_gender(w) == "masc" for w in _WORD_RE.findall(after)):
            continue  # «Он была накрыт»: опечатка в глаголе, а не в местоимении
        prev = None
        for w in reversed(_WORD_RE.findall((before + " " + text[:m.start()])[-600:])):
            prev = _past_gender(w)
            if prev:
                break
        if prev == "masc":  # «Адоллам увидел…, он видела»: речь о мужчине
            continue
        out += [text[last:m.start()], m.group(1) + "а", m.group(2), m.group(3)]
        last = m.end()
    return "".join(out) + text[last:] if out else text


# ═══════════════════════════════════════════════════════════════════════════
# 3. Числа с единицами, порядковые с дефисом, время, «стр. 25»
# ═══════════════════════════════════════════════════════════════════════════

_TIME_RE = re.compile(r"(?<![\w.,:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")


def _time(m) -> str:
    """«в 10:30» в десять тридцать; после «с», «до», «к», «около» падеж по предлогу:
    «с 9:30 до 18:00» с девяти тридцати до восемнадцати ноль ноль."""
    h, mm = int(m.group(1)), m.group(2)
    case = _prep_case(m.string, m.start(), default="nomn")
    if case in ("accs", "loct"):  # «в 10:30», «на 7:05»: как в именительном
        case = "nomn"
    minutes = ("ноль ноль" if mm == "00" else
               ("ноль " + _cardinal(int(mm), case) if mm[0] == "0" else _cardinal(int(mm), case)))
    return f"{_cardinal(h, case)} {minutes}"


# Порядковые окончания: падеж, род, число (если после числа нет существительного)
_ORD_SUFFIX = {
    "й": ("nomn", "masc", "sing"), "ый": ("nomn", "masc", "sing"), "ий": ("nomn", "masc", "sing"),
    "я": ("nomn", "femn", "sing"), "ая": ("nomn", "femn", "sing"), "ья": ("nomn", "femn", "sing"),
    "е": ("nomn", "neut", "sing"), "ое": ("nomn", "neut", "sing"), "ье": ("nomn", "neut", "sing"),
    "го": ("gent", "masc", "sing"), "ого": ("gent", "masc", "sing"), "его": ("gent", "masc", "sing"),
    "му": ("datv", "masc", "sing"), "ому": ("datv", "masc", "sing"), "ему": ("datv", "masc", "sing"),
    "м": ("loct", "masc", "sing"), "ом": ("loct", "masc", "sing"), "ем": ("loct", "masc", "sing"),
    "ой": ("gent", "femn", "sing"), "ей": ("gent", "femn", "sing"), "ую": ("accs", "femn", "sing"),
    "ые": ("nomn", "masc", "plur"), "ых": ("gent", "masc", "plur"),
    "ым": ("datv", "masc", "plur"), "ыми": ("ablt", "masc", "plur"),
}
_CARD_SUFFIX = ("х", "ух", "ёх", "ех", "и", "ти", "ми", "ми")
_HYPHEN_RE = re.compile(r"(?<![\w.,-])(\d+)-([а-яёА-ЯЁ]+)\b")


@lru_cache(maxsize=20000)
def _adj_info(word: str):
    """Падеж, род и число прилагательного (для «1-й Конной» без существительного рядом)."""
    m = _morph()
    if not m or not word:
        return None
    p = m.parse(word.lower())[0]
    if p.tag.POS != "ADJF":
        return None
    return {"case": _CASE_NORM.get(p.tag.case, p.tag.case) or "nomn", "number": p.tag.number or "sing",
            "gender": p.tag.gender or "masc", "anim": p.tag.animacy}


def _compound_prefix(n: int) -> str:
    special = {1: "одно", 2: "двух", 3: "трёх", 4: "четырёх", 90: "девяносто", 100: "сто", 1000: "тысяче"}
    return special.get(n) or _cardinal(n, "gent").replace(" ", "")


_SERIES_RE = re.compile(r"((?:\s*(?:,|и|или)\s*\d+-[а-яё]+)+)[  ]+([А-Яа-яЁё]+)")
_SERIES_TAIL_RE = re.compile(r"\d+-[а-яё]+\s*(?:,|и|или)\s*$")


def _hyphen(m) -> str:
    n, suf = int(m.group(1)), m.group(2).lower()
    nxt = _next_word(m.string, m.end())
    info = _noun_info(nxt) if nxt else None
    if not info and suf in _ORD_SUFFIX:
        # «на стыке 3-й и 4-й армий»: существительное после перечня, порядковые в единственном числе
        sm = _SERIES_RE.match(m.string, m.end())
        info = _noun_info(sm.group(2)) if sm else None
        if info:
            info = dict(info, number="sing")
    if info and suf in _ORD_SUFFIX and _SERIES_TAIL_RE.search(m.string[max(0, m.start() - 20):m.start()]):
        info = dict(info, number="sing")  # последний в перечне: «...и 4-й армий» -> «четвёртой»
    if suf in _CARD_SUFFIX:
        if n >= 1000 or nxt.startswith("год") or (suf == "х" and n % 10 == 0 and n >= 10 and not info):
            return _ordinal(n, "gent", "masc", "plur")        # 1990-х (годов)
        return _cardinal(n, info["case"] if info and info["case"] not in ("nomn", "accs") else "gent")
    if suf in _ORD_SUFFIX:
        info = info or _adj_info(nxt)
        if info:
            return _ordinal_like(n, info)
        case, gender, number = _ORD_SUFFIX[suf]
        if suf == "е" and n >= 10 and n % 10 == 0:
            number = "plur"                                  # «в 90-е»
        return _ordinal(n, case, gender, number)
    return _compound_prefix(n) + suf                         # 5-летний -> пятилетний


# Единицы после числа: (шаблон, лемма). Сначала длинные.
_UNITS = [
    (r"тыс\.", "тысяча"), (r"млн\.?", "миллион"), (r"млрд\.?", "миллиард"),
    (r"час\.", "час"), (r"ч\.", "час"), (r"мин\.?", "минута"), (r"сек\.?", "секунда"),
    (r"км", "километр"), (r"см", "сантиметр"), (r"мм", "миллиметр"), (r"кг", "килограмм"),
    (r"руб\.?", "рубль"), (r"коп\.?", "копейка"), (r"долл\.", "доллар"), (r"верст\.", "верста"),
    (r"стр\.", "страница"), (r"чел\.", "человек"), (r"шт\.", "штука"), (r"экз\.", "экземпляр"),
    (r"°\s?[СC]", "градус Цельсия"), (r"°", "градус"), (r"%", "процент"),
    (r"г\.?", "грамм"), (r"м", "метр"), (r"т", "тонна"), (r"л", "литр"), (r"р\.", "рубль"),
]
_UNIT_RE = re.compile(
    r"(?<![\w.,])(\d+)(?:[.,](\d+))?\s?(" + "|".join(f"(?:{p})" for p, _ in _UNITS) + r")(?![А-Яа-яЁёA-Za-z])")
_UNIT_LIST = [(re.compile(p + r"$"), lemma) for p, lemma in _UNITS]


def _unit(m) -> str:
    unit = m.group(3)
    lemma = next(l for rx, l in _UNIT_LIST if rx.match(unit))
    extra = ""
    if " " in lemma:
        lemma, extra = lemma.split(" ", 1)
        extra = " " + extra
    if m.group(2):  # дробь: «3,5 километра»
        out = f"{_decimal(m.group(1), m.group(2))} {_inflect_noun(lemma, {'gent', 'sing'})}"
    else:
        n = int(m.group(1))
        case = _prep_case(m.string, m.start())
        out = f"{_cardinal(n, case, _noun_gender(lemma))} {_count_form(lemma, n, case)}"
    return _keep_period(m, out + extra)


# Сокращение перед числом: «стр. 25», «№ 5», «гл. 3»
_BEFORE = [
    (r"стр\.", "страница"), (r"с\.", "страница"), (r"гл\.", "глава"), (r"д\.", "дом"),
    (r"кв\.", "квартира"), (r"т\.", "том"), (r"ч\.", "часть"), (r"п\.", "пункт"),
    (r"рис\.", "рисунок"), (r"табл\.", "таблица"), (r"ст\.", "статья"), (r"корп\.", "корпус"),
    (r"№", "номер"),
]
_BEFORE_RE = re.compile(_L + r"(" + "|".join(f"(?:{p})" for p, _ in _BEFORE) + r")\s*(?=\d)")
_BEFORE_LIST = [(re.compile(p + r"$"), lemma) for p, lemma in _BEFORE]


def _before(m) -> str:
    abbr = m.group(1)
    lemma = next(l for rx, l in _BEFORE_LIST if rx.match(abbr))
    case = _prep_case(m.string, m.start(), place=True)
    word = lemma if case == "nomn" else _inflect_noun(lemma, {case, "sing"})
    return _match_case(abbr, word) + " "


# Сокращение перед именем: «г. Москва», «ул. Ленина», «им. Пушкина», «св. Петра»
_TITLES = [
    (r"г\.", "город/господин"), (r"ул\.", "улица"), (r"пл\.", "площадь"), (r"пер\.", "переулок"),
    (r"просп\.", "проспект"), (r"пр-т", "проспект"), (r"р\.", "река"), (r"оз\.", "озеро"),
    (r"д\.", "деревня"), (r"с\.", "село"), (r"им\.", "имени"), (r"св\.", "святой"),
    (r"акад\.", "академик"), (r"проф\.", "профессор"), (r"тов\.", "товарищ"), (r"ген\.", "генерал"),
]
_TITLE_RE = re.compile(_L + r"(" + "|".join(f"(?:{p})" for p, _ in _TITLES) + r")\s*(?=[А-ЯЁ])")
_TITLE_LIST = [(re.compile(p + r"$"), lemma) for p, lemma in _TITLES]


def _title(m) -> str:
    abbr = m.group(1)
    lemma = next(l for rx, l in _TITLE_LIST if rx.match(abbr))
    if lemma == "имени":
        # «им.» бывает и местоимением в конце предложения («сопротивлявшихся им. Это...»)
        info = _noun_info(_next_word(m.string, m.end() - 1) or "")
        if not info or info["case"] != "gent":
            return m.group(0)
        word = lemma
    elif lemma == "святой":
        info = _noun_info(_next_word(m.string, m.end() - 1) or "") or {"case": "nomn", "gender": "masc", "anim": "anim"}
        word = _inflect_adj("святой", info["case"], info["gender"], "sing", "anim")
    else:
        if lemma == "город/господин":
            # «г. Москва» это город, «драма г. Коцебу» в старой прозе это господин
            lemma = "город" if _is_geo(_next_word(m.string, m.end() - 1) or "") else "господин"
        case = _prep_case(m.string, m.start(), place=(lemma != "господин"))
        word = lemma if case == "nomn" else _inflect_noun(lemma, {case, "sing"})
    return _match_case(abbr, word) + " "


def _is_geo(word: str) -> bool:
    m = _morph()
    return bool(m and word and any("Geox" in p.tag for p in m.parse(word)[:3]))


# Одиночные единицы без числа (после «тыс.»: «3 тыс. руб.»)
_LONE_UNITS = [
    (r"руб\.", "рублей"), (r"коп\.", "копеек"), (r"тыс\.", "тысяч"), (r"млн\.?", "миллионов"),
    (r"млрд\.?", "миллиардов"), (r"долл\.", "долларов"),
]
_LONE_UNITS = [(re.compile(_L + p), r) for p, r in _LONE_UNITS]

_FOOTNOTE_RE = re.compile(r"\s?(?:\[\d{1,4}\]|\{\d{1,4}\})")

_NUM_RE = re.compile(r"(?<![\w.,])(\d+)(?:[.,](\d+))?(?![\w]|[.,]\d)")


def _number(m) -> str:
    if m.group(2):
        return _decimal(m.group(1), m.group(2))
    n = int(m.group(1))
    info = _noun_info(_next_word(m.string, m.end()) or "")
    case = _prep_case(m.string, m.start())
    if info and info["case"] in ("datv", "ablt", "loct"):
        case = info["case"]
    elif info and info["case"] == "gent" and case in ("nomn", "accs"):
        # «24 часов», «21 года»: при именительном было бы «24 часа», значит числительное в родительном
        expected_plur = not _one(n) and not _few(n)
        if (info["number"] == "plur") != expected_plur or _one(n):
            case = "gent"
    gender = info["gender"] if info else "masc"
    return _cardinal(n, case, gender)


# Имперские даты Warhammer 40 000 так, как их читают фанаты, без тысячелетий в падежах (владелец проекта):
# «993.М41» -> «девятьсот девяносто три, эм сорок один», «в конце М35» -> «в конце эм тридцать пять».
# Буква М русская или латинская. «М4», «М16» (оружие, трассы) так же и читаются: «эм четыре»
_IMP_DATE_RE = re.compile(r"(?<![\w.,])(\d{1,3})\.\s?[МM](\d{1,2})(?!\w)")
_IMP_MILL_RE = re.compile(r"(?<![\w.,'’-])[МM](\d{1,2})(?!\w)")

# Обозначения латиницей с числом: «XV8» -> «икс-вэ восемь», «F-16» -> «эф шестнадцать» (буквы по-русски, как в школе)
_LAT_LETTERS = {"A": "а", "B": "бэ", "C": "цэ", "D": "дэ", "E": "е", "F": "эф", "G": "гэ", "H": "аш", "I": "и",
                "J": "джей", "K": "ка", "L": "эль", "M": "эм", "N": "эн", "O": "о", "P": "пэ", "Q": "ку", "R": "эр",
                "S": "эс", "T": "тэ", "U": "у", "V": "вэ", "W": "дабл-ю", "X": "икс", "Y": "игрек", "Z": "зэт"}
_LAT_CODE_RE = re.compile(r"(?<![\w.'’-])([A-Z]{1,3})-?(\d{1,4})(?!\w)")


def _lat_code(m) -> str:
    return "-".join(_LAT_LETTERS[c] for c in m.group(1)) + " " + _cardinal(int(m.group(2)))


def normalize_numbers_and_dates(text: str) -> str:
    """Числа, даты, века и единицы словами; после этого в тексте не остаётся цифр."""
    if not re.search(r"\d|[IVXLC]", text):
        return text
    text = _FOOTNOTE_RE.sub("", text)  # сноски [12], {12} не читаем
    text = _IMP_DATE_RE.sub(lambda m: f"{_cardinal(int(m.group(1)))}, эм {_cardinal(int(m.group(2)))}", text)
    text = _IMP_MILL_RE.sub(lambda m: f"эм {_cardinal(int(m.group(1)))}", text)
    text = _LAT_CODE_RE.sub(_lat_code, text)
    text = _join_thousands(text)
    text = _DOT_DATE_RE.sub(_dot_date, text)
    text = _DATE_RE.sub(_date, text)
    text = _YEAR_WORD_RE.sub(_year_word, text)
    text = _YEAR_ABBR_RE.sub(_year_abbr, text)
    text = normalize_romans(text)
    text = _TIME_RE.sub(_time, text)
    text = _HYPHEN_RE.sub(_hyphen, text)
    text = _UNIT_RE.sub(_unit, text)
    # «Глава 1», «Глава 4», «Часть 2», «Книга 3» -> женское порядковое («Глава первая», «Глава четвёртая»)
    def _chap_arabic(m):
        word, num = m.group(1), int(m.group(2))
        if not 1 <= num <= 200:
            return m.group(0)
        wl = word.lower()
        info = _noun_info(wl)
        if info:
            return f"{word} {_ordinal(num, info['case'], info['gender'], 'sing')}"
        gen = "femn" if wl.startswith(("глав", "част", "книг", "песн", "повест")) else "masc"
        return f"{word} {_ordinal(num, 'nomn', gen, 'sing')}"
    text = re.sub(
        r"(?<![А-Яа-яЁё])(глав[аыеу]|част[ьи]|книг[аиеу]|песн[ьяи]|повест[ьи]|том[ауе]?|раздел[ауе]?|акт[ауе]?)\s+(\d{1,3})(?![\d\w\-°%]|[.,]\d)",
        _chap_arabic, text, flags=re.IGNORECASE,
    )
    text = _BEFORE_RE.sub(_before, text)
    for rx, repl in _LONE_UNITS:
        text = rx.sub(lambda m, r=repl: _keep_period(m, r), text)
    text = _NUM_RE.sub(_number, text)
    # Всё, что осталось (номера вроде «Т-34», цифры внутри слов), читаем числом, а не теряем
    text = re.sub(r"\d+", lambda m: " " + _cardinal(int(m.group(0))) + " ", text)
    return re.sub(r"[  ]{2,}", " ", text)


def normalize_titles(text: str) -> str:
    return _TITLE_RE.sub(_title, text)


# ═══════════════════════════════════════════════════════════════════════════
# 4. Контекстные ударения и снятие омонимии (биграммы / коллокации)
# Silero v5 ставит ударение на гласную, перед которой стоит '+'
# ═══════════════════════════════════════════════════════════════════════════

COLLOCATION_ACCENTS = [
    # Замок (крепость) vs Замок (дверной): знак + строго ПЕРЕД ударной гласной
    (r"\b(старый|древний|рыцарский|мрачный|каменный|белый)\s+замок\b", r"\1 з+амок"),
    (r"\b(старого|древнего|рыцарского|мрачного|каменного)\s+замка\b", r"\1 з+амка"),
    (r"\bв\s+замке\b", "в з+амке"),
    (r"\bиз\s+замка\b", "из з+амка"),
    (r"\bк\s+замку\b", "к з+амку"),
    (r"\b(дверной|висячий|навесной|врезной|крепкий)\s+замок\b", r"\1 зам+ок"),
    (r"\bна\s+замок\b", "на зам+ок"),
    (r"\bпод\s+замком\b", "под замк+ом"),
    (r"\bзапереть\s+на\s+замок\b", "запереть на зам+ок"),
    (r"\bключ\s+от\s+замка\b", "ключ от замк+а"),

    # Мука (страдание) vs Мука (порошок)
    (r"\b(душевные|адские|тяжкие|сердечные|вечные|нечеловеческие)\s+муки\b", r"\1 м+уки"),
    (r"\b(душевных|адских|тяжких|сердечных|вечных)\s+мук\b", r"\1 м+ук"),
    (r"\b(мешок|килограмм|пуд|щепотка|пачка|сорт)\s+муки\b", r"\1 мук+и"),
    (r"\b(пшеничной|ржаной|белой|кукурузной)\s+муки\b", r"\1 мук+и"),
    (r"\bиз\s+муки\b", "из мук+и"),

    # Уже (наречие) vs Уже (сравнительное к узкий)
    (r"\b(всё|все)\s+уже\s+и\s+уже\b", r"\1 +уже и +уже"),
    (r"\bуже\s+(не|был|была|было|были|все|всё|поздно|рано|пора|сейчас|скоро|в\s+порядке|готово|решено)\b", r"уж+е \1"),
    (r"\b(становился|становилась|стало|делался|делалась)\s+уже\b", r"\1 +уже"),
    (r"\b(куда|гораздо|намного)\s+уже\b", r"\1 +уже"),

    # Большая (размер) vs Большая (превосходная)
    (r"\b(самая|очень|слишком|довольно)\s+большая\b", r"\1 больш+ая"),
    (r"\bбольшая\s+часть\b", "б+ольшая часть"),
    (r"\bбольшей\s+частью\b", "б+ольшей частью"),

    # Пропасть (существительное - бездна) vs Пропасть (глагол)
    (r"\b(над|в|около|у)\s+пропасти\b", r"\1 пр+опасти"),
    (r"\b(глубокая|бездонная|темная|тёмная|страшная)\s+пропасть\b", r"\1 пр+опасть"),
    (r"\b(может|должен|рискует|боится)\s+пропасть\b", r"\1 проп+асть"),
    (r"\bне\s+даст\s+пропасть\b", "не даст проп+асть"),

    # Дорогой (путь) vs Дорогой (цена / обращение)
    (r"\b(шел|шёл|пошел|пошёл|ехал|поехал)\s+дорогой\b", r"\1 дор+огой"),
    (r"\b(лесной|прямой|пыльной|широкой|длинной)\s+дорогой\b", r"\1 дор+огой"),
    (r"\b(слишком|очень|непомерно)\s+дорогой\b", r"\1 дорог+ой"),
    (r"\bмой\s+дорогой\b", "мой дорог+ой"),

    # Наречия с по- и устойчивые обороты без ложной ё (Тём / Чём)
    (r"\bпо-своему\b", "по-св+оему"),
    (r"\bпо-моему\b", "по-м+оему"),
    (r"\bпо-твоему\b", "по-тв+оему"),
    (r"\bтем\s+не\s+менее\b", "т+ем не менее"),
    (r"\bчем\s+угодно\b", "ч+ем угодно"),
    (r"\bна\s+острие\b", "на остри+е"),
]

RUSSIAN_VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")


def _sub_keep_case(pattern: str, replacement: str, text: str) -> str:
    def _repl(m):
        out = m.expand(replacement)
        if m.group(0) and m.group(0)[0].isupper():
            if out.startswith("+") and len(out) > 1:
                return "+" + out[1].upper() + out[2:]
            return out[0].upper() + out[1:]
        return out
    return re.sub(pattern, _repl, text, flags=re.IGNORECASE)


def apply_collocation_accents(text: str) -> str:
    """Расставляет знак '+' в частых омографах на основе контекста."""
    for pattern, replacement in COLLOCATION_ACCENTS:
        text = _sub_keep_case(pattern, replacement, text)
    return text


def convert_combining_accents(text: str) -> str:
    """Транслирует Unicode combining acute accent (́) в '+' перед ударной гласной."""
    if "́" not in text:
        return text
    chars = list(text)
    result = []
    i = 0
    while i < len(chars):
        if i + 1 < len(chars) and chars[i + 1] == "́":
            result.append("+")
            result.append(chars[i])
            i += 2
        else:
            result.append(chars[i])
            i += 1
    return "".join(result)


_HEADING_NUM_RE = re.compile(r"^\s*(?:(" + _R + r")|(\d{1,3}))\s*(?:[.):]\s+|[.):]?\s*$)")
# «Глава 1», «Часть 2. Изгнанные», «ТОМ 3»: слово и номер цифрами в начале заголовка (род слова для порядкового)
_HEADING_WORDS = {"глава": "femn", "часть": "femn", "книга": "femn", "песнь": "femn", "повесть": "femn",
                  "том": "masc", "раздел": "masc", "эпизод": "masc", "акт": "masc", "день": "masc", "рассказ": "masc"}
_HEADING_WORD_RE = re.compile(r"^(\s*(" + "|".join(_HEADING_WORDS) + r")\s+)(\d{1,3})"
                              r"(?=\s*(?:[.):,]\s|[.):]?\s*$)|\s+[A-ZА-ЯЁ«\"])", re.IGNORECASE)


def spoken_heading(text: str, bare: bool = True) -> str:
    """Заголовок главы для озвучки (в оглавлении файла остаётся как в книге).
    «Глава 1. Начало» -> «Глава первая. Начало», «Часть 2» -> «Часть вторая», «Том 3» -> «Том третий»
    (без этого цифра читалась количественным: «Глава один»; римские «Глава IV» и так порядковые).
    bare=True: и голый номер в начале читается как «Глава N»: «IV. РАЗДЕЛЁННЫЙ КРУГ» -> «Глава четвёртая.
    РАЗДЕЛЁННЫЙ КРУГ», «II» -> «Глава вторая», «12.» -> «Глава двенадцатая». Без этого римский номер
    читался по буквам («ИВ»). Голый номер включается, только если таких заголовков в книге два и больше."""
    # Слэши между частями заголовка («Жаррукин/Повелитель Сынов/Железный владыка») читаем с паузой
    text = re.sub(r"(?<=[А-Яа-яЁёA-Za-z0-9])\s*/\s*(?=[А-Яа-яЁёA-Za-z0-9])", ". ", text or "")
    m = _HEADING_WORD_RE.match(text)
    if m:
        n = int(m.group(3))
        if 0 < n < 200:
            return m.group(1) + _ordinal(n, "nomn", _HEADING_WORDS[m.group(2).lower()]) + text[m.end():]
        return text
    if not bare:
        return text
    m = _HEADING_NUM_RE.match(text or "")
    if not m:
        return text
    n = _roman_to_int(m.group(1)) if m.group(1) else int(m.group(2))
    if not n or not 0 < n < 200:
        return text
    rest = text[m.end():].strip()
    return f"Глава {_ordinal(n, 'nomn', 'femn')}" + (f". {rest}" if rest else ".")


# ─── Слипшиеся строки заголовка ────────────────────────────────────────
# В части fb2 при конвертации пропал перенос внутри заголовка: «ГЛАВА IIПОСОЛЬСТВО», «ЧАСТЬ ПЕРВАЯЧЕРНЫЙ
# ГОРИЗОНТ», «ПРОЛОГCOMMEDIA IMPROVVISO» (Ариман. Неумирающий, 12.12.2026). Римский номер без пробела не
# узнавался, и заголовок читался «ГЛАВА ИИПОСОЛЬСТВО»; в оглавлении тоже слитно. Номер главы бывает набран
# кириллической Х («ГЛАВА ХХИТЕРАЦИЯ»): её переводим в латинскую X, иначе номер читается буквой.
_GLUE_NUM_RE = re.compile(r"^(\s*(?i:глава|часть|книга|том)\s+)([IVXLCDMХ]+|\d{1,3})")
_GLUE_ORD_RE = re.compile(r"^(\s*(?i:часть)\s+(?:ПЕРВАЯ|ВТОРАЯ|ТРЕТЬЯ|ЧЕТВ[ЁЕ]РТАЯ|ПЯТАЯ|ШЕСТАЯ|СЕДЬМАЯ|ВОСЬМАЯ|"
                          r"ДЕВЯТАЯ|ДЕСЯТАЯ|Первая|Вторая|Третья|Четв[ёе]ртая|Пятая|Шестая|Седьмая|Восьмая|"
                          r"Девятая|Десятая))(?=[A-ZА-ЯЁ])")
_GLUE_WORD_RE = re.compile(r"^(\s*(?:ПРОЛОГ|ЭПИЛОГ|ИНТЕРЛЮДИЯ|ПРЕДИСЛОВИЕ|ПОСЛЕСЛОВИЕ|Пролог|Эпилог|Интерлюдия|"
                           r"Предисловие|Послесловие))(?=[A-ZА-ЯЁ])")


def unglue_heading(line: str) -> tuple:
    """Одна строка заголовка -> (исправленная строка, уверенность).
    Уверенность: 2 точно склейка (латинский номер или цифра вплотную к русской букве, «ПЕРВАЯЧЕРНЫЙ»,
    «ПРОЛОГCOMMEDIA»), 1 похоже на склейку («ГЛАВА ХОБЩЕНИЕ», «ЭПИЛОГУВЕРТЮРА»: бывает и настоящим словом),
    0 склейки нет. Строку с уверенностью 1 правит только unglue_titles, если в книге есть точные склейки."""
    m = _GLUE_NUM_RE.match(line)
    if m:
        head, run = m.group(1), m.group(2)
        rest = line[m.end():]
        if run.isdigit():
            if rest[:1].isalpha():
                return f"{head}{run}. {rest}", 2
            return line, 0
        # Самый длинный верный римский номер в начале: «VХЛОП» -> V + ХЛОП, «ХХИТЕРАЦИЯ» -> XX + ИТЕРАЦИЯ
        for k in range(len(run), 0, -1):
            num = run[:k].replace("Х", "X")
            if _roman_to_int(num) is None:
                continue
            tail = run[k:] + rest
            if not tail[:1].isalpha():
                # Номер стоит отдельно: только кириллическую Х в латинскую («ГЛАВА Х» -> «ГЛАВА X»)
                return (f"{head}{num}{tail}", 0) if k == len(run) else (line, 0)
            if not tail[:1].isupper():
                return line, 0
            sure = "Х" not in run[:k] and not ("A" <= tail[0] <= "Z")
            return f"{head}{num}. {tail}", 2 if sure else 1
        return line, 0
    m = _GLUE_ORD_RE.match(line)
    if m:
        return f"{m.group(1)}. {line[m.end():]}", 2
    m = _GLUE_WORD_RE.match(line)
    if m:
        word, tail = m.group(1), line[m.end():]
        if "A" <= tail[0] <= "Z" or not word.strip().isupper():
            return f"{word}. {tail}", 2  # «ПРОЛОГCOMMEDIA», «ЭпилогУвертюра»
        if re.match(r"[А-ЯЁ]{4}", tail):
            return f"{word}. {tail}", 1  # «ЭПИЛОГУВЕРТЮРА», но «ПРОЛОГАМИ» не трогаем
    return line, 0


def unglue_titles(titles: list) -> list:
    """Строки заголовков всей книги -> исправленные. Сомнительные склейки («ГЛАВА ХОБЩЕНИЕ») правятся,
    только если в книге хотя бы две точные (значит, переносы в заголовках потеряны во всей книге)."""
    fixed = [unglue_heading(t) for t in titles]
    sure = sum(1 for _, s in fixed if s == 2) >= 2
    return [new if s != 1 or sure else old for old, (new, s) in zip(titles, fixed)]


_IMP_FULL_DATE_RE = re.compile(r"(?<![\w.])(\d{1,3})\.[MМ](\d{2})(?!\w)")
_IMP_MILL_RE = re.compile(r"(?<![\w.])[MМ](\d{2})(?!\w)")
_G_FORCE_RE = re.compile(r"(?<![\w.])(-?)(\d+(?:[.,]\d+)?)\s*[Gg](?![A-Za-zА-Яа-яЁё0-9])")
_CELSIUS_RE = re.compile(r"(-?)(\d+(?:[.,]\d+)?)\s*°\s*[CС](?![A-Za-zА-Яа-яЁё])")
_BIN_CANT_RE = re.compile(r"(?<![0-9])[01]{12,}(?![0-9])")
_REDACTED_TAG_RE = re.compile(r"\[(УДАЛЕНО|ДАННЫЕ\s+ПОВРЕЖДЕНЫ|ЗАСЕКРЕЧЕНО|ВЫРЕЗАНО|ЦЕНЗУРА)[^\]]*\]", re.IGNORECASE)
_BLOCK_BAR_RE = re.compile(r"█{2,}")
_VOX_PLUS_RE = re.compile(r"(?:^|\s)\+{3,}\s*|\s*\+{3,}(?:$|\s)")


def normalize_wh40k_tech(text: str) -> str:
    """Имперские даты (004.M31, M41), перегрузки (-4G), °C, бинарный кант, рамки +++ и цензура [УДАЛЕНО]."""
    if not text:
        return text
    if "+++" in text:
        text = _VOX_PLUS_RE.sub(" ", text)
    if "█" in text:
        text = _BLOCK_BAR_RE.sub(" ", text)
    if "[" in text:
        text = _REDACTED_TAG_RE.sub(lambda m: " " + m.group(1).lower() + " ", text)
    if "0" in text or "1" in text:
        text = _BIN_CANT_RE.sub("ноль один ноль один", text)

    def _imp_full(m):
        y = int(m.group(1))
        mil = int(m.group(2))
        return f"{_cardinal(y)}, эм {_cardinal(mil)}"

    text = _IMP_FULL_DATE_RE.sub(_imp_full, text)
    text = _IMP_MILL_RE.sub(lambda m: f"эм {_cardinal(int(m.group(1)))}", text)

    def _g_sub(m):
        sign = "минус " if m.group(1) == "-" else ""
        num_s = m.group(2).replace(",", ".")
        if "." in num_s:
            ip, fp = num_s.split(".", 1)
            val = _decimal(ip, fp)
        else:
            val = _cardinal(int(num_s))
        return f"{sign}{val} джи"

    text = _G_FORCE_RE.sub(_g_sub, text)

    def _c_sub(m):
        sign = "минус " if m.group(1) == "-" else ""
        num_s = m.group(2).replace(",", ".")
        if "." in num_s:
            ip, fp = num_s.split(".", 1)
            return f"{sign}{_decimal(ip, fp)} градуса Цельсия"
        n = int(num_s)
        return f"{sign}{_cardinal(n)} {_count_form('градус', n, 'nomn')} Цельсия"

    text = _CELSIUS_RE.sub(_c_sub, text)
    return text


def normalize_text_for_speech(text: str) -> str:
    """Полный цикл нормализации текста для синтезатора."""
    if not text or not text.strip():
        return ""
    text = convert_combining_accents(text)
    text = fix_glyphs(text)
    text = normalize_wh40k_tech(text)
    text = expand_abbreviations(text)
    text = normalize_numbers_and_dates(text)
    text = normalize_titles(text)
    text = apply_collocation_accents(text)
    return text
