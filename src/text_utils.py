"""
Lenin Audio Books 0.3 — Text utilities with normalizer integration.
Cleans and formats text before Silero TTS v5, preserving stress marks (+).
"""
import re
from typing import List

try:
    from src.text_normalizer import normalize_text_for_speech, _LAT_LETTERS
except ImportError:
    try:
        from text_normalizer import normalize_text_for_speech, _LAT_LETTERS
    except ImportError:
        normalize_text_for_speech = lambda t: t
        _LAT_LETTERS = {}


_LATIN_SPECIAL_WORDS = {
    "aidar": "айдар",
    "baya": "бая",
    "eugene": "евгений",
    "kseniya": "ксения",
    "xenia": "ксения",
}
_LATIN_MULTI = (
    ("shch", "щ"),
    ("sch", "щ"),
    ("yo", "ё"),
    ("jo", "ё"),
    ("zh", "ж"),
    ("kh", "х"),
    ("ts", "ц"),
    ("ch", "ч"),
    ("sh", "ш"),
    ("yu", "ю"),
    ("ju", "ю"),
    ("ya", "я"),
    ("ja", "я"),
    ("ye", "е"),
    ("ph", "ф"),
    ("qu", "кв"),
    ("ck", "к"),
)
_LATIN_SINGLE = {
    "a": "а",
    "b": "б",
    "c": "к",
    "d": "д",
    "e": "е",
    "f": "ф",
    "g": "г",
    "h": "х",
    "i": "и",
    "j": "й",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "q": "к",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "v": "в",
    "w": "в",
    "x": "кс",
    "y": "й",
    "z": "з",
}


_LATIN_PHRASES = [
    (re.compile(r"\bBlack\s+Library\b", re.IGNORECASE), "Чёрная библиотека"),
]
_URL_RE = re.compile(r"(?:https?://|www\.|(?<![\w.])t\.me/)(?:[^\s)\]»]*[^\s)\]».,;:!?])?", re.IGNORECASE)


def clean_for_tts(text: str, apply_normalizer: bool = True, keep_ellipsis: bool = False) -> str:
    """Очистка и подготовка текста для Silero TTS v5.
    keep_ellipsis (ESpeech): многоточие остаётся, сервер ноутбука ставит после него паузу длиннее точки."""
    if not text:
        return ""

    # Ссылки не читаем: «Перевод: Йорик (https://…)», «t.me/…» (раньше нормализатора: там цифры и точки)
    text = _URL_RE.sub("", text)

    if apply_normalizer:
        text = normalize_text_for_speech(text)

    # Убираем кавычки
    text = text.replace("\u00ab", "").replace("\u00bb", "")
    text = text.replace("\u201c", "").replace("\u201d", "")
    text = text.replace("\u201e", "").replace("\u201f", "")
    text = text.replace('"', "").replace("'", "")

    # Маркеры диалогов (тире) в начале/конце и между частями
    text = re.sub(r"^[\u2014\u2013\-]+\s*", "", text)
    text = re.sub(r"\s+[\u2014\u2013\-]+\s+", ", ", text)
    text = re.sub(r"\s*[\u2014\u2013\-]+\s*$", "", text)

    # Английские названия, которые по буквам звучат плохо: «Black Library» -> «Чёрная библиотека» (владелец проекта)
    for rx, say in _LATIN_PHRASES:
        text = rx.sub(say, text)

    # Транслитерация оставшихся латинских слов
    text = _transliterate_latin_words(text)

    # Удаляем спецсимволы (НО НЕ '+', если он стоит перед гласной)
    text = re.sub(r"[(){}\[\]<>*#@&^~`|\\/_]+", " ", text)

    # Очищаем одинокие плюсы, которые НЕ стоят перед русскими гласными
    text = re.sub(r"\+(?![аеёиоуыэюяАЕЁИОУЫЭЮЯ])", "", text)

    # Пунктуация
    text = re.sub(r"([.!?])\s*[,;]", r"\1", text)
    text = re.sub(r",\s*[,;]", ",", text)
    text = text.replace(";", ",")
    if keep_ellipsis:
        text = re.sub(r"(?:\.{2,}|\u2026)+", "\u2026", text)
        text = re.sub(r"\u2026\s*([?!])", r"\1", text)  # «мы…?» -> «мы?»
        text = re.sub(r"([?!])\u2026", r"\1", text)      # «Что?..» -> «Что?»
        text = re.sub(r"^[\u2026\s]+", "", text)
    else:
        text = re.sub(r"\.{2,}", ".", text)
        text = text.replace("\u2026", ".")

    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^[,;.\-\s]+", "", text)

    if text.endswith(","):
        text = text[:-1] + "."

    if not re.search(r"[а-яёА-ЯЁa-zA-Z0-9]", text):
        return ""

    return text.strip()


def split_into_chunks(text: str, max_length: int = 900, precleaned: bool = False, apply_normalizer: bool = True) -> List[str]:
    text = text.strip() if precleaned else clean_for_tts(text, apply_normalizer=apply_normalizer)
    text = text.strip()
    if not text:
        return []

    if len(text) <= max_length:
        return [text]

    sentences = _split_sentences(text)
    chunks = []
    current_chunk = ""

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue

        if len(sentence) > max_length:
            if current_chunk:
                chunks.append(current_chunk.strip())
                current_chunk = ""
            chunks.extend(_split_long_sentence(sentence, max_length))
            continue

        candidate = (current_chunk + " " + sentence).strip() if current_chunk else sentence
        if len(candidate) <= max_length:
            current_chunk = candidate
        else:
            if current_chunk:
                chunks.append(current_chunk.strip())
            current_chunk = sentence

    if current_chunk.strip():
        chunks.append(current_chunk.strip())

    return [chunk for chunk in chunks if chunk]


def transliterate_latin_word(word: str) -> str:
    lower = word.lower()
    if len(word) == 1 and word in _LAT_LETTERS:
        return _LAT_LETTERS[word]  # одна заглавная буква читается названием: «буква X» -> «буква икс», «план B» -> «бэ»
    if lower in _LATIN_SPECIAL_WORDS:
        result = _LATIN_SPECIAL_WORDS[lower]
    else:
        result_parts = []
        index = 0
        while index < len(lower):
            matched = False
            for source, target in _LATIN_MULTI:
                if lower.startswith(source, index):
                    result_parts.append(target)
                    index += len(source)
                    matched = True
                    break
            if matched:
                continue

            result_parts.append(_LATIN_SINGLE.get(lower[index], lower[index]))
            index += 1
        result = "".join(result_parts)

    if word.isupper():
        return result.upper()
    if word[:1].isupper():
        return result.capitalize()
    return result


def _transliterate_latin_words(text: str) -> str:
    return re.sub(r"[A-Za-z][A-Za-z-]*", lambda match: transliterate_latin_word(match.group(0)), text)


def _split_sentences(text: str) -> List[str]:
    return re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-ZВ«—\-])", text)


def _split_long_sentence(sentence: str, max_length: int) -> List[str]:
    parts = sentence.split(",")
    chunks = []
    current = ""

    for part in parts:
        part = part.strip()
        if not part:
            continue

        candidate = part + ","
        combined = (current + " " + candidate).strip() if current else candidate
        if len(combined) <= max_length:
            current = combined
        else:
            if current:
                chunks.append(current.strip().rstrip(","))
            current = candidate

    if current:
        chunks.append(current.strip().rstrip(","))

    final_chunks = []
    for chunk in chunks:
        if len(chunk) <= max_length:
            final_chunks.append(chunk)
            continue

        words = chunk.split()
        current = ""
        for word in words:
            combined = (current + " " + word).strip() if current else word
            if len(combined) <= max_length:
                current = combined
            else:
                if current:
                    final_chunks.append(current)
                current = word
        if current:
            final_chunks.append(current)

    return [chunk for chunk in final_chunks if chunk]
