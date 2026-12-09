"""
Настройки комплекса Lenin Audio Books 0.4 (AudioBook Director v0.4).
Мульти-TTS: Silero v5_6_ru + Silero v5_cis_base (29 голосов), ESpeech на видеокарте ноутбука; всё офлайн
Многоголосая озвучка | CPU-режим | M4B + MP3
"""
import os

# --- Версионирование ---
VERSION = "0.8.0"
PROJECT_TITLE = "Lenin Audio Books"
PROJECT_NAME = f"{PROJECT_TITLE} 0.8"

# --- Пути ---
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "output")
AUDIO_PARTS_DIR = os.path.join(OUTPUT_DIR, "audio_parts")
CACHE_DIR = os.path.join(OUTPUT_DIR, "cache")
VOICES_DIR = os.path.join(PROJECT_ROOT, "voices")
SCRIPT_JSON_PATH = os.path.join(OUTPUT_DIR, "script.json")
INPUT_DIR = os.path.join(PROJECT_ROOT, "input")
MODELS_DIR = os.path.join(PROJECT_ROOT, "models")
VOICE_SAMPLES_DIR = os.path.join(PROJECT_ROOT, "assets", "voice_samples")
# Очередь заданий, логи заданий, сохранённое состояние бота и веба, список допущенных пользователей
DATA_DIR = os.path.join(PROJECT_ROOT, "data")

# --- Модели Silero (лежат локально, интернет не нужен) ---
# engine -> (id модели, путь к файлу). Источник: https://models.silero.ai/models/tts/ru/
SILERO_MODEL_ID = "v5_6_ru"          # основная русская модель: 5 голосов, ударения, омографы, вопросы
SILERO_CIS_MODEL_ID = "v5_cis_base"  # 29 русских голосов ru_*, ударения ставит silero-stress
SILERO_MODEL_FILES = {
    "silero": (SILERO_MODEL_ID, os.path.join(MODELS_DIR, "silero", f"{SILERO_MODEL_ID}.pt")),
    "silero_cis": (SILERO_CIS_MODEL_ID, os.path.join(MODELS_DIR, "silero", f"{SILERO_CIS_MODEL_ID}.pt")),
}

# --- Группы голосов (порядок = порядок в боте и вебе) ---
VOICE_GROUPS = {
    "silero": {"name": "Silero", "desc": "Локально на сервере, лучшие интонации вопросов и восклицаний"},
    "silero_cis": {"name": "Silero СНГ", "desc": "Локально на сервере, 29 русских голосов"},
    "fantasy": {"name": "Фэнтези/Фантастика",
                "desc": "Нестандартные голоса существ по настоящим записям: гретчины, гоблины. Звучат только в режиме "
                        "ESpeech, в режиме Silero вместо них запасной голос. В автоматическую раздачу не входят: "
                        "назначаются вручную"},
}

_GENDER_RU = {"male": "мужской", "female": "женский"}


def _pitch_word(gender: str, f0: int) -> str:
    """Словесная высота голоса по медианной частоте основного тона (замер 22.11.2026)."""
    if gender == "male":
        return "низкий" if f0 < 110 else ("средний" if f0 < 135 else "высокий")
    return "низкий" if f0 < 185 else ("средний" if f0 < 215 else "высокий")


def _voice(name, gender, engine, f0, desc="", auto_cast=True, group=None, **extra):
    group_id = group or engine
    group = VOICE_GROUPS[group_id]["name"]
    pitch = _pitch_word(gender, f0)
    entry = {
        "name": name,
        "gender": gender,
        "engine": engine,
        "group": group_id,
        "f0": f0,
        "pitch": pitch,
        "auto_cast": auto_cast,  # можно ли автоматически отдавать персонажам
        "desc": desc or f"{_GENDER_RU[gender].capitalize()}, {pitch} голос",
        "label": f"{name} ({group}): {_GENDER_RU[gender]}, {pitch}",
    }
    entry.update(extra)
    return entry


# --- Каталог голосов ---
# f0 = медианная высота тона в Гц, по ней автокастинг подбирает непохожие голоса.
VOICE_CATALOG = {
    # Silero v5_6_ru
    "eugene":  _voice("Евгений", "male", "silero", 97, "Спокойный, зрелый, низкий. Рассказчик по умолчанию"),
    "aidar":   _voice("Айдар", "male", "silero", 120, "Молодой, энергичный"),
    "baya":    _voice("Бая", "female", "silero", 216, "Мягкий, тёплый"),
    "kseniya": _voice("Ксения", "female", "silero", 250, "Чёткий, выразительный, высокий"),
    "xenia":   _voice("Ксения-2", "female", "silero", 200, "Нейтральный, молодой"),
}

# Silero v5_cis_base: русские голоса дикторов из разных регионов. Разборчивость проверена
# распознаванием речи (Whisper): у всех 29 голосов 0% ошибок на тестовой фразе.
_CIS_VOICES = [
    # id, имя, пол, f0
    ("ru_alexandr", "Александр", "male", 115), ("ru_bogdan", "Богдан", "male", 115),
    ("ru_dmitriy", "Дмитрий", "male", 123), ("ru_eduard", "Эдуард", "male", 124),
    ("ru_roman", "Роман", "male", 111), ("ru_marat", "Марат", "male", 136),
    ("ru_safarhuja", "Сафархуджа", "male", 105), ("ru_gamat", "Гамат", "male", 152),
    ("ru_sibday", "Сибдай", "male", 153), ("ru_kejilgan", "Кеджилган", "male", 113),
    ("ru_miyau", "Мияу", "male", 113), ("ru_igor", "Игорь", "male", 172),
    ("ru_aigul", "Айгуль", "female", 177), ("ru_albina", "Альбина", "female", 170),
    ("ru_alfia", "Альфия", "female", 200), ("ru_alfia2", "Альфия-2", "female", 205),
    ("ru_ekaterina", "Екатерина", "female", 222), ("ru_vika", "Вика", "female", 192),
    ("ru_karina", "Карина", "female", 219), ("ru_kermen", "Кермен", "female", 207),
    ("ru_nurgul", "Нургуль", "female", 179), ("ru_oksana", "Оксана", "female", 197),
    ("ru_onaoy", "Онаой", "female", 207), ("ru_ramilia", "Рамиля", "female", 179),
    ("ru_saida", "Саида", "female", 192), ("ru_zara", "Зара", "female", 198),
    ("ru_zhadyra", "Жадыра", "female", 183), ("ru_zhazira", "Жазира", "female", 216),
    ("ru_zinaida", "Зинаида", "female", 175),
]
for _vid, _name, _gender, _f0 in _CIS_VOICES:
    VOICE_CATALOG[_vid] = _voice(_name, _gender, "silero_cis", _f0, speaker=_vid)

# Фэнтези: голоса существ для ESpeech по настоящим записям (engine "espeech_ref", 09.12.2026). Образец ref_wav
# (5-11,5 с, F5 обрезает длиннее 12 с) с точным текстом ref_text клонируется как есть, без Silero. В режиме Silero
# звучит запасной голос fallback. auto_cast=False: в автоматическую раздачу не входят, только вручную.
# Гретчины взяты из любительской озвучки сборника «Орки» (Кинг, Пэйтон), сделанной войс-морфом. Записи это
# голос живого человека, в открытый репозиторий они не входят (.gitignore): лежат только на сервере.
_FANTASY_VOICES = [
    # id, имя, пол, f0, группа, описание, образец, текст образца, запасной голос Silero, текст сэмпла
    ("grt_makari", "Макари", "male", 279, "fantasy",
     "Гретчин: тонкий, писклявый, угодливый торговец (запись: «В варпе что-то зашевелилось»)",
     "grt_makari.wav",
     "О, простите, милорд. Не желаете сквигового мяса? Всего один зуб. Нет? Тогда глоток грибкового вина? "
     "Для вас два зуба.",
     "ru_igor",
     "Хозяин, хозяин! Я всё принёс, как вы велели. Не надо пинать, я сам уйду!"),
    ("grt_sluga", "Гретчин-слуга", "male", 242, "fantasy",
     "Гретчин: испуганный слуга, тонкий и торопливый (запись: «А поутру он проснулся»)",
     "grt_sluga.wav",
     "Не знаю, хозяин, наверно, там, где вы его оставили вчера. Вы на нём поехали к Понторезу, "
     "но обратно вернулись без него.",
     "ru_sibday",
     "Слушаюсь, хозяин! Уже бегу. Только не бейте, я всё сделаю, как вы сказали."),
]
VOICES_REF_DIR = os.path.join(PROJECT_ROOT, "assets", "voices_ref")
for _vid, _name, _gender, _f0, _group, _desc, _wav, _ref_text, _fallback, _sample in _FANTASY_VOICES:
    VOICE_CATALOG[_vid] = _voice(_name, _gender, "espeech_ref", _f0, _desc, auto_cast=False, group=_group,
                                 ref_wav=os.path.join(VOICES_REF_DIR, _wav), ref_text=_ref_text,
                                 fallback=_fallback, sample_text=_sample)

# Облачные голоса Microsoft Edge (dmitry, svetlana) убраны 09.12.2026: комплекс работает офлайн, а
# интернет через VPN бывает недоступен. В старых сценариях и сериях они заменяются прежним запасным голосом.
RETIRED_VOICES = {"dmitry": "eugene", "svetlana": "xenia"}

# Голос рассказчика по умолчанию (авторский текст)
DEFAULT_NARRATOR_VOICE = "eugene"


def voices_in_group(group: str):
    """Список id голосов группы в порядке каталога."""
    return [vid for vid, info in VOICE_CATALOG.items() if info.get("group") == group]

# --- CPU & Оптимизация на сервере Freeman ---
CPU_THREADS = 4  # Защита процессора: используем ровно 4 из 8 потоков Xeon

# --- Парсер ---
DIALOGUE_MARKERS_DASH = ["\u2014", "\u2013", "-"]
DIALOGUE_MARKERS_QUOTES = ["\u00ab", "\u00bb", "\u201e", "\u201c", "\u201d"]

ATTRIBUTION_VERBS = [
    "сказал", "сказала", "спросил", "спросила", "ответил", "ответила",
    "произнёс", "произнесла", "воскликнул", "воскликнула", "прошептал",
    "прошептала", "крикнул", "крикнула", "пробормотал", "пробормотала",
    "заметил", "заметила", "добавил", "добавила", "продолжил", "продолжила",
    "подтвердил", "подтвердила", "возразил", "возразила", "перебил", "перебила",
    "буркнул", "буркнула", "проговорил", "проговорила", "промолвил", "промолвила",
    "прорычал", "прорычала", "простонал", "простонала", "прохрипел", "прохрипела",
    "пропищал", "пропищала", "проскрипел", "проскрипела",
    "подумал", "подумала", "вздохнул", "вздохнула", "усмехнулся", "усмехнулась",
    "рассмеялся", "рассмеялась", "закричал", "закричала", "позвал", "позвала",
    "попросил", "попросила", "приказал", "приказала", "объяснил", "объяснила",
    "пробурчал", "пробурчала", "процедил", "процедила", "выпалил", "выпалила",
    "отрезал", "отрезала", "проворчал", "проворчала",
    "говорит", "молвит", "молвил", "молвила",
    "шепнул", "шепнула", "рявкнул", "рявкнула",
    "пролепетал", "пролепетала", "протянул", "протянула",
]

# --- TTS ---
SILERO_SAMPLE_RATE = 48000
TTS_MAX_CHUNK_LENGTH = 900

# ESpeech на видеокарте ноутбука (декабрь 2026). Сервер D:\tts_lab\scripts\espeech_server.py на ноутбуке
# DARK_CITY_beta; Freeman видит его на своём 127.0.0.1 через обратный ssh-туннель, который открывает сам
# ноутбук (D:\tts_lab\start_espeech.cmd) на первый свободный порт из списка (src/espeech_link.py).
# Включается для задания параметром synth=espeech (--synth espeech).
# Голоса каталога клонируются по образцу: эталонная фраза, прочитанная этим голосом (Silero или СНГ).
ESPEECH_PORTS = (8792, 8793, 8794)
ESPEECH_REF_TEXT = ("Корабль медленно выходил из в+арпа. На мостике стояла тишина, "
                    "и только древние машины гудели где-то глубоко внизу.")
# Единый темп голосов: «x1» для всех = темп этого голоса (tts_engine: voice_tempo). Скорость из веба
# (DEFAULT_SPEED и т.д.) потом одинаково ускоряет или замедляет всю книгу при сборке.
VOICE_TEMPO_SYNC = True
TEMPO_REFERENCE_VOICE = "ru_alexandr"
VOICE_TEMPO_TOL = 0.03       # отклонение темпа, которое не правится
# Голоса, которые в ESpeech на своей ступени говорят быстрее рассказчика так, что серверу нужна поправка
# меньше 0,95: лишнее время F5 отдаёт паузам, а не словам (как у eugene). Их образец читается ступенью
# медленнее. Замер 08.12.2026 (tempo_calibrate.py): на ступени fast 146-148 мс/слог при 160 у рассказчика,
# поправка 0,90-0,95 только удлинила паузы (до 0,92 с).
ESPEECH_REF_SLOWER = ("ru_eduard", "ru_igor", "ru_kejilgan", "ru_miyau", "ru_nurgul")
# Обратный случай (замер 09.12.2026, 12 голосов, ранее не калиброванных): на своей ступени образец медленнее
# рассказчика, слоги 173-177 мс при 161, поправка общей длительности только урезала паузы. Образец ступенью
# быстрее. nurgul наоборот: 143 мс на ступени x-fast, поэтому он в ESPEECH_REF_SLOWER.
ESPEECH_REF_FASTER = ("ru_saida", "ru_zhazira", "ru_zinaida")
# Темп образца рассказчика ru_alexandr: 5,41 слога в секунду речи (как NARRATOR_RATE на сервере ноутбука).
ESPEECH_REF_RATE = 5.41
ESPEECH_TAG = "espeech-rlv2-nfe48-mix2-sync3"  # часть ключа кэша: сменить, если поменялись модель, образцы, разметка; mix2: длительность коротких реплик; tempo1: длительность по слогам; sent1: синтез по предложениям с явными паузами, многоточие (08.12.2026); sent2: образец быстрого голоса медленнее, повтор куска с паузой больше 0,9 с; sync1: образцы всех голосов в темпе рассказчика; sync2: калибровка k по общей длительности, медленнее образцы ESPEECH_REF_SLOWER (09.12.2026); sync3: калибровка остальных 12 голосов каталога, без Edge (09.12.2026)
# Пропуски слов в озвучке ESpeech: каждая новая реплика распознаётся faster-whisper на CPU Freeman,
# где не хватает куска текста, реплика переозвучивается (src/asr_guard.py, 08.12.2026)
ASR_CHECK = True
ASR_PYTHON = "/home/dark/.venv/bin/python3"  # окружение, где стоит faster-whisper (им же пользуется голосовой канал Гермеса)
ASR_MODEL = "small"
ASR_THREADS = 4
ASR_MAX_RETRY = 2
ESPEECH_WAIT_S = 600  # сколько ждать ноутбук, прежде чем остановить задание (готовые реплики остаются в кэше)
SYNTH_ENGINES = {"silero": "Silero (процессор Freeman)", "espeech": "ESpeech (видеокарта ноутбука)"}
# Тишина на стыке кусков длинного абзаца (Silero сам держит ~0,4 с между предложениями внутри куска)
CHUNK_PAUSE_SENTENCE_S = 0.3
CHUNK_PAUSE_COMMA_S = 0.05

# --- Сборщик & Форматы ---
TARGET_LOUDNESS_LUFS = -18.0  # декабрь 2026: было -19, с плавным ограничителем пиков книга выходит ровно на цель
# Безопасный потолок пика: оставляет запас после MP3-кодирования.
ASSEMBLER_MAX_PEAK = 0.79  # -2 dBFS: запас на выбросы после MP3
# Потолок для сырых WAV-сегментов TTS перед кэшем и сборкой.
TTS_RAW_MAX_PEAK = 0.92
# Паузы между частями книги, мс
PAUSE_AFTER_NARRATOR_MS = 800      # после авторского абзаца
PAUSE_AFTER_DIALOGUE_MS = 550      # после реплики, дальше новый абзац (обычно отвечает другой)
PAUSE_SAME_PARAGRAPH_MS = 300      # реплика и ремарка внутри одного абзаца
PAUSE_AFTER_CHAPTER_MS = 2500
PAUSE_SCENE_BREAK_MS = 1600       # разрыв сцены (пустая строка в книге)
# Речь в моно: 96 кбит/с MP3 и 64 кбит/с AAC звучат чисто и в 2-3 раза меньше прежних 192k
MP3_BITRATE = "96k"
M4B_BITRATE = "64k"
EXPORT_BITRATE = MP3_BITRATE  # старое имя настройки
DEFAULT_EXPORT_FORMAT = "both"  # 'mp3', 'm4b', 'both'

# Telegram Bot API принимает файлы до 50 МБ: длиннее режем на части по главам
TELEGRAM_MAX_FILE_MB = 48
TELEGRAM_UPLOAD_TIMEOUT_SEC = 600
# Адрес веб-интерфейса в домашней сети (ссылки на большие файлы из бота)
WEB_PUBLIC_URL = "http://192.168.31.200:5000"

# --- Режиссура и звук ---
ENABLE_THOUGHT_EFFECT = True    # Акустический low-pass фильтр для мыслей персонажей
# Чьим голосом читать мысли и мысленную речь: "character" голосом персонажа (с фильтром мыслей),
# "narrator" голосом рассказчика. Одно правило на всю книгу и серию.
THOUGHT_VOICE = "character"
ENABLE_ACCENT_NORMALIZER = True # Нормализация чисел, дат и контекстных ударений

# --- Скорость чтения ---
# Готовая книга ускоряется или замедляется при сборке (ffmpeg atempo): высота голоса и тембр не меняются,
# паузы меняются вместе с речью, отбивки между главами звучат как есть. Кэш озвученных фраз не сбрасывается.
DEFAULT_SPEED = 1.0
SPEED_MIN = 0.7
SPEED_MAX = 1.5
SPEED_STEP = 0.05


def normalize_speed(value) -> float:
    """Скорость из бота, веба или командной строки: число в пределах SPEED_MIN..SPEED_MAX, шаг SPEED_STEP."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return DEFAULT_SPEED
    if v != v:  # NaN
        return DEFAULT_SPEED
    v = min(SPEED_MAX, max(SPEED_MIN, v))
    return round(round(v / SPEED_STEP) * SPEED_STEP, 2)


def speed_label(value) -> str:
    """1.0 -> «обычная», 1.2 -> «1.2× (быстрее на 20%)»."""
    v = normalize_speed(value)
    if abs(v - 1.0) < 1e-9:
        return "обычная (1×)"
    pct = round(abs(v - 1.0) * 100)
    return f"{v:g}× ({'быстрее' if v > 1 else 'медленнее'} на {pct}%)"


# --- Музыкальные джинглы между главами ---
DEFAULT_JINGLE_STYLE = "none"  # ключ из JINGLE_STYLES; файлы assets/jingles/jingle_<ключ>.wav (generate_jingles.py)
JINGLE_STYLES = {
    "none": {"name": "Без музыки", "desc": "Только естественная пауза тишины (2.5 с)"},
    "classic": {"name": "Классика (Рояль)", "desc": "Гармоничные аккорды фортепиано", "file": "assets/jingles/jingle_classic.wav"},
    "scifi": {"name": "Фантастика (Эмбиент)", "desc": "Атмосферный синтезаторный пэд", "file": "assets/jingles/jingle_scifi.wav"},
    "detective": {"name": "Детектив (Саспенс)", "desc": "Низкое пиццикато и загадочные струнные", "file": "assets/jingles/jingle_detective.wav"},
    "tale": {"name": "Сказка (Колокольчики)", "desc": "Перезвон музыкальной шкатулки", "file": "assets/jingles/jingle_tale.wav"},
    "metal": {"name": "Метал-кор (Электрогитара)", "desc": "Бодрый гитарный проигрыш с барабанами, для приключений и боевиков", "file": "assets/jingles/jingle_metal.wav"},
    "horror": {"name": "Мрачный (Ужасы)", "desc": "Низкий гул, сердцебиение, скрежет и тяжёлый удар", "file": "assets/jingles/jingle_horror.wav"},
    "darkfantasy": {"name": "Дарк фэнтези (Хор)", "desc": "Мужской хор, низкие струнные, литавры и погребальный колокол", "file": "assets/jingles/jingle_darkfantasy.wav"},
}

# --- Режим разметки текста ---
DEFAULT_ANALYSIS_MODE = "hybrid"  # "heuristic" (только парсер) или "hybrid" (парсер + Qwen на этом сервере)

# --- LLM для разметки говорящих: llama-server на Freeman (OpenAI-совместимый API) ---
LLM_API_URL = "http://127.0.0.1:8080"
LLM_TIMEOUT_SEC = 300       # на один фрагмент
LLM_CHUNK_CHARS = 3500      # размер фрагмента книги в одном запросе

# --- Создаём директории ---
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(AUDIO_PARTS_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(VOICES_DIR, exist_ok=True)
os.makedirs(INPUT_DIR, exist_ok=True)
os.makedirs(os.path.join(os.path.dirname(__file__), "assets", "jingles"), exist_ok=True)
os.makedirs(VOICE_SAMPLES_DIR, exist_ok=True)
os.makedirs(os.path.join(DATA_DIR, "logs"), exist_ok=True)

