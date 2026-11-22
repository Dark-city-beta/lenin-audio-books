"""
Lenin Books 0.5: словарь ударений книги.

Файл <книга>.stress.txt рядом с книгой (в input/):
    Павка = П+авка          <- применяется ко всем падежам: П+авки, П+авке, П+авкой...
    # Фросенька = Фр+осенька    <- строка с # не применяется (это подсказка)

После разметки персонажей в файл дописываются имена так, как их прочитает Silero
(модуль silero-stress), с пометкой, если LLM считает ударение другим.
"""
import os
import re
from datetime import datetime
from typing import Dict, List, Optional

VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
_WORD = r"[А-Яа-яЁё]"
_LINE = re.compile(r"^\s*([^=#]+?)\s*=\s*([^#]+?)\s*(?:#.*)?$")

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


def parse(text: str) -> Dict[str, str]:
    """Только применяемые строки (без #)."""
    result = {}
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        m = _LINE.match(raw)
        if m:
            word, stressed = m.group(1).strip(), m.group(2).strip()
            if "+" not in word and valid(word, stressed):
                result[word] = stressed
    return result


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
    if src.isupper():
        return stressed.upper()
    if src[:1].isupper():
        return stressed[:1].upper() + stressed[1:]
    return stressed[:1].lower() + stressed[1:]


def apply(text: str, forms: Dict[str, str]) -> str:
    if not forms or not text:
        return text
    letter_or_plus = "[А-Яа-яЁё+]"  # не трогаем части слов и слова, где ударение уже стоит
    for word in sorted(forms, key=len, reverse=True):
        stressed = forms[word]
        pattern = re.compile(rf"(?<!{letter_or_plus})({re.escape(word)})(?!{letter_or_plus})", re.IGNORECASE)
        text = pattern.sub(lambda m, s=stressed: _match_case(m.group(1), s), text)
    return text


def load_forms(input_file: str) -> Dict[str, str]:
    entries = parse(read_text(input_file))
    return expand_forms(entries) if entries else {}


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
