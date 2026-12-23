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


# ─── Английские слова латиницей (ответ владельца проекта 14.12.2026: «iPhone» звучал «ифоне») ─────────
# Сначала словарь (служебные слова, техника, слова из книг владельца), потом английские правила для слов
# с английскими приметами (th, ee, oo, w, немая «e» на конце...). Остальное (Adeptus, Imperium, Urbasian,
# русские имена латиницей) по-прежнему буква за буквой: так латынь и итальянский читаются верно.
_EN_WORDS = {
    # Ударения проставлены здесь же: слова из латиницы появляются после словарей ударений, Silero их угадывает
    # («Виндо́ус», «Арима́н»). Односложные без знака.
    # служебные и частые слова названий
    "the": "зе", "of": "оф", "and": "энд", "an": "эн", "in": "ин", "on": "он", "to": "ту", "for": "фор",
    "with": "уиз", "by": "бай", "from": "фром", "at": "эт", "is": "из", "are": "ар", "was": "воз", "be": "би",
    "it": "ит", "this": "зис", "that": "зэт", "my": "май", "your": "ёр", "his": "хиз", "her": "хёр",
    "our": "+ауэр", "their": "зэйр", "you": "ю", "we": "ви", "he": "хи", "she": "ши", "they": "зэй",
    "not": "нот", "no": "н+оу", "yes": "йес", "all": "олл", "one": "уан", "new": "нью", "old": "олд",
    "story": "ст+ори", "short": "шорт", "novel": "н+овел", "book": "бук", "books": "букс", "chapter": "ч+аптер",
    "part": "парт", "end": "энд", "war": "вор", "world": "ворлд", "dark": "дарк", "night": "найт",
    "lord": "лорд", "king": "кинг", "man": "мэн", "men": "мэн", "god": "год", "gods": "годс",
    # техника, сеть, бренды
    "iphone": "айф+он", "ipad": "айп+ад", "imac": "айм+ак", "ios": "ай+ос", "windows": "в+индоус",
    "microsoft": "м+айкрософт", "google": "гугл", "apple": "эппл", "youtube": "ют+уб", "facebook": "ф+ейсбук",
    "twitter": "тв+иттер", "whatsapp": "в+отсап", "telegram": "телегр+ам", "instagram": "инстагр+ам",
    "tiktok": "тикт+ок", "skype": "скайп", "zoom": "зум", "linux": "л+инукс", "android": "андр+оид",
    "ok": "ок+ей", "okay": "ок+ей", "email": "им+ейл", "e-mail": "им+ейл", "wi-fi": "вайф+ай", "wifi": "вайф+ай",
    "bluetooth": "блют+ус", "online": "онл+айн", "offline": "офл+айн", "internet": "интерн+ет",
    "smartphone": "смартф+он", "laptop": "л+эптоп", "computer": "комп+ьютер", "steam": "стим",
    "playstation": "плейст+ейшн", "xbox": "иксб+окс", "amazon": "ам+азон", "netflix": "н+етфликс",
    # Warhammer и книги владельца
    "warhammer": "в+архаммер", "workshop": "в+оркшоп", "games": "геймс", "game": "гейм", "black": "блэк",
    "throne": "трон", "agent": "+эйджент", "players": "пл+ейерс", "fate": "фейт", "scribe": "скрайб",
    "blood": "блад", "lies": "лайз", "truth": "трут", "dreams": "дримс", "ashes": "+эшес", "oaths": "оутс",
    "undying": "анд+айинг", "ahriman": "арим+ан", "john": "джон", "french": "френч", "group": "груп",
    "space": "спейс", "marine": "мар+ин", "marines": "мар+инс", "angel": "+эйнджел", "angels": "+эйнджелс",
    "ultramarine": "ультрамар+ин", "ultramarines": "ультрамар+инс", "wolf": "вулф", "wolves": "вулвз",
    "chaos": "х+аос", "library": "л+айбрери", "inquisition": "инквиз+ишн", "emperor": "+эмперор",
    # латынь Warhammer и латынь, похожая на английское слово
    "mechanicus": "мех+аникус", "omnissiah": "омн+иссия", "ave": "+аве", "vale": "в+але",
}
_EN_LONG = {"A": "ей", "I": "ай", "O": "о", "U": "ю", "E": "и"}  # гласная перед немой «e» на конце
_EN_MULTI = (
    ("tion", "шн"), ("sion", "жн"), ("ight", "айт"), ("igh", "ай"), ("ying", "айинг"), ("dge", "дж"),
    ("tch", "ч"), ("sh", "ш"), ("ch", "ч"), ("th", "т"), ("wh", "у"), ("ph", "ф"), ("ck", "к"), ("qu", "кв"),
    ("ee", "и"), ("ea", "и"), ("oo", "у"), ("ai", "ей"), ("ay", "ей"), ("ei", "ей"), ("ey", "ей"),
    ("oi", "ой"), ("oy", "ой"), ("ow", "оу"), ("ou", "ау"), ("au", "о"), ("aw", "о"), ("ew", "ью"),
)
_EN_SINGLE = dict(_LATIN_SINGLE, j="дж", y="й", Y="и", S="с", J="дж", **_EN_LONG)
_EN_MARK = re.compile(r"th|wh|ee|oo|ea|ay|ey|oy|ow|ou|aw|igh|w|j|ck|[^aeiouy]y$|[aeiou][^aeiouywx]es?$")
_RU_TRANSLIT = re.compile(r"zh|kh|yu|ya|yo|shch|iy$|skiy$|aya$|ov$|ev$|ova$|eva$|ich$")


def _english_word(lower: str) -> str:
    w = re.sub(r"([aeiou])([^aeiouywx])e(s?)$", lambda m: m.group(1).upper() + m.group(2) + m.group(3), lower)
    w = re.sub(r"(?<=[^aeiou])y(?=$|s$|[^aeiou])", "Y", w)   # story, myth: «и»
    w = re.sub(r"c(?=[eiyEIY])", "S", w)                     # «c» перед e, i, y: «с»
    w = re.sub(r"g(?=es?$)", "J", w)                         # age, pages: «дж»
    out, i = [], 0
    while i < len(w):
        for src, dst in _EN_MULTI:
            if w.startswith(src, i):
                out.append(dst)
                i += len(src)
                break
        else:
            out.append(_EN_SINGLE.get(w[i], w[i]))
            i += 1
    res = "".join(out)
    return ("э" + res[1:]) if lower[:1] == "e" and res[:1] == "е" else res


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

    # Протяжные междометия через многоточие ("А... а!" -> "Аа!"), чтобы синтез не рвал их паузой
    text = re.sub(
        r"(?<![А-Яа-яЁё])([АаОоУуЭэИи])(?:\u2026|\.{2,3})\s*([аоуэи])(?![А-Яа-яЁё])",
        lambda m: (m.group(1) + m.group(2)) if m.group(1).lower() == m.group(2).lower() else m.group(0),
        text,
    )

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
    elif lower in _EN_WORDS:
        result = _EN_WORDS[lower]
    elif not word.isupper() and _EN_MARK.search(lower) and not _RU_TRANSLIT.search(lower):
        result = _english_word(lower)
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
    if lower not in _LATIN_SPECIAL_WORDS and lower not in _EN_WORDS and lower[:1] == "e" and result[:1] == "е":
        result = "э" + result[1:]  # Emperor, Ego: «э», как принято и для английских, и для латинских слов

    if word.isupper() and len(word) > 1 and lower in _EN_WORDS:
        return result  # словарное слово заглавными: «OK» -> «окей», а не «ОКЕЙ»
    if word.isupper():
        return result.upper()
    if word[:1].isupper():  # первую букву заглавной и тогда, когда слово начинается со знака ударения («+Эйджент»)
        i = next((k for k, ch in enumerate(result) if ch.isalpha()), 0)
        return result[:i] + result[i:].capitalize()
    return result


def _latin_token(word: str) -> str:
    if word.lower() in _EN_WORDS or word.lower() in _LATIN_SPECIAL_WORDS:
        return transliterate_latin_word(word)
    # Слитные имена «DesperadoPhobosGroup» по частям: «Десперадо Фобос Груп»
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|-", word) if re.search(r"[a-z][A-Z]", word) else [word]
    return " ".join(transliterate_latin_word(p) for p in parts if p != "-") if len(parts) > 1 else transliterate_latin_word(word)


def _transliterate_latin_words(text: str) -> str:
    return re.sub(r"[A-Za-z][A-Za-z-]*", lambda match: _latin_token(match.group(0)), text)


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
