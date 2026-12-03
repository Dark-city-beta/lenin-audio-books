"""
Lenin Audio Books 0.5: словари ударений.

Файл <книга>.stress.txt рядом с книгой (в input/):
    Павка = П+авка          <- применяется ко всем падежам: П+авки, П+авке, П+авкой...
    # Фросенька = Фр+осенька    <- строка с # не применяется (это подсказка)

Общий словарь stress_common.txt в корне проекта действует на все книги:
    сверлит = сверл+ит      <- только эта форма
    щавель = щав+ель *      <- со звёздочкой: все падежи
Словарь книги важнее общего.

После разметки персонажей в файл книги дописываются имена так, как их прочитает Silero
(модуль silero-stress), с пометкой, если LLM считает ударение другим.
"""
import os
import re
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

def expand_forms(entries: Dict[str, str]) -> Dict[str, str]:
    """Слово -> все его формы с тем же местом ударения (pymorphy3), если ударение в основе."""
    forms = dict(entries)
    try:
        import pymorphy3
        morph = pymorphy3.MorphAnalyzer()
    except Exception:
        return forms
    for word, stressed in entries.items():
        if " " in word:
            continue
        idx = stressed.index("+")  # позиция ударной гласной в исходном слове
        p = morph.parse(word)[0]
        for f in p.lexeme:
            form = f.word
            if len(form) > idx and form[: idx + 1].lower() == word[: idx + 1].lower() and form.lower() not in (k.lower() for k in forms):
                forms[form] = form[:idx] + "+" + form[idx:]
    return forms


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


def load_forms(input_file: Optional[str] = None) -> Dict[str, str]:
    """Общий словарь + словарь книги (книга важнее)."""
    forms = common_forms()
    book = parse(read_text(input_file)) if input_file else {}
    if book:
        book_forms = expand_forms(book)
        taken = {k.lower() for k in book_forms}
        forms = {k: v for k, v in forms.items() if k.lower() not in taken}
        forms.update(book_forms)
    return _with_yo_variants(forms) if forms else {}


# ─── Подсказки по именам персонажей ─────────────────────────────────────

def review_names(input_file: str, names: List[str], title: str, llm_suggestions: Optional[Dict[str, str]] = None) -> int:
    """
    Дописывает в файл ударений имена персонажей так, как их прочитает Silero (закомментированными строками).
    Возвращает число спорных имён (где LLM считает иначе).
    """
    text = read_text(input_file)
    known = mentioned_words(text)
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
