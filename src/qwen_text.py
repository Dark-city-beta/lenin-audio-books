"""Правила текста только для голосов Qwen с ударениями (siriusfreak/qwen3-tts-12hz-1.7b-ru-stress-cf).

Ответы владельца проекта 14.12.2026 на странице «qwen правила языка». Общие правила русского языка (словари ударений,
«Как читать», все/всё, омографы, просторечие, числа, сокращения, латиница) применяются раньше, в main.py и
clean_for_tts, одинаково для всех движков. Здесь только то, что Qwen читает иначе, чем ESpeech; голосам ESpeech
эти правила не достаются.

  prepare(text)               до расстановки ударений Silero: междометия и аббревиатуры
  fix_stressed(text, marked)  после Silero: растянутые слова без вставленной «ё» («Не-е-ёт» -> «Не-е-ет»)
"""
import re

try:
    from src.text_normalizer import _morph
except ImportError:  # запуск из src/
    from text_normalizer import _morph

RULES_TAG = "qr7-20261231"  # в ключе кэша голосов Qwen: сменить при любой правке правил ниже

_VOW = set("аеёиоуыэюя")
_B = r"(?<![А-Яа-яЁё+\-])"
_E = r"(?![А-Яа-яЁё+\-])"


def _cap(src: str, say: str) -> str:
    return say[:1].upper() + say[1:] if src[:1].isupper() else say


# ─── Междометия: написание, которое Qwen произносит лучше (выбор на слух) ───────────────────────────
_INTERJ = [(re.compile(_B + "(?:" + p + ")" + _E), say) for p, say in (
    (r"[ХхГг]мм?", "хмм"),                  # «Хм», «Гм»: Qwen глотал, «Хмм» звучит
    (r"[Кк]х[еэ](?:-[Кк]х[еэ])*", "кхм"),   # «Кхе-кхе» -> «Кхм»
    (r"[Мм]м{2,}", "м-м-м"),                # «Ммм» -> «М-м-м»
    (r"[Тт]с+(?:-с+)*", "тс-с"),            # «Тсс», «Тссс», «Тс-с-с» -> «Тс-с»
    (r"[Ээ](?:-э)+", "эээ"),                # «Э-э-э» -> «Эээ»
    (r"[Аа](?:гр|рг)х+", "гр-р-р"),         # «Агрх», «Аргх» -> «Гр-р-р»
    (r"[Гг]р{2,}|[Гг]р(?:-р+)+", "гр-р-р"),  # «Гррр», «Гр-р» -> «Гр-р-р»
    # второй круг
    (r"[Бб]р+(?:-р+)*|[Бб](?:-р)+", "бррр"),  # «Брр», «Бр-р-р», «Б-р-р» -> «Бррр»
    (r"[Аа](?:-а){2,}|[Аа]а{2,}", "аааа"),     # «А-а-а», «Ааа» -> «Аааа»; короткое «А-а» (понял) как в книге
    (r"[Хх]а(?:-ха){2,}|[Хх]а(?:ха){2,}", "ха-ха"),  # «Ха-ха-ха», «Хахаха» -> «Ха-ха»; «Хе-хе», «Хи-хи» как в книге
    # третий круг
    (r"[Нн]е(?:-?е)+-?т+(?:-т+)*|[Нн]ет(?:-?т)+", "нет"),  # «Не-е-ет», «Нееет», «Не-ет», «Нет-т-т»: Qwen рвал слово
                                                           # («Не это!», «Не едь»), владелец выбрал простое «Нет!»
    (r"[Яя](?:-я)+", "я… я"),               # заикание «Я-я» -> «Я… я» («Да-да», «Ну-ну» не заикание, не трогаются)
)]
# Заикание на согласной: «П-п-помогите» -> «П-помогите» (один повтор).
_STUTTER = re.compile(r"(?<![А-Яа-яЁё+\-])([БВГДЖЗКЛМНПРСТФХЦЧШЩ])((?:-[БВГДЖЗКЛМНПРСТФХЦЧШЩ])+)-"
                      r"([БВГДЖЗКЛМНПРСТФХЦЧШЩ][А-Яа-яЁё+]+)", re.I)


def _stutter(m) -> str:
    c = m.group(1).lower()
    if all(x.lower() == c for x in m.group(2).split("-")[1:]) and m.group(3)[0].lower() == c:
        return m.group(1) + "-" + m.group(3)
    return m.group(0)


def interjections(text: str) -> str:
    for rx, say in _INTERJ:
        text = rx.sub(lambda m, s=say: _cap(m.group(0), s), text)
    return _STUTTER.sub(_stutter, text)


# ─── Аббревиатуры ──────────────────────────────────────────────────────────────────────────────────
# Второй и третий круг (14.12.2026): «как есть» лучше в «СССР, США, ФСБ и МГУ» и «НАТО и ООН… ПВО и БТР», одинаково
# в «КГБ, МВД». В «Член ЦК ВКП(б) приехал из НКВД» Qwen глотал слоги; лучше всего звучало, когда по буквам все три
# («цэк+а вэкапэб+э … энкавэд+э»), а «по буквам только ЦК ВКП(б), НКВД как есть» владелец забраковал. Поэтому решение
# на всю реплику: есть трудное место (партийное «ВКП(б)» или аббревиатуры вплотную подряд), и тогда все аббревиатуры
# реплики пишутся русскими названиями букв, слитно, с ударением на последней; нет его, и все остаются заглавными.
# Аббревиатура = метка Abbr в pymorphy3 или неизвестное слово заглавными без гласных (ЧК); обычные слова заглавными
# («СТОЙ!», ТАСС, СМЕРШ), слова-аббревиатуры (НАТО, ВУЗ) и крики не считаются.
_LETTER_NAMES = {"а": "а", "б": "бэ", "в": "вэ", "г": "гэ", "д": "дэ", "е": "е", "ё": "ё", "ж": "жэ", "з": "зэ",
                 "и": "и", "й": "й", "к": "ка", "л": "эл", "м": "эм", "н": "эн", "о": "о", "п": "пэ", "р": "эр",
                 "с": "эс", "т": "тэ", "у": "у", "ф": "эф", "х": "ха", "ц": "цэ", "ч": "чэ", "ш": "ша", "щ": "ща",
                 "ы": "ы", "э": "э", "ю": "ю", "я": "я"}
_INITIALISM_SAY = {"сша": ["сэ", "шэ", "а"]}  # как принято говорить, не по названиям букв
_INITIALISM_WORD = {"мхат"}                   # говорят словом, хотя в начале две согласные
_INITIALISM_KEEP = {"ок"}                     # «ОК»: в словаре это «около», в книгах обычно «окей»
_INITIALISM_RE = re.compile(r"(?<![А-Яа-яЁёA-Za-z+\-])([А-ЯЁ]{2,6})(?![А-Яа-яЁёA-Za-z+])")
_PARTY_B = re.compile(r"(?<![А-Яа-яЁё])([А-ЯЁ]{2,5})(?:\(б\)| б(?![А-Яа-яЁё+]))")  # ВКП(б), после чистки «ВКП б»
_INTERJ_CAPS = re.compile(r"^(?:[аоуыэи]+|м+|х+м+|г+м+|к+х+м+|г+р+|б+р+|т+с+|ш+|ф+у*|а+р+г+х*|а+г+р+х*|у+х+|э+х+)$")


def _spell(names) -> str:
    names = list(names)
    last = names[-1]
    i = next((k for k, ch in enumerate(last) if ch in _VOW), None)
    if i is not None and last[i] != "ё":
        names[-1] = last[:i] + "+" + last[i:]
    return "".join(names)


def _says_as_word(w: str) -> bool:
    if w in _INITIALISM_WORD:
        return True
    if len(w) < 3 or not any(ch in _VOW for ch in w):
        return False
    if any(a in _VOW and b in _VOW for a, b in zip(w, w[1:])):
        return False
    return not (w[0] not in _VOW and w[1] not in _VOW)


def _initialism(m) -> str:
    tok = m.group(1)
    w = tok.lower()
    if w in _INITIALISM_SAY:
        return _spell(_INITIALISM_SAY[w])
    if w in _INITIALISM_KEEP or _INTERJ_CAPS.match(w) or set(w) <= {"х"}:
        return tok
    morph = _morph()
    if morph is None:
        return tok
    if morph.word_is_known(w):
        if not any("Abbr" in p.tag for p in morph.parse(w)):
            return tok  # обычное слово заглавными: крик, заголовок
    elif any(ch in _VOW for ch in w):
        return tok      # неизвестное, но с гласными (ПСИ): как написано
    return w if _says_as_word(w) else _spell(_LETTER_NAMES.get(ch, ch) for ch in w)


def spell_initialisms(text: str) -> str:
    """«Член ЦК ВКП(б) из НКВД» -> «Член цэк+а вэкапэб+э из энкавэд+э»; без трудного места всё как написано."""
    if not _UPPER2_RE.search(text):
        return text
    party = set()

    def join(m):
        party.add(m.group(1) + "Б")
        return m.group(1) + "Б"

    text = _PARTY_B.sub(join, text)
    ms = [(m, _initialism(m)) for m in _INITIALISM_RE.finditer(text)]
    ms = [(m, say) for m, say in ms if "+" in say]  # то, что читается по буквам
    hard = any(m.group(1) in party for m, _ in ms) or any(
        not text[a.end():b.start()].strip() for (a, _), (b, _) in zip(ms, ms[1:]))
    if not hard:
        return text
    out, last = [], 0
    for m, say in ms:
        out += [text[last:m.start()], say]
        last = m.end()
    return "".join(out) + text[last:]


# Слоговые раскрытия аббревиатур через дефис (из warhammer40k.stress.txt: «бэ-тэ-+эр», «э-эм-+и»)
# Qwen рвёт паузой на каждом дефисе - для Qwen склеиваем их в слитное слово («бэтэ+эр», «эм+и»).
_SYL_INIT_RE = re.compile(
    r"(?<![А-Яа-яЁё+\-])"
    r"(?:(?:бэ|вэ|гэ|дэ|жэ|зэ|ка|пэ|тэ|цэ|чэ|ша|ща|эл|эм|эн|эр|эс|эф|ха|и|о|у|а|э)-){1,4}"
    r"\+?(?:бэ|вэ|гэ|дэ|жэ|зэ|ка|пэ|тэ|цэ|чэ|ша|ща|эл|эм|эн|эр|эс|эф|ха|и|о|у|а|э)"
    r"(?:[а-яё]{0,3})(?![А-Яа-яЁё+\-])",
    re.IGNORECASE,
)
_TERRA_HARD_RE = re.compile(r"(?<![А-Яа-яЁё+])([Тт])\+?е(рр(?:а|ы|е|у|ой|ою|\+?ан[\w+]*))(?![А-Яа-яЁё+])")


def _glue_phonetic_initialisms(text: str) -> str:
    def _join(m):
        w = m.group(0)
        if "+" not in w:
            return w
        glued = w.replace("-", "")
        if glued.lower() == "ээм+и":
            return "эм+и"
        return glued
    return _SYL_INIT_RE.sub(_join, text)


def _terra_hard_e(text: str) -> str:
    def _repl(m):
        t_ch, tail = m.group(1), m.group(2)
        if tail.replace("+", "").lower().startswith("рран"):
            return t_ch + "э" + tail
        return t_ch + "+э" + tail
    return _TERRA_HARD_RE.sub(_repl, text)


def prepare(text: str) -> str:
    """Текст реплики (после clean_for_tts) перед расстановкой ударений, только для голосов Qwen."""
    text = _glue_phonetic_initialisms(text)
    text = _terra_hard_e(text)
    return spell_initialisms(interjections(text))


# ─── Растянутые слова после Silero ─────────────────────────────────────────────────────────────────
# Silero восстанавливает «ё» и в обрывках растянутого слова: «Не-е-ет» -> «Не-е-ёт», Qwen читал «Не, йот!».
_HYPHENED = re.compile(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)+")


def _stretched(word: str) -> bool:
    """Часть из одной повторённой буквы («Не-е-ет», «Ну-у») или та же буква на стыке частей («Не-ет»)."""
    parts = word.lower().split("-")
    return any(len(set(p)) == 1 for p in parts) or any(a[-1] == b[0] for a, b in zip(parts, parts[1:]))


def _pattern(word: str) -> str:
    out = []
    for ch in word:
        if ch in "еЕ":
            out.append(r"\+?[" + ch + ("ё" if ch == "е" else "Ё") + "]")
        elif ch.lower() in _VOW:
            out.append(r"\+?" + re.escape(ch))
        else:
            out.append(re.escape(ch))
    return "".join(out)


_BPE_BEZOP_RE = re.compile(r"(?i)([Бб])\+?езоп\+([Аа]сн)")
_BPE_KATEG_RE = re.compile(r"(?i)([Кк])атег\+([Оо]ри)")
_BPE_OMEGON_RE = re.compile(r"(?i)([Оо])мег\+([Оо]н)")
_BPE_SLAAN_RE = re.compile(r"(?i)([Сс]лаан)\+([Ее]шь)")
_PO_SVOEMU_RE = re.compile(r"(?i)(?<![А-Яа-яЁё+])([Пп])\+?о-(св|м|тв)\+?оем\+?у(?![А-Яа-яЁё+])")
_UPPER2_RE = re.compile(r"[А-ЯЁ]{2}")


def fix_stressed(text: str, marked: str) -> str:
    """В растянутых словах («Не-е-ет», «Не-ет», «Ну-у», «П-п-помогите») «ё» остаётся
    только там, где она есть в тексте. Знаки ударения Silero не трогаются."""
    pos = 0
    for m in _HYPHENED.finditer(text):
        word = m.group(0)
        if not _stretched(word):
            continue
        found = re.compile(_pattern(word)).search(marked, pos)
        if not found:
            continue
        fixed, k = [], 0
        for ch in found.group(0):
            if ch == "+":
                fixed.append(ch)
                continue
            fixed.append(word[k] if ch in "ёЁ" and word[k] in "еЕ" else ch)
            k += 1
        new = "".join(fixed)
        marked = marked[:found.start()] + new + marked[found.end():]
        pos = found.start() + len(new)
    # BPE-защита Qwen3-TTS: combining acute рвёт «Катего́рия» на «К+ат+его+ри+я» (звучит «Кативория»)
    # и «безопа́сн*» (звучит «заопасн*»). Без «+» Qwen держит целый корень и произносит чисто.
    marked = _BPE_BEZOP_RE.sub(r"\1езоп\2", marked)
    marked = _BPE_KATEG_RE.sub(r"\1атег\2", marked)
    marked = _BPE_OMEGON_RE.sub(r"\1мег\2", marked)
    marked = _BPE_SLAAN_RE.sub(r"\1\2", marked)
    marked = _PO_SVOEMU_RE.sub(r"\1о-\2+оему", marked)
    return marked
