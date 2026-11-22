"""
Lenin Books 0.3 — Модуль текстовой нормализации и фонетики.
Подготовка текста к синтезу в Silero TTS v5:
1. Таргетированный перевод годов, веков и числительных в правильных падежах (num2words).
2. Раскрытие литературных сокращений.
3. Контекстное снятие омонимии и расстановка ударений (+) для частых омографов.
4. Трансляция Unicode-ударений (\u0301) в плюс перед гласной.
"""

import re
from typing import Optional

try:
    from num2words import num2words
except ImportError:
    num2words = None


# ═══════════════════════════════════════════════════════════════════════════
# 1. Литературные сокращения
# ═══════════════════════════════════════════════════════════════════════════

ABBREVIATIONS = [
    (r"\bт\.е\.", "то есть"),
    (r"\bи т\.д\.", "и так далее"),
    (r"\bи т\.п\.", "и тому подобное"),
    (r"\bи др\.", "и другие"),
    (r"\bг-н\b", "господин"),
    (r"\bг-жа\b", "госпожа"),
    (r"\bстр\.\s*(\d+)", r"страница \1"),
    (r"\bгл\.\s*(\d+)", r"глава \1"),
    (r"\bд\.\s*(\d+)", r"дом \1"),
    (r"\bкв\.\s*(\d+)", r"квартира \1"),
    (r"\bруб\.", "рублей"),
    (r"\bкоп\.", "копеек"),
    (r"\bтыс\.", "тысяч"),
    (r"\bмлн\b", "миллионов"),
    (r"\bмлрд\b", "миллиардов"),
]

# ═══════════════════════════════════════════════════════════════════════════
# 2. Римские цифры (главы, части, века)
# ═══════════════════════════════════════════════════════════════════════════

ROMAN_NUMERALS = {
    "I": ("первая", "первый", "первом"),
    "II": ("вторая", "второй", "втором"),
    "III": ("третья", "третий", "третьем"),
    "IV": ("четвёртая", "четвёртый", "четвёртом"),
    "V": ("пятая", "пятый", "пятом"),
    "VI": ("шестая", "шестой", "шестом"),
    "VII": ("седьмая", "седьмой", "седьмом"),
    "VIII": ("восьмая", "восьмой", "восьмом"),
    "IX": ("девятая", "девятый", "девятом"),
    "X": ("десятая", "десятый", "десятом"),
    "XI": ("одиннадцатая", "одиннадцатый", "одиннадцатом"),
    "XII": ("двенадцатая", "двенадцатый", "двенадцатом"),
    "XIII": ("тринадцатая", "тринадцатый", "тринадцатом"),
    "XIV": ("четырнадцатая", "четырнадцатый", "четырнадцатом"),
    "XV": ("пятнадцатая", "пятнадцатый", "пятнадцатом"),
    "XVI": ("шестнадцатая", "шестнадцатый", "шестнадцатом"),
    "XVII": ("семнадцатая", "семнадцатый", "семнадцатом"),
    "XVIII": ("восемнадцатая", "восемнадцатый", "восемнадцатом"),
    "XIX": ("девятнадцатая", "девятнадцатый", "девятнадцатом"),
    "XX": ("двадцатая", "двадцатый", "двадцатом"),
    "XXI": ("двадцать первая", "двадцать первый", "двадцать первом"),
}

# ═══════════════════════════════════════════════════════════════════════════
# 3. Контекстные ударения и снятие омонимии (биграммы / коллокации)
# Silero v5 ставит ударение на гласную, перед которой стоит '+'
# ═══════════════════════════════════════════════════════════════════════════

COLLOCATION_ACCENTS = [
    # Замок (крепость) vs Замок (дверной)
    (r"\b(старый|древний|рыцарский|мрачный|каменный|белый)\s+замок\b", r"\1 за+мок"),
    (r"\b(старого|древнего|рыцарского|мрачного|каменного)\s+замка\b", r"\1 за+мка"),
    (r"\bв\s+замке\b", "в за+мке"),
    (r"\bиз\s+замка\b", "из за+мка"),
    (r"\bк\s+замку\b", "к за+мку"),
    (r"\b(дверной|висячий|навесной|врезной|крепкий)\s+замок\b", r"\1 замо+к"),
    (r"\bна\s+замок\b", "на замо+к"),
    (r"\bпод\s+замком\b", "под замко+м"),
    (r"\bзапереть\s+на\s+замок\b", "запереть на замо+к"),
    (r"\bключ\s+от\s+замка\b", "ключ от замка+"),

    # Мука (страдание) vs Мука (порошок)
    (r"\b(душевные|адские|тяжкие|сердечные|вечные|нечеловеческие)\s+муки\b", r"\1 му+ки"),
    (r"\b(душевных|адских|тяжких|сердечных|вечных)\s+мук\b", r"\1 му+к"),
    (r"\b(мешок|килограмм|пуд|щепотка|пачка|сорт)\s+муки\b", r"\1 муки+"),
    (r"\b(пшеничной|ржаной|белой|кукурузной)\s+муки\b", r"\1 муки+"),
    (r"\bиз\s+муки\b", "из муки+"),

    # Уже (наречие) vs Уже (сравнительное к узкий)
    (r"\bуже\s+(не|был|была|было|были|все|всё|поздно|рано|пора|сейчас)\b", r"уже+ \1"),
    (r"\b(становился|становилась|стало|делался|делалась)\s+уже\b", r"\1 у+же"),
    (r"\b(куда|гораздо|намного|всё)\s+уже\b", r"\1 у+же"),

    # Большая (размер) vs Большая (превосходная)
    (r"\b(самая|очень|слишком|довольно)\s+большая\b", r"\1 больша+я"),
    (r"\b(большая|бо+льшая)\s+часть\b", "бо+льшая часть"),
    (r"\b(большей|бо+льшей)\s+частью\b", "бо+льшей частью"),

    # Пропасть (существительное - бездна) vs Пропасть (глагол)
    (r"\b(над|в|около|у)\s+пропасти\b", r"\1 про+пасти"),
    (r"\b(глубокая|бездонная|темная|страшная)\s+пропасть\b", r"\1 про+пасть"),
    (r"\b(может|должен|рискует|боится)\s+пропасть\b", r"\1 пропа+сть"),
    (r"\bне\s+даст\s+пропасть\b", "не даст пропа+сть"),

    # Дорогой (путь) vs Дорогой (цена / обращение)
    (r"\b(шел|пошел|ехал|поехал)\s+дорогой\b", r"\1 доро+гой"),
    (r"\b(лесной|прямой|пыльной|широкой|длинной)\s+дорогой\b", r"\1 доро+гой"),
    (r"\b(слишком|очень|непомерно)\s+дорогой\b", r"\1 дорого+й"),
    (r"\bмой\s+дорогой\b", "мой дорого+й"),
]

# Гласные буквы русского языка для ударений
RUSSIAN_VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")


# ═══════════════════════════════════════════════════════════════════════════
# 4. Функции нормализации
# ═══════════════════════════════════════════════════════════════════════════

def convert_year_match(match) -> str:
    """Конвертирует 'в 1945 году' -> 'в тысяча девятьсот сорок первом году'."""
    preposition = match.group(1)
    year_str = match.group(2)
    suffix = match.group(3)  # 'году', 'года', 'годом' и т.д.
    
    year_num = int(year_str)
    if num2words is None:
        return match.group(0)

    try:
        # В num2words русский ordinal выдает именительный мужской: 'тысяча девятьсот сорок первый'
        base_ordinal = num2words(year_num, lang="ru", to="ordinal")
        words = base_ordinal.split()
        last_word = words[-1]

        # Определяем падеж по суффиксу и предлогу
        if "году" in suffix:
            # Предложный падеж: 'первом'
            if last_word.endswith("ый"):
                last_word = last_word[:-2] + "ом"
            elif last_word.endswith("ой"):
                last_word = last_word[:-2] + "ом"
            elif last_word.endswith("ий"):
                last_word = last_word[:-2] + "ем"
            elif last_word.endswith("тий"):
                last_word = last_word[:-3] + "тьем"
        elif "года" in suffix:
            # Родительный падеж: 'первого'
            if last_word.endswith("ый") or last_word.endswith("ой"):
                last_word = last_word[:-2] + "ого"
            elif last_word.endswith("ий"):
                last_word = last_word[:-2] + "его"
            elif last_word.endswith("тий"):
                last_word = last_word[:-3] + "тьего"
        elif "годом" in suffix:
            # Творительный падеж: 'первым'
            if last_word.endswith("ый") or last_word.endswith("ой"):
                last_word = last_word[:-2] + "ым"
            elif last_word.endswith("ий") or last_word.endswith("тий"):
                last_word = last_word[:-2] + "им"

        words[-1] = last_word
        return f"{preposition} {' '.join(words)} {suffix}"
    except Exception:
        return match.group(0)


def convert_century_match(match) -> str:
    """Конвертирует 'в XIX веке' -> 'в девятнадцатом веке'."""
    preposition = match.group(1)
    roman = match.group(2).upper()
    suffix = match.group(3)
    
    if roman in ROMAN_NUMERALS:
        forms = ROMAN_NUMERALS[roman]
        # forms: (женский 'первая', мужской им. 'первый', мужской предл. 'первом')
        if "веке" in suffix:
            ordinal_word = forms[2]
        elif "века" in suffix:
            # Родительный: девятнадцатого
            base = forms[1]
            ordinal_word = base[:-2] + "ого" if base.endswith(("ый", "ой")) else base[:-2] + "его"
        else:
            ordinal_word = forms[1]
        return f"{preposition} {ordinal_word} {suffix}"
    return match.group(0)


def convert_chapter_match(match) -> str:
    """Конвертирует 'Глава IV' -> 'Глава четвёртая'."""
    prefix = match.group(1)  # 'Глава', 'Часть', 'Книга'
    roman = match.group(2).upper()
    
    if roman in ROMAN_NUMERALS:
        # Для женского рода (глава, часть, книга)
        feminine_word = ROMAN_NUMERALS[roman][0]
        return f"{prefix} {feminine_word}"
    return match.group(0)


def normalize_numbers_and_dates(text: str) -> str:
    """Таргетированная замена дат, веков, глав и базовых чисел."""
    # 1. Года: "в 1812 году", "с 1941 года", "до 2024 года"
    text = re.sub(
        r"\b(в|во|с|со|до|около|после|к|ко)\s+(\d{4})\s+(году|года|годом|годе)\b",
        convert_year_match,
        text,
        flags=re.IGNORECASE,
    )

    # 2. Века римскими цифрами: "в XIX веке", "до XX века"
    text = re.sub(
        r"\b(в|во|с|со|до|около|после|к|ко)\s+([IVXLCDM]+)\s+(веке|века|веком)\b",
        convert_century_match,
        text,
        flags=re.IGNORECASE,
    )

    # 3. Главы, части и книги римскими: "Глава III", "Часть I"
    text = re.sub(
        r"\b(Глава|Часть|Книга|Том)\s+([IVXLCDM]+)\b",
        convert_chapter_match,
        text,
    )

    # 4. Порядковые числительные с дефисом: "2-я рота" -> "вторая рота", "1-й этаж" -> "первый этаж"
    if num2words:
        def convert_hyphenated_ordinal(m):
            num = int(m.group(1))
            ending = m.group(2).lower()
            try:
                base = num2words(num, lang="ru", to="ordinal")
                if ending in ("я", "ая"):
                    # женский: первый -> первая
                    if base.endswith("ый") or base.endswith("ой"):
                        return base[:-2] + "ая"
                    elif base.endswith("ий") or base.endswith("тий"):
                        return base[:-2] + "яя"
                elif ending in ("е", "ое"):
                    # средний: первое
                    if base.endswith("ый") or base.endswith("ой"):
                        return base[:-2] + "ое"
                    elif base.endswith("ий") or base.endswith("тий"):
                        return base[:-2] + "ее"
                elif ending in ("м", "ом", "ем"):
                    # предложный/творительный: первом
                    if base.endswith("ый") or base.endswith("ой"):
                        return base[:-2] + "ом"
                    elif base.endswith("ий"):
                        return base[:-2] + "ем"
                return base
            except Exception:
                return m.group(0)

        text = re.sub(r"\b(\d+)-(й|я|е|го|му|м|ом|ем|ая|ое|ье)\b", convert_hyphenated_ordinal, text)

        # 5. Одиночные цифры 0-9 в прямой речи и повествовании: 1 -> один, 2 -> два, 3 -> три
        # Только если они изолированы и явно не часть формулы или артикула
        digits_ru = {
            "0": "ноль", "1": "один", "2": "два", "3": "три", "4": "четыре",
            "5": "пять", "6": "шесть", "7": "семь", "8": "восемь", "9": "девять", "10": "десять"
        }
        text = re.sub(r"\b([0-9]|10)\b", lambda m: digits_ru.get(m.group(1), m.group(1)), text)

    return text


def expand_abbreviations(text: str) -> str:
    """Раскрывает безопасные литературные сокращения."""
    for pattern, replacement in ABBREVIATIONS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


def apply_collocation_accents(text: str) -> str:
    """Расставляет знак '+' в частых омографах на основе контекста."""
    for pattern, replacement in COLLOCATION_ACCENTS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


def convert_combining_accents(text: str) -> str:
    """Транслирует Unicode combining acute accent (\u0301) в '+' перед ударной гласной."""
    if "\u0301" not in text:
        return text

    chars = list(text)
    result = []
    i = 0
    while i < len(chars):
        if i + 1 < len(chars) and chars[i + 1] == "\u0301":
            # Гласная с ударением: ставим '+' перед ней
            result.append("+")
            result.append(chars[i])
            i += 2
        else:
            result.append(chars[i])
            i += 1
    return "".join(result)


def normalize_text_for_speech(text: str) -> str:
    """
    Полный цикл нормализации текста для синтезатора Silero v5.
    Безопасен для литературного текста и падежей.
    """
    if not text or not text.strip():
        return ""

    # 1. Сохраняем авторские ударения (U+0301 -> '+')
    text = convert_combining_accents(text)

    # 2. Раскрываем литературные сокращения
    text = expand_abbreviations(text)

    # 3. Таргетированно нормализуем даты, века, главы и цифры
    text = normalize_numbers_and_dates(text)

    # 4. Применяем коллокационные ударения для омографов
    text = apply_collocation_accents(text)

    return text
