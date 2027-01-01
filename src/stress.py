"""
Lenin Audio Books 0.5: словари ударений.

Файл <книга>.stress.txt рядом с книгой (в input/):
    Павка = П+авка          <- применяется ко всем падежам: П+авки, П+авке, П+авкой...
    # Фросенька = Фр+осенька    <- строка с # не применяется (это подсказка)

Общий словарь stress_common.txt в корне проекта действует на все книги:
    сверлит = сверл+ит      <- только эта форма
    щавель = щав+ель *      <- со звёздочкой: все падежи
Словарь книги важнее общего.

0.8: словарь серии data/series/<серия>.stress.txt действует на все книги серии (имена, термины мира).
Он важнее общего, словарь книги важнее его. Как и в словаре книги, ударение закрепляется во всех
падежах, в том числе у имён, которых нет в словаре русского языка (Астреос, Астреоса, Астреосом).

После разметки персонажей в файл книги дописываются имена так, как их прочитает Silero
(модуль silero-stress), с пометкой, если LLM считает ударение другим.
"""
import itertools
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Tuple

VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
_WORD = r"[А-Яа-яЁё]"
_LINE = re.compile(r"^\s*([^=#]+?)\s*=\s*([^#*]+?)\s*(\*)?\s*(?:#.*)?$")
COMMON_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stress_common.txt")

HEADER = (
    "# Ударения для книги «{title}».\n"
    "# Формат: слово = сл+ово (знак + перед ударной гласной).\n"
    "# Строки с # не применяются: уберите #, чтобы закрепить ударение, или исправьте его.\n"
    "# Закреплённое ударение применяется ко всем падежам слова (Павка, Павки, Павке...).\n"
)


def stress_path(input_file: str) -> str:
    return os.path.splitext(input_file)[0] + ".stress.txt"


def valid(word: str, stressed: str) -> bool:
    if stressed.replace("+", "") != word:
        return False
    return all(len(re.findall(rf"\+[{VOWELS}]", p)) == 1 and p.count("+") == 1 for p in stressed.split())


def parse_entries(text: str) -> List[Tuple[str, str, bool]]:
    """Применяемые строки (без #): (слово, ударение, есть ли * «все формы»)."""
    result = []
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        m = _LINE.match(raw)
        if m:
            word, stressed = m.group(1).strip(), m.group(2).strip()
            if "+" not in word and valid(word, stressed):
                result.append((word, stressed, bool(m.group(3))))
    return result


def parse(text: str) -> Dict[str, str]:
    """Только применяемые строки (без #)."""
    return {w: s for w, s, _ in parse_entries(text)}


def read_common() -> str:
    if os.path.exists(COMMON_FILE):
        with open(COMMON_FILE, "r", encoding="utf-8") as f:
            return f.read()
    return ""


def write_common(text: str) -> None:
    tmp = COMMON_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    os.replace(tmp, COMMON_FILE)


def read_text(input_file: str) -> str:
    p = stress_path(input_file)
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    return ""


def write_text(input_file: str, text: str) -> None:
    with open(stress_path(input_file), "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")


def mentioned_words(text: str) -> set:
    """Все слова, упомянутые в файле (и в применяемых, и в закомментированных строках)."""
    out = set()
    for raw in text.splitlines():
        m = _LINE.match(raw.lstrip("# ").strip())
        if m:
            out.add(m.group(1).strip().lower())
    return out


# ─── Применение к тексту ────────────────────────────────────────────────

_ENDINGS_CONS = ("а", "у", "ом", "е", "ы", "ов", "ам", "ами", "ах", "и", "ой", "ей", "ю", "я", "ем")
_ENDINGS = {  # окончание начальной формы -> окончания других падежей (имена и термины, которых нет в словаре)
    "ий": ("ия", "ию", "ием", "ии", "иев", "иям", "иями", "иях"),
    "ия": ("ии", "ию", "ией", "иею", "ий", "иям", "иями", "иях"),
    "ей": ("ея", "ею", "еем", "ее", "еи", "еев", "еям", "еями", "еях"),
    "й": ("я", "ю", "ем", "е", "и", "ев", "ям", "ями", "ях"),
    "ь": ("я", "ю", "ем", "е", "и", "ей", "ью", "ям", "ями", "ях"),
    "а": ("ы", "и", "е", "у", "ой", "ою", "ам", "ами", "ах"),
    "я": ("и", "е", "ю", "ей", "ею", "ям", "ями", "ях"),
}


_ADJ_ENDINGS = {  # прилагательные-термины, которых нет в словаре: керамитовый, терранский, болтерный
    "ый": ("ого", "ому", "ым", "ом", "ая", "ой", "ою", "ую", "ое", "ые", "ых", "ыми"),
    "кий": ("кого", "кому", "ким", "ком", "кая", "кой", "кою", "кую", "кое", "кие", "ких", "кими"),
    "гий": ("гого", "гому", "гим", "гом", "гая", "гой", "гою", "гую", "гое", "гие", "гих", "гими"),
    "хий": ("хого", "хому", "хим", "хом", "хая", "хой", "хою", "хую", "хое", "хие", "хих", "хими"),
}


def _guessed_forms(word: str) -> List[str]:
    """Падежные формы незнакомого словарю слова по окончанию: Астреос -> Астреоса, Астреосом...; Тизка -> Тизки;
    керамитовый -> керамитовую, керамитовых."""
    low = word.lower()
    if len(low) > 5:
        for end, endings in _ADJ_ENDINGS.items():
            if low.endswith(end):
                stem = word[: len(word) - len(end)]
                return [stem + e for e in endings]
    for end, endings in _ENDINGS.items():
        if low.endswith(end):
            stem = word[: len(word) - len(end)]
            return [stem + e for e in endings]
    if low[-1:] in "бвгджзклмнпрстфхцчшщ":
        return [word + e for e in _ENDINGS_CONS]
    return []  # на о, е, и, у: обычно не склоняется (Просперо, Гелио)


def expand_forms(entries: Dict[str, str]) -> Dict[str, str]:
    """
    Слово -> все его формы с тем же местом ударения, если ударение в основе.
    Формы берутся из словаря pymorphy3; для имён и терминов, которых в словаре нет (Астреос, варп, Тизка),
    ещё и по типичным окончаниям, кроме совпавших с настоящими словами русского языка.
    """
    forms = dict(entries)
    try:
        import pymorphy3
        morph = pymorphy3.MorphAnalyzer()
    except Exception:
        return forms
    taken = {k.lower() for k in forms}
    for word, stressed in entries.items():
        if " " in word:
            continue
        idx = stressed.index("+")  # позиция ударной гласной в исходном слове
        p = morph.parse(word)[0]
        candidates = [f.word for f in p.lexeme]
        expected = {g.lower() for g in _guessed_forms(word)}  # падежи по окончанию: «пласталь» -> «пластали»
        if not p.is_known or {"Name", "Surn", "Geox"} & set(str(p.tag).replace(" ", ",").split(",")):
            for g in _guessed_forms(word):
                gp = morph.parse(g.lower())[0]
                if gp.is_known and gp.normal_form != p.normal_form and "Name" not in gp.tag and "Surn" not in gp.tag:
                    continue  # «Марота» не трогаем, если это настоящее слово с другим смыслом
                candidates.append(g)
        for form in candidates:
            if len(form) > idx and form[: idx + 1].lower() == word[: idx + 1].lower() and form.lower() not in taken:
                if form.lower() != word.lower() and form.lower() not in expected and _other_word(morph, form, p):
                    continue
                forms[form] = form[:idx] + "+" + form[idx:]
                taken.add(form.lower())
    return forms


def _other_word(morph, form: str, p) -> bool:
    """Форма из догадки pymorphy, которая на деле другое обычное слово: «орда» у «Ордо», «крутой» у «крутам»,
    «гора» у «Гором» (К5 владельца проекта, 12.12.2026). Ей ударение термина не ставим."""
    fp = morph.parse(form.lower())[0]
    if not fp.is_known or {"Name", "Surn", "Patr", "Geox"} & set(str(fp.tag).replace(" ", ",").split(",")):
        return False
    return not p.is_known or fp.normal_form != p.normal_form


def _match_case(src: str, stressed: str) -> str:
    if src.isupper() and len(src) > 1:
        return stressed.upper()
    i = 1 if stressed.startswith("+") else 0  # «+Отдал»: регистр у буквы, а не у плюса
    first = stressed[i:i + 1].upper() if src[:1].isupper() else stressed[i:i + 1].lower()
    return stressed[:i] + first + stressed[i + 1:]


_compiled: Dict[int, tuple] = {}


def _pattern(forms: Dict[str, str]):
    """Одно регулярное выражение на весь словарь (длинные слова раньше коротких)."""
    hit = _compiled.get(id(forms))
    if hit and hit[0] is forms:
        return hit[1], hit[2]
    lookup = {}
    for word in sorted(forms, key=len, reverse=True):
        lookup.setdefault(word.lower(), forms[word])
    letter_or_plus = "[А-Яа-яЁё+]"  # не трогаем части слов и слова, где ударение уже стоит
    alts = "|".join(re.escape(w) for w in sorted(lookup, key=len, reverse=True))
    pattern = re.compile(rf"(?<!{letter_or_plus})({alts})(?!{letter_or_plus})", re.IGNORECASE)
    _compiled.clear()
    _compiled[id(forms)] = (forms, pattern, lookup)
    return pattern, lookup


def apply(text: str, forms: Dict[str, str]) -> str:
    if not forms or not text:
        return text
    pattern, lookup = _pattern(forms)
    return pattern.sub(lambda m: _match_case(m.group(1), lookup[m.group(1).lower()]), text)


def _with_yo_variants(forms: Dict[str, str]) -> Dict[str, str]:
    """В книгах ё часто пишут как е: щавелём -> ещё и «щавелем», если это не другое слово (всё/все)."""
    extra = {}
    try:
        import pymorphy3
        morph = pymorphy3.MorphAnalyzer()
    except Exception:
        morph = None
    lower = {k.lower() for k in forms}
    for word, stressed in forms.items():
        if "ё" not in word.lower():
            continue
        plain = word.replace("ё", "е").replace("Ё", "Е")
        if plain.lower() in lower:
            continue
        if morph and any(p.word == plain.lower() for p in morph.parse(plain.lower())):
            continue  # «все», «осел»: без ё это самостоятельное слово
        extra[plain] = stressed
    return {**forms, **extra}


def common_forms() -> Dict[str, str]:
    """Общий словарь: точные формы, а со * все формы слова."""
    entries = parse_entries(read_common())
    exact = {w: s for w, s, star in entries}
    starred = {w: s for w, s, star in entries if star}
    return {**expand_forms(starred), **exact} if starred else exact


def series_path(series_name: str) -> str:
    from src import series as series_db
    return os.path.join(series_db.SERIES_DIR, series_db.slug(series_name) + ".stress.txt")


def read_series(series_name: str) -> str:
    p = series_path(series_name) if series_name else ""
    if p and os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    return ""


def book_series_name(input_file: Optional[str]) -> str:
    if not input_file:
        return ""
    from src import series as series_db
    return series_db.book_series(input_file)


# ─── Словари вселенных (Warhammer 40 000 и т. п.): общие для всех книг мира, хранятся в git ───

UNIVERSE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "universes")
_MARKERS_LINE = re.compile(r"^#\s*признаки:\s*(.+)$", re.MULTILINE)


def list_universes() -> List[str]:
    if not os.path.isdir(UNIVERSE_DIR):
        return []
    return sorted(f[:-len(".stress.txt")] for f in os.listdir(UNIVERSE_DIR) if f.endswith(".stress.txt"))


def read_universe(name: str) -> str:
    p = os.path.join(UNIVERSE_DIR, name + ".stress.txt") if name else ""
    if p and os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    return ""


_RULES_LINE = re.compile(r"^#\s*правила:\s*([^#\n]+)", re.MULTILINE)


def universe_rules(name: str) -> set:
    """Правила чтения из шапки словаря вселенной: «# правила: номер-название» («Истваан V» -> «Истваан пять»)."""
    m = _RULES_LINE.search(read_universe(name)) if name else None
    return {w.strip().lower() for w in m.group(1).split(",") if w.strip()} if m else set()


def _book_raw(input_file: str, limit: int = 3_000_000) -> str:
    try:
        with open(input_file, "rb") as f:
            data = f.read(limit)
    except OSError:
        return ""
    for enc in ("utf-8", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


_SERIES_LINE = re.compile(r"^#\s*серии:\s*(.+)$", re.MULTILINE)
_FB2_SEQUENCE = re.compile(r"<sequence[^>]*?name\s*=\s*[\"']([^\"']+)", re.IGNORECASE)


def _norm_series(s: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]", "", s.lower())


def book_universe(input_file: Optional[str] = None, series_name: str = "", text: Optional[str] = None) -> str:
    """
    Вселенная книги по шапке словаря вселенной:
      - «# серии:» серия книги (тег sequence в fb2 или серия из базы Lenin) содержит одно из этих названий
        («Warhammer 40.000», «Ересь Хоруса», «Ариман»);
      - «# признаки:» в тексте (вместе со словарём серии) не меньше 4 разных признаков и не меньше 8 упоминаний
        («варп», «болтер», «псайкер»). Так «Сепультурум» попадает в Warhammer 40 000, а Гоголь и Пелевин нет.
    """
    raw = text if text is not None else ((_book_raw(input_file) if input_file else "") + "\n" + read_series(series_name))
    if not raw.strip() and not series_name:
        return ""
    seqs = [_norm_series(s) for s in _FB2_SEQUENCE.findall(raw[:200_000])] + [_norm_series(series_name or "")]
    if input_file:  # «Фрэнч Джон. Ариман Рука Праха.txt»: у txt нет описания, серия видна только в имени файла
        seqs.append(_norm_series(os.path.splitext(os.path.basename(input_file))[0]))
    seqs = [s for s in seqs if s]
    best, best_score = "", 0
    for name in list_universes():
        head = read_universe(name)
        m_ser = _SERIES_LINE.search(head)
        if m_ser:
            names = [_norm_series(w) for w in m_ser.group(1).split(",") if _norm_series(w)]
            if any(n in s for n in names for s in seqs):
                return name
        m = _MARKERS_LINE.search(head)
        if not m:
            continue
        markers = [w.strip() for w in m.group(1).split(",") if w.strip()]
        counts = [len(re.findall(rf"(?<![А-Яа-яЁё]){re.escape(w)}", raw, re.IGNORECASE)) for w in markers]
        distinct, total = sum(c > 0 for c in counts), sum(counts)
        if distinct >= 4 and total >= 8 and distinct > best_score:
            best, best_score = name, distinct
    return best


def resolve_universe(choice: str, input_file: Optional[str] = None, series_name: str = "") -> str:
    """Выбор вселенной в вебе: "" = определить по книге, "none" = без вселенной, иначе имя словаря из universes/
    (короткие рассказы без серии и терминов сами не узнаются, их вселенную задают вручную)."""
    choice = (choice or "").strip()
    if choice == "none":
        return ""
    if choice and choice in list_universes():
        return choice
    return book_universe(input_file, series_name or "")


def universe_title(name: str) -> str:
    """Название для людей из первой строки словаря: «# Ударения вселенной Warhammer 40 000 (...)» -> «Warhammer 40 000»."""
    m = re.match(r"#\s*Ударения вселенной\s+([^(:\n]+)", read_universe(name)) if name else None
    return m.group(1).strip() if m else name


def _auto_words(text: str) -> set:
    """Слова из строк с пометкой «# авто» (автоматически сгенерированные догадки)."""
    return {
        m.group(1).strip().lower()
        for m in (_LINE.match(r) for r in text.splitlines()
                  if not r.lstrip().startswith("#") and re.search(r"#\s*авто", r))
        if m
    }


def load_forms(input_file: Optional[str] = None, series_name: Optional[str] = None,
               universe: Optional[str] = None) -> Dict[str, str]:
    """Общий словарь < словарь вселенной < словарь серии < словарь книги (каждый следующий важнее).
    Вселенная, серия и книга: все формы слова.
    Авто-строки («# авто») в словаре серии/книги НЕ перебивают курируемый словарь вселенной
    (ручные правки без «# авто» по-прежнему имеют приоритет)."""
    forms = common_forms()
    if series_name is None:
        series_name = book_series_name(input_file)
    if universe is None:
        universe = book_universe(input_file, series_name or "") if (input_file or series_name) else ""
    universe_keys = set()
    layers = [
        ("universe", read_universe(universe) if universe else ""),
        ("series", read_series(series_name) if series_name else ""),
        ("book", read_text(input_file) if input_file else ""),
    ]
    for kind, raw in layers:
        layer = parse(raw)
        if not layer:
            continue
        if kind in ("series", "book") and universe_keys:
            auto_w = _auto_words(raw)
            if auto_w:
                layer = {w: v for w, v in layer.items() if not (w.lower() in auto_w and w.lower() in universe_keys)}
                if not layer:
                    continue
        # Авто-строки с обычными словами («Голос», «Старик»: так зовут персонажа) только в этой форме:
        # у таких слов ударение в падежах переходит (голос+а, старик+а), остальные формы читает Silero
        exact = _auto_ordinary(raw)
        layer_forms = expand_forms({w: v for w, v in layer.items() if w not in exact})
        layer_forms.update({w: v for w, v in layer.items() if w in exact})
        taken = {k.lower() for k in layer_forms}
        if kind == "universe":
            universe_keys.update(taken)
        forms = {k: v for k, v in forms.items() if k.lower() not in taken}
        forms.update(layer_forms)
    return _with_yo_variants(forms) if forms else {}


# ─── Как читать: слово при озвучке звучит не так, как написано ─────────
# Строка «слово => как читать» в любом словаре (общий, вселенной, серии, книги; следующий важнее).
# Пример из словаря Warhammer: «Вааа => В+ааах» (клич орков WAAAGH в переводах пишут «Ваааа!», а звучит он
# «Вааах!»; найдено 10.12.2026 по озвучке друга). Три и больше одинаковых букв подряд значат «сколько угодно
# таких букв, от трёх»: «Вааа» ловит и «Вааа!», и «Ваааааа!», но не «Ваааагх» и не часть другого слова.
# Строки ударений («слово = сл+ово») эту запись не видят: у неё другие буквы, valid() её отбрасывает.

_SAY_LINE = re.compile(r"^\s*([А-Яа-яЁё\-'’`]+)\s*=>\s*([^#]+?)\s*(?:#.*)?$")


def parse_sayings(text: str) -> List[Tuple[str, str]]:
    out = []
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        m = _SAY_LINE.match(raw)
        if m:
            out.append((m.group(1), m.group(2)))
    return out


from functools import lru_cache as _lru_cache

_SHARED_MORPH = None


def _get_morph():
    global _SHARED_MORPH
    if _SHARED_MORPH is None:
        import pymorphy3
        _SHARED_MORPH = pymorphy3.MorphAnalyzer()
    return _SHARED_MORPH


@_lru_cache(maxsize=50000)
def _morph_parse(w_low: str):
    return _get_morph().parse(w_low)


@_lru_cache(maxsize=512)
def _compiled_say_exact(word: str, flags: int):
    return re.compile(rf"(?<![А-Яа-яЁё+]){_say_regex(word)}(?![А-Яа-яЁё+])", flags)


@_lru_cache(maxsize=512)
def _compiled_say_suf(word: str, flags: int):
    return re.compile(rf"(?<![А-Яа-яЁё+]){_say_regex(word)}([а-яё]{{0,3}})(?![А-Яа-яЁё+])", flags)

def _say_regex(word: str) -> str:
    parts = []
    for run in re.finditer(r"(.)\1*", word):
        ch, n = run.group(1), len(run.group(0))
        if ch in "'’`":
            parts.append("['’`]")
        else:
            parts.append(re.escape(ch) + ("{3,}" if n >= 3 else f"{{{n}}}" if n > 1 else ""))
    return "".join(parts)


def load_sayings(input_file: Optional[str] = None, series_name: Optional[str] = None,
                 universe: Optional[str] = None) -> List[Tuple[str, str]]:
    """Замены «как читать» из всех словарей книги; у одного слова побеждает более важный словарь."""
    out: Dict[str, Tuple[str, str]] = {}
    for raw in (read_common(), read_universe(universe) if universe else "",
                read_series(series_name) if series_name else "", read_text(input_file) if input_file else ""):
        for word, say in parse_sayings(raw):
            out[word.lower()] = (word, say)
    return list(out.values())


_say_morph = []


def _ordinary_cases(word: str) -> Optional[set]:
    """Падежи обычного (не имени и не сокращения) прочтения слова; None, если обычного прочтения у слова нет.
    Сокращения отбрасываются: у «гор» есть «гор.» (городской) во всех падежах, иначе «Гор кивнул» не узнать."""
    if not _say_morph:
        import pymorphy3
        _say_morph.append(pymorphy3.MorphAnalyzer())
    ps = [p for p in _say_morph[0].parse(word.lower())
          if p.is_known and not ((_NAME_TAGS | {"Abbr"}) & set(str(p.tag).replace(" ", ",").split(",")))]
    return {p.tag.case for p in ps} if ps else None


def _say_sentence_start(s: str, pos: int) -> bool:
    before = re.sub(r"[\s«\"„“'(]*$", "", s[max(0, pos - 60):pos])
    before = re.sub(r"(^|[.!?…:])\s*[-–—]$", r"\1", before).rstrip()
    return not before or before[-1] in ".!?…"


def apply_sayings(text: str, sayings: List[Tuple[str, str]]) -> str:
    for word, say in sayings:
        cases = _ordinary_cases(word) if word[:1].isupper() and word[1:].islower() else None
        if cases is not None:
            # Обычное слово, записанное в словаре с большой буквы, это имя: «Гор => Хорус» (так Хоруса зовут старые
            # переводы), а «гор» (горы) не трогаем. В начале предложения только если обычное слово там не стоит
            # подлежащим или дополнением: «Гор кивнул» -> «Хорус кивнул», но «Гора возвышалась», «Горе подкосило её»
            anywhere = not cases & {"nomn", "accs"}
            text = re.sub(rf"(?<![А-Яа-яЁё+]){_say_regex(word)}(?![А-Яа-яЁё+])",
                          lambda m, s=say, a=anywhere: s if a or not _say_sentence_start(m.string, m.start())
                          else m.group(0), text)
            continue
        if len(word) > 1 and word.isupper():
            # Сокращение капсом («СПО => эс-пэ-+о»): только капсом (иначе «ЭМИ» задело бы имя «Эми»),
            # окончание остаётся: «БТРы» -> «бэ-тэ-+эры»
            text = re.sub(rf"(?<![А-Яа-яЁё+]){_say_regex(word)}([а-яё]{{0,3}})(?![А-Яа-яЁё+])",
                          lambda m, s=say: s + m.group(1), text)
            continue
        text = re.sub(rf"(?<![А-Яа-яЁё+]){_say_regex(word)}(?![А-Яа-яЁё+])",
                      lambda m, s=say: _match_case(m.group(0), s), text, flags=re.IGNORECASE)
    return text



# ─── Контекстные правила WH40k: «Гор -> Хорус» и «круты/крута -> кр+уты/кр+ута» ───
_GOR_BOOK_MARKERS = re.compile(
    r"\b(?:Воител[ьяею]\s+Гор[ауе]?|примарх[ауе]?\s+Гор[ауе]?|Ерес[ьи]\s+Гора|Сын(?:ы|ов|ам|ами|ах)\s+Гора|Гор[ауе]?\s+Луперкал\w*|Магистр\w*\s+Войны\s+Гор[ауе]?|Владык\w*\s+Гор[ауе]?)\b"
)
_HORUS_PRESENT_RE = re.compile(r"\bХорус[ауе]?(?:ом)?\b")
_KROOT_BOOK_MARKERS = re.compile(
    r"\b(?:тау|т['’`]ау|крутов|круут\w*|гуэ['’`]ла|шас['’`]\w*|круту|крутам|крутами|крутах)\b",
    re.IGNORECASE,
)

_GOR_MAP = {"Гор": "Хорус", "Гора": "Хоруса", "Гору": "Хорусу", "Гором": "Хорусом", "Горе": "Хорусе"}
_GOR_WORD_RE = re.compile(r"(?<![А-Яа-яЁё+])(Гор(?:а|у|ом|е)?)(?![А-Яа-яЁё+])")
_GOR_GEO_LEFT_RE = re.compile(
    r"(?:\b(?:величественная|огромная|высокая|снежная|ч[её]рная|священная|каменная|старая|древняя|"
    r"эта|та|сама|склон\w*|вершин\w*|подножи\w*|на|к|ко|по|у|над|под|из-за|возле|около|вокруг|через)\s+$|"
    r"\b[а-яё]{3,}(?:ая|яя)\s+$)",
    re.IGNORECASE,
)
_GOR_GEO_RIGHT_RE = re.compile(
    r"^\s+(?:была|стояла|возвышалась|росла|уходила|нависала|тянулась|скрывалась|горела|рухнула|"
    r"побежд[её]нным|мне|тебе|нам|вам|им|тому|тем|людям)\b",
    re.IGNORECASE,
)

_KROOT_WORD_RE = re.compile(r"(?<![А-Яа-яЁё+])([Кк]рут(?:ы|а))(?![А-Яа-яЁё+])")
_KROOT_INANIMATE_RE = re.compile(
    r"\b(?:троп\w*|лестниц\w*|склон\w*|берег\w*|гор[аыуе]?|ступен\w*|подъ[её]м\w*|"
    r"спуск\w*|обрыв\w*|стен\w*|скал\w*|дорог\w*|поворот\w*|вираж\w*|уступ\w*|откос\w*)\b",
    re.IGNORECASE,
)


def detect_universe_book_flags(full_text: str, universe: str) -> Dict[str, bool]:
    """Определяет книжные флаги контекстных правил вселенной (WH40k: перевод «Гор», наличие Тау/крутов)."""
    if (universe or "").lower() != "warhammer40k" or not full_text:
        return {}
    return {
        "horus_as_gor": bool(_GOR_BOOK_MARKERS.search(full_text)) and not bool(_HORUS_PRESENT_RE.search(full_text)),
        "has_kroot": bool(_KROOT_BOOK_MARKERS.search(full_text)),
    }


def apply_universe_contextual(text: str, universe: str, book_flags: Optional[Dict[str, bool]] = None) -> str:
    """Контекстные замены WH40k: «Гор -> Хорус» и «круты/крута -> кр+уты/кр+ута» только при книжных маркерах."""
    if not text or (universe or "").lower() != "warhammer40k" or not book_flags:
        return text
    if book_flags.get("horus_as_gor") and "Гор" in text:
        def _gor_sub(m):
            w = m.group(1)
            left = text[max(0, m.start() - 32):m.start()]
            right = text[m.end():min(len(text), m.end() + 32)]
            if w in ("Гора", "Гору", "Горе"):
                if _GOR_GEO_LEFT_RE.search(left) or _GOR_GEO_RIGHT_RE.search(right):
                    return w
            # «Горе побеждённым!» / «Гора возвышалась» в начале предложения
            if w in ("Гора", "Горе") and _GOR_GEO_RIGHT_RE.search(right):
                return w
            return _GOR_MAP.get(w, w)
        text = _GOR_WORD_RE.sub(_gor_sub, text)

    if book_flags.get("has_kroot") and ("крут" in text.lower()):
        def _kroot_sub(m):
            w = m.group(1)
            lo = max(0, m.start() - 35)
            hi = min(len(text), m.end() + 35)
            left_cl = re.split(r"[.!?;:]", text[lo:m.start()])[-1]
            right_cl = re.split(r"[.!?;:]", text[m.end():hi])[0]
            if _KROOT_INANIMATE_RE.search(left_cl + " " + right_cl):
                return w
            return w[:2] + "+" + w[2:]
        text = _KROOT_WORD_RE.sub(_kroot_sub, text)

    return text

# ─── Омограф «все/всё» ─────────────────────────────────────────────────

_VSE_TOK = re.compile(r"[А-Яа-яЁё+]+")
_VSE_YO_NEXT = {"равно", "же", "ещё", "еще", "таки", "время", "то", "так"}
_VSE_PL_PRON = {"мы", "вы", "они"}
_VSE_PL_POS = {"NOUN", "ADJF", "PRTF", "NPRO"}
_VSE_STARTERS = {"и", "а", "но", "тут", "тогда"}
_VSE_PL_NEXT = {"тут", "здесь", "там", "вместе", "рядом", "дома", "равны", "живы", "мертвы", "целы", "готовы"}
_VSE_PL_INTRANS = {
    "говорят", "поступят", "поступают", "думают", "молчат", "живут", "умрут", "умирают",
    "придут", "уйдут", "спят", "бегут", "смеются", "кричат", "твердят", "верят", "ждут",
}
_VSE_ACC_PREP = {"через", "сквозь", "про", "за"}
_vse_morph = []


def _vse_choice(text: str, toks: list, i: int) -> Optional[str]:
    """«все», «всё» или None (пусть решает Silero) по соседним словам."""
    m = toks[i]
    prev = toks[i - 1].group(0).replace("+", "").lower() if i else None
    nxt = toks[i + 1].group(0).replace("+", "").lower() if i + 1 < len(toks) else None
    gap_before = text[toks[i - 1].end():m.start()] if i else text[:m.start()]
    gap_after = text[m.end():toks[i + 1].start()] if nxt else text[m.end():]
    end = nxt is None or bool(re.search(r"[.,!?;:\u2014\u2013…-]", gap_after))
    if nxt == "кроме" and "," in gap_after:
        return "все"  # «все, кроме неё»
    if nxt and not end:
        # 1) «они/мы/вы все <слово>» (кроме «всё равно/ещё/время/же/таки»): «они все снаружи остались» -> все
        if prev in _VSE_PL_PRON and not re.search(r"\S", gap_before) and nxt not in {"равно", "ещё", "еще", "время", "же", "таки"}:
            return "все"
        # 2) «не все ещё <глагол/причастие мн.ч.>» («не все ещё улетели») -> все
        if prev == "не" and not re.search(r"\S", gap_before) and nxt in ("ещё", "еще"):
            if not _vse_morph:
                import pymorphy3
                _vse_morph.append(pymorphy3.MorphAnalyzer())
            morph = _vse_morph[0]
            for k in range(i + 2, min(i + 5, len(toks))):
                if re.search(r"[.!?;:,]", text[toks[k - 1].end():toks[k].start()]):
                    break
                kp = _morph_parse(toks[k].group(0).replace("+", "").lower())
                if kp and any(p.tag.POS in ("VERB", "PRTS", "ADJS") and "plur" in p.tag for p in kp[:2]):
                    return "все"
        if nxt in _VSE_YO_NEXT:
            return "всё"  # всё равно, всё же, всё время
        if nxt in _VSE_PL_NEXT:
            return "все"  # вы все тут, они все здесь, они все равны
        if i + 3 < len(toks) and toks[i + 2].group(0).lower() == "и" and toks[i + 3].group(0).replace("+", "").lower() == nxt:
            return "всё"  # всё новые и новые
        if not _vse_morph:
            import pymorphy3
            _vse_morph.append(pymorphy3.MorphAnalyzer())
        morph = _vse_morph[0]
        check_word = nxt
        if i + 2 < len(toks) and text[toks[i + 1].end():toks[i + 2].start()] == "-":
            check_word = toks[i + 2].group(0).replace("+", "").lower()
        parses = _morph_parse(check_word)
        t = parses[0].tag
        if "COMP" in t:
            # 3) «А все выше званием ... могли» -> все (но «Ребята всё чаще выходят» -> всё!)
            if nxt in ("выше", "ниже", "старше", "моложе"):
                if i + 2 < len(toks) and not re.search(r"[.!?;:,]", text[toks[i + 1].end():toks[i + 2].start()]):
                    p2 = _morph_parse(toks[i + 2].group(0).replace("+", "").lower())
                    if p2 and any(p.tag.POS == "NOUN" and "ablt" in p.tag for p in p2[:2]):
                        return "все"
            return "всё"  # всё больше, всё чаще
        if t.POS in {"PRTS", "ADJS"} and "neut" in t and "sing" in t:
            return "всё"  # всё кончено, всё готово
        if t.POS == "VERB" and "past" in t and "neut" in t:
            return "всё"  # всё было, всё кончилось
        if t.POS in _VSE_PL_POS and all("plur" in q.tag for q in parses[:2]):
            return "все"  # все люди, все эти, все они
        if check_word != nxt and t.POS in _VSE_PL_POS and any("plur" in q.tag and ("nomn" in q.tag or "accs" in q.tag) for q in parses[:3]):
            return "все"  # Все вокс-системы, все кин-щиты
        if prev in _VSE_ACC_PREP and t.POS in _VSE_PL_POS and any("plur" in q.tag and "accs" in q.tag for q in parses[:3]):
            return "все"  # через все Исчисления
        starts = not prev or re.search(r"\S", gap_before) or prev in _VSE_STARTERS
        if t.POS == "VERB" and "plur" in t and starts:
            return "все"  # «Все засмеялись.»
        if nxt in ("в", "на") and starts:
            for k in range(i + 2, min(i + 5, len(toks))):
                if re.search(r"[.!?;:]", text[toks[k - 1].end():toks[k].start()]):
                    break
                kt = _morph_parse(toks[k].group(0).replace("+", "").lower())[0].tag
                if kt.POS == "VERB" and "plur" in kt:
                    return "все"  # «и все в столице умрут»
    if prev and not re.search(r"\S", gap_before) and end:
        if prev in _VSE_PL_PRON or prev == "не" or prev in _VSE_PL_INTRANS:
            return "все"  # «Вы все, мои сыны», «не все.», «так говорят все.»
        if prev == "это":
            return "всё"  # «это всё.»
    return None


def mark_vse(text: str) -> str:
    """
    Silero путает «все» и «всё» («Всё засмеялись», «Всё мы видим»). Где соседние слова подсказывают
    однозначно, пишем «всё» или «вс+е» (слово с плюсом ударятор Silero не меняет), остальное решает Silero.
    Трогаем только «все», написанные без ё: «всё» автора остаётся.
    """
    if not text or not re.search(r"(?<![А-Яа-яЁё+])[Вв]се(?![А-Яа-яЁё+])", text):
        return text
    toks = list(_VSE_TOK.finditer(text))
    out, last = [], 0
    for i, m in enumerate(toks):
        if m.group(0).lower() != "все":
            continue
        d = _vse_choice(text, toks, i)
        if d:
            new = "всё" if d == "всё" else "вс+е"
            if m.group(0)[0].isupper():
                new = new[0].upper() + new[1:]
            out += [text[last:m.start()], new]
            last = m.end()
    return "".join(out) + text[last:] if out else text


# ─── Просторечное написание («диталями», «сиводня», «пускавой») ──────────

# Речь орков, деревенских, пьяных переводчики пишут «как слышится»: безударное о -> а, е/я -> и, г в «-ого» -> в.
# Silero таких слов не знает и ставит ударение наугад («д+италями», «сиводн+я», «пр+ашу», «ч+ево»).
# Ищем настоящее слово обратными заменами (оно должно быть в словаре pymorphy3) и берём его ударение:
# «диталями» -> «деталями» (дет+алями) -> «дит+алями». Так пишут только безударные гласные, поэтому
# кандидат с ударением на заменённой букве не годится; если настоящие слова расходятся, решает Silero.
_DIALECT_SWAP = {"а": "о", "и": "ея"}
_DIALECT_VOWELS = "аеёиоуыэюя"
_DIALECT_TOK = re.compile(r"(?<![А-Яа-яЁё+])[А-Яа-яЁё]+(?![А-Яа-яЁё+])")
_DIALECT_EDGE = " \t\n«»\"„“”'—–-"
_DIALECT_MAX = 3000  # больше вариантов замен у слова не перебираем (очень длинные слова)
_dialect_morph = []
_dialect_cache: Dict[str, Optional[int]] = {}


def _dialect_candidates(w: str):
    opts = []
    for i, ch in enumerate(w):
        o = [ch] + list(_DIALECT_SWAP.get(ch, ""))
        if ch == "в" and 0 < i < len(w) - 1 and w[i - 1] in _DIALECT_VOWELS and w[i + 1] == "о":
            o.append("г")  # чево, сиводня, аднаво
        opts.append(o)
    pos = [i for i, o in enumerate(opts) if len(o) > 1]
    total = 1
    for i in pos:
        total *= len(opts[i])
    if not pos or total > _DIALECT_MAX:
        return
    for combo in itertools.product(*[opts[i] for i in pos]):
        swapped = tuple(i for i, ch in zip(pos, combo) if ch != w[i])
        if swapped:
            c = list(w)
            for i, ch in zip(pos, combo):
                c[i] = ch
            yield "".join(c), swapped


def dialect_stress(word: str, accentor) -> Optional[str]:
    """«диталями» -> «дит+алями» (как «деталями»). None: слово есть в словаре, похожего настоящего нет
    или настоящие слова расходятся в ударении. accentor: ударятор silero-stress (строка -> строка с «+»)."""
    w = word.lower()
    if w not in _dialect_cache:
        stress = None
        if sum(ch in _DIALECT_VOWELS for ch in w) >= 2:
            if not _dialect_morph:
                import pymorphy3
                _dialect_morph.append(pymorphy3.MorphAnalyzer())
            morph = _dialect_morph[0]
            if not morph.word_is_known(w):
                found = [(c, sw) for c, sw in _dialect_candidates(w) if morph.word_is_known(c)]
                fewest = min((len(sw) for _, sw in found), default=0)
                idx = set()
                for c, sw in found:
                    if len(sw) != fewest:
                        continue
                    a = accentor(c)
                    p = a.find("+")
                    same = a.replace("+", "").lower().replace("ё", "е") == c.replace("ё", "е")
                    idx.add(p if p >= 0 and same and p not in sw else None)
                if len(idx) == 1 and None not in idx:
                    stress = idx.pop()
        _dialect_cache[w] = stress
    p = _dialect_cache[w]
    return None if p is None else word[:p] + "+" + word[p:]


def _sentence_start(text: str, pos: int) -> bool:
    pre = text[:pos][-12:].rstrip(_DIALECT_EDGE)
    return pre[-1] in ".!?…" if pre else not text[:pos].strip(_DIALECT_EDGE)


def _dialect_names(script: List[Dict]) -> set:
    """Слова, что в сценарии пишутся с заглавной посреди фразы: имена и названия (Макари, Сиамак)."""
    names = set()
    for e in script:
        text = e.get("text") or ""
        for m in _DIALECT_TOK.finditer(text):
            if m.group(0)[0].isupper() and not _sentence_start(text, m.start()):
                names.add(m.group(0).lower())
    return names


def _dialect_marks(text: str, accentor, names: set) -> Tuple[int, list]:
    """(сколько слов в тексте, [(начало, конец, слово с ударением)]). Имена не трогаем: с заглавной берём
    только первое слово предложения («Чево?», «Тагда пашли!»), и только если оно не встречается как имя."""
    n, marks = 0, []
    for m in _DIALECT_TOK.finditer(text):
        n += 1
        t = m.group(0)
        if len(t) > 1 and t.isupper() or t.lower() in names:
            continue
        if t[0].isupper() and not _sentence_start(text, m.start()):
            continue
        s = dialect_stress(t, accentor)
        if s:
            marks.append((m.start(), m.end(), s))
    return n, marks


def mark_dialect(script: List[Dict], accentor, min_words: int = 3, min_share: float = 0.02) -> Tuple[List[Dict], Dict[str, int]]:
    """
    Ударения в просторечном написании, только у тех, кто так говорит: у персонажа (рассказчика) не меньше
    min_words разных таких слов и они не реже min_share его слов, или в одной реплике их не меньше min_words.
    В обычной прозе редкие термины и имена совпадают с настоящими словами случайно («атама» как «атома»,
    украинское «дурних» как «дурнях»), поэтому одиночные совпадения не трогаем.
    Возвращает (сценарий с «+» в таких словах, {слово с ударением: сколько раз}).
    """
    found, words, hits, distinct = [], Counter(), Counter(), defaultdict(set)
    names = _dialect_names(script)
    for e in script:
        spk = e.get("speaker") or ""
        n, marks = _dialect_marks(e.get("text") or "", accentor, names)
        found.append(marks)
        words[spk] += n
        hits[spk] += len(marks)
        distinct[spk].update(s.lower() for _, _, s in marks)
    talkers = {s for s in words if len(distinct[s]) >= min_words and hits[s] >= min_share * words[s]}
    out, used = [], Counter()
    for e, marks in zip(script, found):
        if marks and ((e.get("speaker") or "") in talkers or len(marks) >= min_words):
            text, parts, last = e["text"], [], 0
            for a, b, s in marks:
                parts += [text[last:a], s]
                last = b
                used[s.lower()] += 1
            e = dict(e, text="".join(parts) + text[last:])
        out.append(e)
    return out, dict(used)


# ─── Подсказки по именам персонажей ─────────────────────────────────────

def review_names(input_file: str, names: List[str], title: str, llm_suggestions: Optional[Dict[str, str]] = None) -> int:
    """
    Дописывает в файл ударений имена персонажей так, как их прочитает Silero (закомментированными строками).
    Возвращает число спорных имён (где LLM считает иначе).
    """
    text = read_text(input_file)
    known = mentioned_words(text) | mentioned_words(read_series(book_series_name(input_file)))  # из словаря серии не повторяем
    todo = [n for n in dict.fromkeys(names) if n and n.lower() not in known and re.search(_WORD, n) and len(n) < 40]
    if not todo:
        return 0
    import torch
    threads = torch.get_num_threads()
    from silero_stress import load_accentor
    accentor = load_accentor()
    torch.set_num_threads(threads)  # silero_stress сбрасывает число потоков в 1

    disputed, ok = [], []
    for n in todo:
        silero = accentor(n)
        if not valid(n, silero):
            continue
        llm = (llm_suggestions or {}).get(n)
        if llm and valid(n, llm) and llm.lower() != silero.lower():
            disputed.append(f"# {n} = {silero}    <- проверьте: ИИ считает «{llm}»")
        else:
            ok.append(f"# {n} = {silero}")
    if not disputed and not ok:
        return 0
    block = []
    if not text:
        block.append(HEADER.format(title=title))
    block.append(f"\n# Имена персонажей ({datetime.now():%d.%m.%Y}): так их прочитает Silero.")
    if disputed:
        block.append("# Спорные (Silero и ИИ расходятся), стоит проверить:")
        block += disputed
    if ok:
        block.append("# Остальные:")
        block += ok
    write_text(input_file, (text.rstrip("\n") + "\n" if text else "") + "\n".join(block) + "\n")
    return len(disputed)


# ─── 0.9: единое ударение для имён и терминов книги ─────────────────────

SERIES_HEADER = (
    "# Ударения серии «{name}»: действуют на все книги серии.\n"
    "# Формат: слово = сл+ово (знак + перед ударной гласной). Ударение закрепляется во всех падежах.\n"
    "# Строки с # не применяются. Словарь книги важнее этого, этот важнее общего stress_common.txt.\n"
)


def _load_accentor():
    import torch
    threads = torch.get_num_threads()
    from silero_stress import load_accentor
    accentor = load_accentor()
    torch.set_num_threads(threads)  # silero_stress сбрасывает число потоков в 1
    return accentor


_NAME_TAGS = {"Name", "Surn", "Patr", "Geox", "Orgn"}


def ordinary_word(word: str, morph=None) -> bool:
    """Обычное слово русского языка, а не имя: словарь его знает и ни один разбор не имя («голос», «старик»)."""
    if morph is None:
        import pymorphy3
        morph = pymorphy3.MorphAnalyzer()
    ps = morph.parse(word.lower())
    return (any(p.is_known for p in ps)
            and not any(_NAME_TAGS & set(str(p.tag).replace(" ", ",").split(",")) for p in ps))


def _auto_ordinary(text: str) -> set:
    """Слова из строк «# авто», которые на деле обычные слова: им ударение только в записанной форме."""
    words = {m.group(1).strip() for m in (_LINE.match(r) for r in text.splitlines()
                                           if not r.lstrip().startswith("#") and re.search(r"#\s*авто", r)) if m}
    words = {w for w in words if " " not in w}
    if not words:
        return set()
    try:
        import pymorphy3
        morph = pymorphy3.MorphAnalyzer()
    except Exception:
        return set()
    return {w for w in words if ordinary_word(w, morph)}


def unknown_words(texts: List[str], min_count: int = 2) -> Dict[str, int]:
    """Слова, которых нет в словаре русского языка (имена, термины мира), с частотой: {слово: раз}."""
    import collections
    import pymorphy3
    morph = pymorphy3.MorphAnalyzer()
    # Части слов через дефис («давным-давно», «чёрно-белый») не берём
    cnt = collections.Counter(re.findall(r"(?<![А-Яа-яЁё+\-])[А-Яа-яЁё][а-яё’']+(?![А-Яа-яЁё+\-])", "\n".join(texts)))
    out: Dict[str, int] = {}
    for w, n in cnt.items():
        if n < min_count or len(w) < 4 or not re.search(rf"[{VOWELS}].*[{VOWELS}]", w):
            continue  # односложное слово ударение не путает
        # Обычное слово, даже если оно ещё и имя («броне» от «броня» и «Броня», «рогов»): не трогаем
        if any(p.is_known and not ({"Name", "Surn", "Patr", "Geox", "Orgn"} & set(str(p.tag).replace(" ", ",").split(",")))
               for p in morph.parse(w.lower())):
            continue
        out[w] = out.get(w, 0) + n
    return out


_SURNAME_ENDINGS = (
    "ова", "ева", "ёва", "ина", "ына", "ская", "цкая",
    "ов", "ев", "ёв", "ин", "ын", "ский", "цкий",
)


def _is_russian_surname(word: str) -> bool:
    """Похоже ли слово на русскую фамилию (Silero без контекста часто ошибается в Елдырин/Жигалова)."""
    return len(word) >= 5 and word[0].isupper() and word.lower().endswith(_SURNAME_ENDINGS)


def auto_terms(input_file: str, texts: List[str], names: List[str], title: str = "", series_name: str = "",
               universe: Optional[str] = None) -> Tuple[str, int]:
    """
    Имена персонажей и незнакомые словарю слова книги (варп, Астреос, Тизка) получают одно ударение
    во всех формах: как Silero читает начальную форму. Без этого Silero ставит ударение в каждой форме
    отдельно, и одно имя звучит по-разному («Астр+еос», но «+Астреоса»).
    Строки дописываются действующими в словарь серии (если книга из серии) или книги, с пометкой «авто»:
    их можно исправить, и исправление сохранится. Уже известные словам строки не трогаются.
    Возвращает (путь к словарю, число новых слов).
    """
    target_series = bool(series_name)
    text = read_series(series_name) if target_series else read_text(input_file)
    # Известны: всё, что есть в общем словаре и словаре серии (и закомментированное: это решение человека),
    # и действующие строки книги (закомментированные строки книги это старые подсказки, их заменяем)
    known = mentioned_words(read_common()) | {w.lower() for w in parse(read_text(input_file))}
    if target_series:
        known |= mentioned_words(text)
    known_forms = {k.lower() for k in load_forms(input_file, series_name or None, universe=universe)}

    words = unknown_words(texts)
    import pymorphy3
    morph = pymorphy3.MorphAnalyzer()
    for n in names:  # имена персонажей из одного слова, даже если редкие
        # Персонаж «Голос», «Старик», «Колдун»: обычное слово, Silero знает его ударения во всех формах
        if " " not in n.strip() and len(n) >= 4 and not ordinary_word(n.strip(), morph):
            words.setdefault(n.strip(), 1)
    # Группы форм одного слова: от самой короткой формы (обычно начальная), её формы забирают остальные
    taken, groups = set(), []
    for w in sorted(words, key=lambda x: (len(x), -words[x])):
        lw = w.lower()
        if lw in taken or lw in known or lw in known_forms:
            continue
        forms = {f.lower() for f in expand_forms({w: "+" + w})}
        members = [x for x in words if x.lower() in forms and x.lower() not in taken]
        for x in members:
            taken.add(x.lower())
        taken.add(lw)
        groups.append((w, sum(words[x] for x in members) or words[w]))
    if not groups:
        return "", 0
    accentor = _load_accentor()
    lines = []
    for w, n in sorted(groups, key=lambda g: -g[1]):
        stressed = accentor(w)
        if valid(w, stressed):
            if _is_russian_surname(w):
                lines.append(f"# {w} = {stressed}    # авто-фамилия, проверьте, {n} раз")
            else:
                lines.append(f"{w} = {stressed}    # авто, {n} раз")
    if not lines:
        return "", 0
    block = [f"\n# Авто ({datetime.now():%d.%m.%Y}{', ' + title if title else ''}): имена и термины, которых нет в словаре."
             " Ударение как Silero читает начальную форму, во всех падежах одно. Неверное исправьте прямо здесь."]
    block += lines
    if target_series:
        head = text if text else SERIES_HEADER.format(name=series_name)
        p = series_path(series_name)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(head.rstrip("\n") + "\n" + "\n".join(block) + "\n")
        os.replace(tmp, p)
        return p, len(lines)
    write_text(input_file, (text.rstrip("\n") + "\n" if text else HEADER.format(title=title)) + "\n".join(block) + "\n")
    return stress_path(input_file), len(lines)
