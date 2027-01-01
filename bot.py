"""
Lenin Audio Books 0.3 (AudioBook Director v0.3)
Telegram-бот для управления многоголосым комплексом озвучки аудиокниг.
Silero TTS v5 + Silero СНГ, ESpeech на ноутбуке, всё офлайн | CPU-оптимизация | Интерактивный кастинг | MP3 + M4B
"""
import asyncio
import logging
import os
import re
import json
import traceback
from urllib.parse import quote
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
    FSInputFile, ErrorEvent,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Конфиг ---
with open("config.json", "r", encoding="utf-8") as f:
    json_config = json.load(f)

TOKEN = json_config.get("telegram_bot_token")

import config
from src import jobs
from src.delivery import split_for_telegram, book_files
from src.book_import import import_book, BookImportError, SUPPORTED_EXTS, SUPPORTED_HINT

os.makedirs(config.INPUT_DIR, exist_ok=True)
ORIGINALS_DIR = os.path.join(config.INPUT_DIR, "_originals")
os.makedirs(ORIGINALS_DIR, exist_ok=True)
os.makedirs(config.OUTPUT_DIR, exist_ok=True)
STATE_DIR = os.path.join(config.DATA_DIR, "bot_state")
os.makedirs(STATE_DIR, exist_ok=True)

bot = Bot(token=TOKEN)
dp = Dispatcher()


# ═══════════════════════════════════════════════════════════════════════════
# Доступ: только владелец (и кого он добавит). Получить доступ: /claim КОД
# ═══════════════════════════════════════════════════════════════════════════
ALLOWED_FILE = os.path.join(config.DATA_DIR, "allowed_users.json")
CLAIM_FILE = os.path.join(config.DATA_DIR, "claim_code.txt")


def allowed_users() -> set:
    ids = set(int(x) for x in json_config.get("allowed_user_ids", []) or [])
    try:
        with open(ALLOWED_FILE, "r", encoding="utf-8") as f:
            ids |= set(int(x) for x in json.load(f))
    except (FileNotFoundError, ValueError):
        pass
    return ids


def add_allowed(user_id: int) -> None:
    ids = allowed_users() | {user_id}
    with open(ALLOWED_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(sorted(ids), f)
    os.replace(ALLOWED_FILE + ".tmp", ALLOWED_FILE)


@dp.update.outer_middleware()
async def access_and_persist(handler, event: types.Update, data: dict):
    """Пускает только допущенных пользователей и сохраняет их состояние после каждого действия."""
    user = data.get("event_from_user")
    if user is None:
        return await handler(event, data)
    msg_text = event.message.text if event.message and event.message.text else ""
    if user.id not in allowed_users() and not msg_text.startswith("/claim"):
        logger.warning(f"Доступ запрещён: id={user.id} @{user.username} {user.full_name}")
        if event.message:
            await event.message.answer(f"Доступ к боту закрыт. Твой Telegram ID: {user.id}")
        elif event.callback_query:
            await event.callback_query.answer("Доступ закрыт")
        return None
    try:
        return await handler(event, data)
    finally:
        if user.id in user_state:
            save_state(user.id)


@dp.message(Command("claim"))
async def cmd_claim(message: types.Message):
    code = (message.text or "").split(maxsplit=1)[1].strip() if len((message.text or "").split()) > 1 else ""
    try:
        with open(CLAIM_FILE, "r", encoding="utf-8") as f:
            expected = f.read().strip()
    except FileNotFoundError:
        expected = ""
    if expected and code == expected:
        add_allowed(message.from_user.id)
        os.remove(CLAIM_FILE)  # код одноразовый
        logger.warning(f"Владелец добавлен: id={message.from_user.id} @{message.from_user.username}")
        await message.answer("Готово: доступ к боту открыт для тебя. Остальным бот закрыт.", reply_markup=main_keyboard())
    else:
        await message.answer("Неверный или уже использованный код.")

# --- Глобальный TTS-движок ---
_tts_engine = None

def _get_tts_engine():
    global _tts_engine
    if _tts_engine is None:
        from src.tts_engine import TTSEngine
        _tts_engine = TTSEngine()
    return _tts_engine


# --- Состояние пользователей: в памяти + data/bot_state/<id>.json (переживает перезапуск) ---
user_state = {}
PERSISTED = ("file", "narrator", "excluded", "export_format", "jingle_style", "speed", "analysis_mode", "characters", "series", "synth")


def _default_narrator() -> str:
    """Живой Qwen-рассказчик по умолчанию для новых пользователей Telegram-бота."""
    if "wtc_narrator" in config.VOICE_CATALOG:
        return "wtc_narrator"
    for vid, info in config.VOICE_CATALOG.items():
        if info.get("subgroup") == "narrators" and info.get("qwen"):
            return vid
    for vid, info in config.VOICE_CATALOG.items():
        if info.get("qwen") and not info.get("rvc"):
            return vid
    return config.DEFAULT_NARRATOR_VOICE


def _default_state() -> dict:
    return {
        "file": None,
        "narrator": _default_narrator(),
        "excluded": set(),
        "export_format": getattr(config, "DEFAULT_EXPORT_FORMAT", "both"),
        "jingle_style": getattr(config, "DEFAULT_JINGLE_STYLE", "none"),
        "speed": config.DEFAULT_SPEED,
        "analysis_mode": getattr(config, "DEFAULT_ANALYSIS_MODE", "hybrid"),
        "series": "",  # серия книг, заданная командой /series ("" = определить по книге)
        "synth": "espeech",  # синтез, команда /synth: espeech (Qwen/ESpeech на ноутбуке) или silero (резерв CPU Freeman)
        "script": None,
        "characters": {},
    }


def _script_path(book: str) -> str:
    return os.path.join(config.OUTPUT_DIR, f"{os.path.splitext(os.path.basename(book))[0]}_script.json")


def get_state(user_id: int) -> dict:
    if user_id not in user_state:
        st = _default_state()
        try:
            with open(os.path.join(STATE_DIR, f"{user_id}.json"), "r", encoding="utf-8") as f:
                saved = json.load(f)
            st.update({k: saved[k] for k in PERSISTED if k in saved})
            st["excluded"] = {v for v in (st.get("excluded") or []) if v in config.VOICE_CATALOG}
            st["speed"] = config.normalize_speed(st.get("speed", config.DEFAULT_SPEED))
            if st["narrator"] not in config.VOICE_CATALOG:
                st["narrator"] = _default_narrator()
            if st.get("file") and os.path.exists(_script_path(st["file"])):
                with open(_script_path(st["file"]), "r", encoding="utf-8") as f:
                    st["script"] = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.error(f"state {user_id} load error: {e}")
        user_state[user_id] = st
    return user_state[user_id]


def save_state(user_id: int) -> None:
    st = user_state.get(user_id)
    if not st:
        return
    data = {k: (sorted(st[k]) if isinstance(st.get(k), set) else st.get(k)) for k in PERSISTED}
    path = os.path.join(STATE_DIR, f"{user_id}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def user_jobs(user_id: int, kind: str = None):
    return jobs.active(source="bot", user_id=user_id, kind=kind)


# ═══════════════════════════════════════════════════════════════════════════
# Клавиатуры
# ═══════════════════════════════════════════════════════════════════════════

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Начать озвучку")],
            [KeyboardButton(text="🎭 Кастинг героев"), KeyboardButton(text="🎵 Джинглы глав")],
            [KeyboardButton(text="Выбор формата"), KeyboardButton(text="Каталог голосов")],
            [KeyboardButton(text="⏱ Скорость чтения"), KeyboardButton(text="Статус")],
        ],
        resize_keyboard=True,
    )


SPEED_PRESETS = (0.8, 1.0, 1.2, 1.5)


def speed_scale(speed: float) -> str:
    """Шкала для сообщения: 0.7× ▱▱▰▱▱▱ 1.5×, бегунок стоит на текущей скорости."""
    steps = round((config.SPEED_MAX - config.SPEED_MIN) / config.SPEED_STEP)
    pos = round((config.normalize_speed(speed) - config.SPEED_MIN) / config.SPEED_STEP)
    cells = 12
    at = round(pos * (cells - 1) / steps) if steps else 0
    bar = "".join("●" if i == at else "─" for i in range(cells))
    return f"{config.SPEED_MIN:g}× {bar} {config.SPEED_MAX:g}×"


def speed_text(speed: float) -> str:
    return (
        "⏱ Скорость чтения\n"
        "────────────────────────\n\n"
        f"{speed_scale(speed)}\n"
        f"Сейчас: {config.speed_label(speed)}\n\n"
        "Голос не становится выше или ниже, меняется только темп. "
        "Действует на следующую озвучку; уже озвученные фразы берутся из кэша, поэтому пересборка на другой скорости идёт быстро."
    )


def speed_keyboard(speed: float):
    speed = config.normalize_speed(speed)
    presets = [_btn(f"{'✅ ' if abs(speed - p) < 1e-9 else ''}{p:g}×", f"spd:{p:g}") for p in SPEED_PRESETS]
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("➖ медленнее", "spd:-"), _btn(f"{speed:g}×", "spd:="), _btn("быстрее ➕", "spd:+")],
        presets,
        [_btn(" Готово", "spd:done")],
    ])


def format_keyboard(current_fmt: str):
    def mark(fmt_code):
        return " [выбрано]" if current_fmt == fmt_code else ""

    buttons = [
        [InlineKeyboardButton(text=f"🎵 Только MP3 (плееры, магнитолы){mark('mp3')}", callback_data="set_fmt_mp3")],
        [InlineKeyboardButton(text=f"📚 Только M4B (главы, обложка, закладки){mark('m4b')}", callback_data="set_fmt_m4b")],
        [InlineKeyboardButton(text=f"📦 Оба формата (MP3 + M4B){mark('both')}", callback_data="set_fmt_both")],
        [InlineKeyboardButton(text=" Готово", callback_data="fmt_done")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def jingle_keyboard(current_style: str):
    config.load_custom_jingles()
    buttons = []
    jstyles = getattr(config, "JINGLE_STYLES", {})
    for j_id, j_info in jstyles.items():
        mark = " [выбрано]" if current_style == j_id else ""
        buttons.append([
            InlineKeyboardButton(text=f"{j_info['name']}{mark}", callback_data=f"set_jingle_{j_id}")
        ])
    buttons.append([
        InlineKeyboardButton(text=" Готово", callback_data="jingle_done")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ─── Каталог голосов: группы, страницы, короткие callback_data по номерам ───
# В callback_data передаём номера (а не имена): id голосов содержат "_", а лимит Telegram 64 байта.
VOICE_IDS = list(config.VOICE_CATALOG.keys())


def _voice_ids():
    config.load_custom_voices()
    return list(config.VOICE_CATALOG.keys())
GROUP_IDS = list(config.VOICE_GROUPS.keys())
PAGE_SIZE = 8


def _btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def voice_title(vid: str, with_group: bool = False) -> str:
    info = config.VOICE_CATALOG.get(vid, {})
    g = "👨" if info.get("gender") == "male" else "👩"
    group = f" [{config.VOICE_GROUPS.get(info.get('group'), {}).get('name', '')}]" if with_group else ""
    return f"{g} {info.get('name', vid)}{group}, {info.get('pitch', '')}"


def _group_voices(gi: int):
    return config.voices_in_group(GROUP_IDS[gi])


def _nav_row(prefix: str, page: int, total: int):
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    if pages == 1:
        return []
    row = []
    if page > 0:
        row.append(_btn("◀", f"{prefix}:{page - 1}"))
    row.append(_btn(f"{page + 1}/{pages}", "noop"))
    if page < pages - 1:
        row.append(_btn("▶", f"{prefix}:{page + 1}"))
    return [row]


def voices_keyboard(state: dict):
    """Корень каталога: рассказчик + группы голосов."""
    narrator = state["narrator"]
    buttons = [[_btn(f"⭐ Рассказчик: {voice_title(narrator, True)} [сменить]", "nrg")]]
    excluded = state["excluded"]
    for gi, gid in enumerate(GROUP_IDS):
        vids = config.voices_in_group(gid)
        auto = [v for v in vids if config.VOICE_CATALOG[v].get("auto_cast", True)]
        on = sum(1 for v in auto if v not in excluded)
        tail = f"{on} из {len(auto)} включено" if auto else f"только вручную, голосов {len(vids)}"
        buttons.append([_btn(f"{config.VOICE_GROUPS[gid]['name']}: {tail}", f"vg:{gi}:0")])
    buttons.append([_btn("Готово", "voices_done")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def group_keyboard(state: dict, gi: int, page: int):
    """Голоса группы: включить/выключить для персонажей + сэмпл."""
    vids = _group_voices(gi)
    buttons = []
    for vid in vids[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        vi = _voice_ids().index(vid)
        if not config.VOICE_CATALOG[vid].get("auto_cast", True):
            mark = "✋"  # только вручную: в автоматическую раздачу не входит
        else:
            mark = "✅" if vid not in state["excluded"] else "⬜"
        buttons.append([_btn(f"{mark} {voice_title(vid)}", f"tg:{vi}:{gi}:{page}"), _btn("▶", f"sm:{vi}")])
    buttons += _nav_row(f"vg:{gi}", page, len(vids))
    buttons.append([_btn("<< К группам", "back_to_voices")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def narrator_groups_keyboard():
    buttons = [[_btn(f"{config.VOICE_GROUPS[gid]['name']}: {config.VOICE_GROUPS[gid]['desc']}", f"nrv:{gi}:0")]
               for gi, gid in enumerate(GROUP_IDS)]
    buttons.append([_btn("<< Назад", "back_to_voices")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def narrator_voices_keyboard(state: dict, gi: int, page: int):
    vids = _group_voices(gi)
    buttons = []
    for vid in vids[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        vi = _voice_ids().index(vid)
        star = "⭐ " if vid == state["narrator"] else ""
        buttons.append([_btn(f"{star}{voice_title(vid)}", f"nr:{vi}"), _btn("▶", f"sm:{vi}")])
    buttons += _nav_row(f"nrv:{gi}", page, len(vids))
    buttons.append([_btn("<< К группам", "nrg")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _char_names(state: dict):
    return list(state.get("characters", {}).keys())


def _char_label(name: str) -> str:
    return "Рассказчик" if name == "narrator" else name


def casting_keyboard(state: dict, page: int = 0):
    buttons = []
    names = _char_names(state)
    if not names:
        buttons.append([_btn("Сначала загрузи книгу (FB2, EPUB, TXT...)", "noop")])
    else:
        for ci in range(page * PAGE_SIZE, min(len(names), (page + 1) * PAGE_SIZE)):
            name = names[ci]
            vid = state["characters"][name]
            buttons.append([_btn(f"🎭 {_char_label(name)} ➔ {config.VOICE_CATALOG.get(vid, {}).get('name', vid)}", f"cc:{ci}")])
        buttons += _nav_row("cpg", page, len(names))
    buttons.append([_btn("Готово", "casting_done")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def casting_groups_keyboard(ci: int):
    buttons = [[_btn(config.VOICE_GROUPS[gid]["name"], f"cg:{ci}:{gi}:0")] for gi, gid in enumerate(GROUP_IDS)]
    buttons.append([_btn("<< Отмена", "casting_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def casting_voices_keyboard(state: dict, ci: int, gi: int, page: int):
    vids = _group_voices(gi)
    names = _char_names(state)
    current = state["characters"].get(names[ci]) if ci < len(names) else None
    buttons = []
    for vid in vids[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        vi = _voice_ids().index(vid)
        mark = "✔ " if vid == current else ""
        buttons.append([_btn(f"{mark}{voice_title(vid)}", f"as:{ci}:{vi}"), _btn("▶", f"sm:{vi}")])
    buttons += _nav_row(f"cg:{ci}:{gi}", page, len(vids))
    buttons.append([_btn("<< К группам", f"cc:{ci}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _cb_ints(data: str):
    """'vg:1:0' -> [1, 0]"""
    return [int(x) for x in data.split(":")[1:]]


# ═══════════════════════════════════════════════════════════════════════════
# Хэндлеры
# ═══════════════════════════════════════════════════════════════════════════

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    try:
        get_state(message.from_user.id)
        text = (
            f"📖 {config.PROJECT_NAME}: студия аудиокниг\n"
            f"Qwen3-TTS + ESpeech ({len(config.VOICE_CATALOG)} голосов в каталоге), локально без интернета\n"
            "────────────────────────\n\n"
            "Как пользоваться:\n"
            "1. Отправь мне файл книги: FB2, EPUB, TXT, RTF, DOC, DOCX, HTML или ZIP-архив с ней\n"
            "2. Бот автоматически разберёт текст, найдет персонажей и назначит роли\n"
            "3. По кнопке «🎭 Кастинг героев» можно перенастроить голоса персонажей\n"
            "4. По кнопке «🎵 Джинглы глав» можно выбрать музыкальные отбивки, по «⏱ Скорость чтения» темп\n"
            "5. Нажми «Начать озвучку» и получи готовую аудиокнигу!\n\n"
            "Серия книг: /series Название (до отправки книги). У книг одной серии общие персонажи и голоса."
        )
        await message.answer(text, reply_markup=main_keyboard())
    except Exception as e:
        logger.error(f"cmd_start error: {e}")
        await message.answer(f"Ошибка: {e}")


def _espeech_online() -> bool:
    from src import espeech_link
    return espeech_link.online()


@dp.message(Command("synth"))
async def cmd_synth(message: types.Message):
    """/synth espeech: озвучка на видеокарте ноутбука; /synth silero: на процессоре Freeman."""
    state = get_state(message.from_user.id)
    arg = (message.text or "").split(maxsplit=1)
    choice = arg[1].strip().lower() if len(arg) > 1 else ""
    if choice in config.SYNTH_ENGINES:
        state["synth"] = choice
    online = await asyncio.to_thread(_espeech_online)
    cur = state.get("synth", "espeech")
    await message.answer(
        f"Синтез: {config.SYNTH_ENGINES.get(cur, cur)}.\n"
        f"Ноутбук с ESpeech: {'на связи' if online else 'не отвечает (запустите на нём start_espeech.cmd)'}.\n\n"
        "/synth espeech: ESpeech на видеокарте ноутбука (звучит лучше)\n/synth silero: Silero на процессоре Freeman")


@dp.message(Command("series"))
async def cmd_series(message: types.Message):
    """/series Название: книги серии получают общих персонажей и голоса. /series - : определять по книге."""
    from src import series as series_db
    state = get_state(message.from_user.id)
    arg = (message.text or "").split(maxsplit=1)
    name = re.sub(r"\s+", " ", arg[1]).strip()[:100] if len(arg) > 1 else None
    if name is None:
        known = series_db.list_series()
        lines = [f"Серия сейчас: «{state.get('series')}»" if state.get("series") else
                 "Серия сейчас определяется по книге (из FB2 или названия «Серия: книга»)."]
        if known:
            lines.append("\nИзвестные серии:")
            lines += [f"• {s['name']}: персонажей {s['characters']}, книг {s['books']}" for s in known[:30]]
        lines.append("\nЗадать: /series Название\nСбросить: /series -")
        await message.answer("\n".join(lines))
        return
    state["series"] = "" if name in ("-", "—", "нет", "сброс") else name
    await message.answer(f"Серия: «{state['series']}». Следующие книги получат общих персонажей и голоса."
                         if state["series"] else "Серия будет определяться по книге.")


@dp.message(F.text == "Выбор формата")
async def choose_format(message: types.Message):
    state = get_state(message.from_user.id)
    current_fmt = state.get("export_format", "both")
    fmt_names = {"mp3": "Только MP3", "m4b": "Только M4B (главы)", "both": "Оба формата (MP3 + M4B)"}
    text = (
        "Выбор формата сохранения аудиокниги:\n"
        "────────────────────────\n\n"
        f"Текущий выбор: {fmt_names.get(current_fmt, current_fmt)}\n\n"
        "• MP3 — универсальный формат для любых плееров и автомагнитол\n"
        "• M4B — контейнер аудиокниг (главы с названиями, обложка из FB2, закладки)\n"
        "• Оба — создаст и MP3, и M4B"
    )
    await message.answer(text, reply_markup=format_keyboard(current_fmt))


@dp.callback_query(F.data.startswith("set_fmt_"))
async def set_format_callback(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    fmt = callback.data.replace("set_fmt_", "")
    if fmt in ("mp3", "m4b", "both"):
        state["export_format"] = fmt
        fmt_names = {"mp3": "Только MP3", "m4b": "Только M4B", "both": "Оба (MP3 + M4B)"}
        await callback.answer(f"Выбран: {fmt_names[fmt]}")
        try:
            await callback.message.edit_reply_markup(reply_markup=format_keyboard(fmt))
        except Exception:
            pass


@dp.callback_query(F.data == "fmt_done")
async def fmt_done_callback(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    fmt = state.get("export_format", "both")
    fmt_names = {"mp3": "Только MP3", "m4b": "Только M4B (главы)", "both": "Оба формата (MP3 + M4B)"}
    await callback.answer("Формат сохранён!")
    await callback.message.edit_text(f"Формат зафиксирован: {fmt_names.get(fmt, fmt)}")


@dp.message(F.text == "🎵 Джинглы глав")
async def choose_jingles(message: types.Message):
    config.load_custom_jingles()
    state = get_state(message.from_user.id)
    current_jingle = state.get("jingle_style", "none")
    jstyles = getattr(config, "JINGLE_STYLES", {})
    cur_name = jstyles.get(current_jingle, {}).get("name", current_jingle)
    text = (
        "Музыкальные отбивки (джинглы) между главами:\n"
        "────────────────────────\n\n"
        f"Текущий стиль: {cur_name}\n\n"
        "Выберите музыкальное оформление переходов между главами:"
    )
    await message.answer(text, reply_markup=jingle_keyboard(current_jingle))


@dp.callback_query(F.data.startswith("set_jingle_"))
async def set_jingle_callback(callback: types.CallbackQuery):
    config.load_custom_jingles()
    state = get_state(callback.from_user.id)
    j_id = callback.data.replace("set_jingle_", "")
    jstyles = getattr(config, "JINGLE_STYLES", {})
    if j_id in jstyles:
        state["jingle_style"] = j_id
        await callback.answer(f"Выбран стиль: {jstyles[j_id]['name']}")
        try:
            await callback.message.edit_reply_markup(reply_markup=jingle_keyboard(j_id))
        except Exception:
            pass


@dp.callback_query(F.data == "jingle_done")
async def jingle_done_callback(callback: types.CallbackQuery):
    config.load_custom_jingles()
    state = get_state(callback.from_user.id)
    j_id = state.get("jingle_style", "none")
    jstyles = getattr(config, "JINGLE_STYLES", {})
    await callback.answer("Стиль джингла сохранён!")
    await callback.message.edit_text(f"Отбивки глав: {jstyles.get(j_id, {}).get('name', j_id)}")


@dp.message(F.text == "⏱ Скорость чтения")
async def choose_speed(message: types.Message):
    speed = get_state(message.from_user.id).get("speed", config.DEFAULT_SPEED)
    await message.answer(speed_text(speed), reply_markup=speed_keyboard(speed))


@dp.callback_query(F.data.startswith("spd:"))
async def speed_callback(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    cur = config.normalize_speed(state.get("speed", config.DEFAULT_SPEED))
    arg = callback.data.split(":", 1)[1]
    if arg == "done":
        await callback.answer("Скорость сохранена")
        await callback.message.edit_text(f"Скорость чтения: {config.speed_label(cur)}")
        return
    if arg == "=":
        await callback.answer(config.speed_label(cur))
        return
    if arg in ("+", "-"):
        new = config.normalize_speed(cur + (config.SPEED_STEP if arg == "+" else -config.SPEED_STEP))
    else:
        new = config.normalize_speed(arg)
    if new == cur:
        await callback.answer("Это уже предел шкалы" if arg in ("+", "-") else config.speed_label(cur))
        return
    state["speed"] = new
    await callback.answer(config.speed_label(new))
    try:
        await callback.message.edit_text(speed_text(new), reply_markup=speed_keyboard(new))
    except Exception:
        pass


@dp.message(F.text == "🎭 Кастинг героев")
async def show_casting_menu(message: types.Message):
    state = get_state(message.from_user.id)
    if not state.get("characters"):
        await message.answer("Сначала отправь мне файл книги (FB2, EPUB, TXT, RTF, DOC, HTML или ZIP), чтобы бот определил персонажей.")
        return
    await message.answer(CASTING_TEXT, reply_markup=casting_keyboard(state))


CASTING_TEXT = "🎭 Кастинг персонажей книги:\nНажми на персонажа, чтобы сменить его голос на всю книгу:"
CATALOG_TEXT = (
    "Каталог голосов\n"
    "────────────────────────\n"
    "⭐ Рассказчик: голос авторского текста\n"
    "✅/⬜: голос участвует в автоматической раздаче персонажам\n"
    "▶: послушать голос\n\n"
    "Все голоса работают без интернета: Silero и Silero СНГ на сервере, ESpeech на ноутбуке."
)


@dp.callback_query(F.data == "noop")
async def noop_callback(callback: types.CallbackQuery):
    await callback.answer()


@dp.callback_query(F.data == "casting_menu")
async def back_to_casting(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    await callback.message.edit_text(CASTING_TEXT, reply_markup=casting_keyboard(state))
    await callback.answer()


@dp.callback_query(F.data.startswith("cpg:"))
async def casting_page(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    (page,) = _cb_ints(callback.data)
    await callback.message.edit_reply_markup(reply_markup=casting_keyboard(state, page))
    await callback.answer()


@dp.callback_query(F.data.startswith("cc:"))
async def choose_group_for_char(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    (ci,) = _cb_ints(callback.data)
    names = _char_names(state)
    if ci >= len(names):
        await callback.answer("Список персонажей изменился, открой кастинг заново")
        return
    await callback.message.edit_text(
        f"Голос для «{_char_label(names[ci])}»: выбери группу",
        reply_markup=casting_groups_keyboard(ci),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("cg:"))
async def choose_voice_for_char(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    ci, gi, page = _cb_ints(callback.data)
    names = _char_names(state)
    if ci >= len(names):
        await callback.answer("Список персонажей изменился, открой кастинг заново")
        return
    await callback.message.edit_text(
        f"Голос для «{_char_label(names[ci])}» ({config.VOICE_GROUPS[GROUP_IDS[gi]]['name']}):",
        reply_markup=casting_voices_keyboard(state, ci, gi, page),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("as:"))
async def assign_voice_to_char(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    ci, vi = _cb_ints(callback.data)
    names = _char_names(state)
    if ci >= len(names) or vi >= len(_voice_ids()):
        await callback.answer("Список изменился, открой кастинг заново")
        return
    full_name, voice_id = names[ci], _voice_ids()[vi]
    state["characters"][full_name] = voice_id
    if state.get("script"):
        for s in state["script"]:
            if (s.get("speaker") or "Рассказчик") == full_name:
                s["voice"] = voice_id
        if state.get("file"):
            base_name = os.path.splitext(os.path.basename(state["file"]))[0]
            script_path = os.path.join(config.OUTPUT_DIR, f"{base_name}_script.json")
            with open(script_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(state["script"], f, ensure_ascii=False, indent=2)
            os.replace(script_path + ".tmp", script_path)
            from src import series as series_db
            series_db.set_voice(series_db.book_series(state["file"]), full_name, voice_id)
    if full_name == "narrator":
        state["narrator"] = voice_id
    await callback.answer(f"«{_char_label(full_name)}» теперь: {config.VOICE_CATALOG[voice_id]['name']}")
    await callback.message.edit_text(CASTING_TEXT, reply_markup=casting_keyboard(state, ci // PAGE_SIZE))


@dp.callback_query(F.data == "casting_done")
async def casting_done_callback(callback: types.CallbackQuery):
    await callback.answer("Кастинг сохранён!")
    await callback.message.edit_text("Кастинг персонажей зафиксирован. Можно начинать озвучку!")


@dp.message(F.text == "Каталог голосов")
async def show_voices_catalog(message: types.Message):
    state = get_state(message.from_user.id)
    await message.answer(CATALOG_TEXT, reply_markup=voices_keyboard(state))


@dp.callback_query(F.data.startswith("vg:"))
async def show_voice_group(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    gi, page = _cb_ints(callback.data)
    gid = GROUP_IDS[gi]
    await callback.message.edit_text(
        f"{config.VOICE_GROUPS[gid]['name']}: {config.VOICE_GROUPS[gid]['desc']}\n"
        "✅ участвует в раздаче персонажам, ⬜ отключён. ▶ послушать.",
        reply_markup=group_keyboard(state, gi, page),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("tg:"))
async def toggle_voice(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    vi, gi, page = _cb_ints(callback.data)
    vids = _voice_ids()
    if vi >= len(vids):
        return await callback.answer("Список устарел", show_alert=True)
    voice_id = vids[vi]
    name = config.VOICE_CATALOG[voice_id]["name"]
    if not config.VOICE_CATALOG[voice_id].get("auto_cast", True):
        await callback.answer(f"{name}: только вручную, назначьте его персонажу в разделе ролей", show_alert=True)
        return
    if voice_id in state["excluded"]:
        state["excluded"].discard(voice_id)
        ans = f"{name} включён"
    else:
        remaining = set(vids) - state["excluded"] - {voice_id}
        if not remaining:
            await callback.answer("Нельзя отключить все голоса!")
            return
        state["excluded"].add(voice_id)
        ans = f"{name} отключён"
    await callback.answer(ans)
    try:
        await callback.message.edit_reply_markup(reply_markup=group_keyboard(state, gi, page))
    except Exception:
        pass


@dp.callback_query(F.data == "nrg")
async def select_narrator(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "Голос рассказчика (авторский текст): выбери группу",
        reply_markup=narrator_groups_keyboard(),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("nrv:"))
async def select_narrator_in_group(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    gi, page = _cb_ints(callback.data)
    await callback.message.edit_text(
        f"Рассказчик: {config.VOICE_GROUPS[GROUP_IDS[gi]]['name']}",
        reply_markup=narrator_voices_keyboard(state, gi, page),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("nr:"))
async def set_narrator(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    (vi,) = _cb_ints(callback.data)
    voice_id = _voice_ids()[vi]
    state["narrator"] = voice_id
    info = config.VOICE_CATALOG[voice_id]
    await callback.answer(f"Рассказчик: {info['name']}")
    await callback.message.edit_text(f"Рассказчик: {voice_title(voice_id, True)}", reply_markup=voices_keyboard(state))


@dp.callback_query(F.data == "back_to_voices")
async def back_to_voices(callback: types.CallbackQuery):
    state = get_state(callback.from_user.id)
    await callback.message.edit_text(CATALOG_TEXT, reply_markup=voices_keyboard(state))
    await callback.answer()


def _make_sample_sync(voice_id: str, path: str) -> str:
    from src.tts_engine import save_voice_sample
    return save_voice_sample(_get_tts_engine(), voice_id, path)


@dp.callback_query(F.data.startswith("sm:"))
async def play_sample(callback: types.CallbackQuery):
    (vi,) = _cb_ints(callback.data)
    if vi >= len(_voice_ids()):
        await callback.answer("Неизвестный голос")
        return
    vids = _voice_ids()
    if vi >= len(vids):
        return await callback.answer("Список устарел", show_alert=True)
    voice_id = vids[vi]
    info = config.VOICE_CATALOG[voice_id]
    sample_path = os.path.join(config.VOICE_SAMPLES_DIR, f"{voice_id}.mp3")
    try:
        if not (os.path.exists(sample_path) and os.path.getsize(sample_path) > 1000):
            await callback.answer("Готовлю образец, это займёт несколько секунд...")
            await asyncio.to_thread(_make_sample_sync, voice_id, sample_path)
        else:
            await callback.answer("Отправляю образец...")
        group = config.VOICE_GROUPS.get(info["group"], {}).get("name", "")
        await callback.message.answer_audio(
            FSInputFile(sample_path), title=f"{info['name']} ({group})", performer="Lenin Audio Books",
            caption=f"{voice_title(voice_id, True)}\n{info['desc']}",
        )
    except Exception as e:
        logger.error(f"sample {voice_id} error: {e}")
        await callback.message.answer(f"Не удалось сделать образец голоса {info['name']}: {e}")


@dp.callback_query(F.data == "voices_done")
async def voices_done(callback: types.CallbackQuery):
    await callback.answer("Настройки применены!")
    await callback.message.edit_text("Настройки голосов сохранены.")


# ═══════════════════════════════════════════════════════════════════════════
# Приём файлов
# ═══════════════════════════════════════════════════════════════════════════

@dp.message(F.document)
async def handle_document(message: types.Message):
    try:
        state = get_state(message.from_user.id)
        if user_jobs(message.from_user.id, "analyze"):
            await message.answer("Предыдущая книга ещё разбирается, подожди окончания разметки.")
            return

        document = message.document
        # Только имя файла: «../» и служебные символы из имени убираем
        file_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", os.path.basename(document.file_name or "book.txt")).lstrip(".") or "book.txt"

        # Загрузка готового сценария script.json: он становится сценарием текущей книги
        if file_name.lower().endswith(".json"):
            if not state.get("file") or not os.path.exists(state["file"]):
                await message.answer("Сценарий относится к книге: сначала отправь файл книги, потом её .json.")
                return
            file_info = await bot.get_file(document.file_id)
            buf = await bot.download_file(file_info.file_path)
            try:
                script_data = json.loads(buf.read().decode("utf-8-sig"))
                if not (isinstance(script_data, list) and script_data
                        and all(isinstance(s, dict) and isinstance(s.get("text"), str) for s in script_data)):
                    raise ValueError("нужен список фрагментов вида {\"text\": ..., \"speaker\": ..., \"voice\": ...}")
            except ValueError as e:
                await message.answer(f"Файл «{file_name}» не похож на сценарий: {e}")
                return
            script_path = _script_path(state["file"])
            with open(script_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(script_data, f, ensure_ascii=False, indent=2)
            os.replace(script_path + ".tmp", script_path)
            state["script"] = script_data
            state["characters"] = {}
            for item in script_data:
                state["characters"][item.get("speaker") or "Рассказчик"] = item.get("voice", state["narrator"])
            await message.answer(f"Сценарий «{file_name}» подключён к книге «{os.path.basename(state['file'])}» "
                                 f"(фрагментов: {len(script_data)}). Нажми «Начать озвучку».")
            return

        if not file_name.lower().endswith(SUPPORTED_EXTS):
            await message.answer(f"Принимаю книги в форматах {SUPPORTED_HINT}, либо сценарий .json.")
            return

        file_info = await bot.get_file(document.file_id)
        original_path = os.path.join(ORIGINALS_DIR, file_name)
        status_msg = await message.answer(f"Книга «{file_name}» получена, готовлю текст...")
        await bot.download_file(file_info.file_path, destination=original_path)
        try:
            imported = await asyncio.to_thread(import_book, original_path, config.INPUT_DIR, config.OUTPUT_DIR,
                                               file_name)
        except BookImportError as e:
            await status_msg.edit_text(f"Книгу «{file_name}» нельзя озвучить: {e}")
            return
        downloaded_path = imported["path"]
        notes = f"\n({imported['format']}: {'; '.join(imported['notes'])})" if imported["notes"] else ""
        await status_msg.edit_text(f"Книга «{os.path.basename(downloaded_path)}» готова, ставлю на разметку...{notes}")
        state["file"] = downloaded_path
        state["script"] = None
        state["characters"] = {}

        job_id = jobs.enqueue(
            "analyze", "bot", downloaded_path,
            {"narrator": state["narrator"], "analysis_mode": state.get("analysis_mode", "hybrid"),
             "excluded": sorted(state["excluded"]), "series": state.get("series", ""),
             "synth": state.get("synth", "espeech")},
            user_id=message.from_user.id, chat_id=message.chat.id, message_id=status_msg.message_id,
        )
        start_watcher(job_id)
    except Exception as e:
        logger.error(f"handle_document error: {e}\n{traceback.format_exc()}")
        await message.answer(f"Ошибка: {e}")


# ═══════════════════════════════════════════════════════════════════════════
# Запуск озвучки (через очередь заданий)
# ═══════════════════════════════════════════════════════════════════════════

@dp.message(F.text == "Начать озвучку")
async def start_synthesis(message: types.Message):
    uid = message.from_user.id
    state = get_state(uid)
    if user_jobs(uid, "synth"):
        await message.answer("Озвучка уже идёт или стоит в очереди. Статус: кнопка «Статус».")
        return
    if user_jobs(uid, "analyze"):
        await message.answer("Книга ещё разбирается, подожди окончания разметки.")
        return
    if not state["file"] or not os.path.exists(state["file"]):
        await message.answer("Сначала отправь мне файл книги (FB2, EPUB, TXT, RTF, DOC, HTML или ZIP).")
        return

    file_name = os.path.basename(state["file"])
    script_path = _script_path(state["file"])
    status_msg = await message.answer(f"Озвучка «{file_name}»: ставлю в очередь...")
    job_id = jobs.enqueue(
        "synth", "bot", state["file"],
        {"narrator": state["narrator"], "format": state.get("export_format", "both"),
         "jingle": state.get("jingle_style", "none"), "analysis_mode": state.get("analysis_mode", "hybrid"),
         "synth": state.get("synth", "espeech"),
         "speed": config.normalize_speed(state.get("speed", config.DEFAULT_SPEED)),
         "excluded": sorted(state["excluded"]), "series": state.get("series", ""),
         "script_path": script_path if (state.get("script") and os.path.exists(script_path)) else None},
        user_id=uid, chat_id=message.chat.id, message_id=status_msg.message_id,
    )
    start_watcher(job_id)


@dp.callback_query(F.data.startswith("cx:"))
async def cancel_job(callback: types.CallbackQuery):
    (job_id,) = _cb_ints(callback.data)
    j = jobs.get(job_id)
    if not j or j["user_id"] != callback.from_user.id:
        await callback.answer("Задание не найдено")
        return
    await callback.answer("Отменяю..." if jobs.cancel(job_id) else "Задание уже завершено")


# ─── Наблюдатели: обновляют сообщение статуса и доставляют результат ───

WATCHERS = set()


def start_watcher(job_id: int) -> None:
    if job_id not in WATCHERS:
        WATCHERS.add(job_id)
        asyncio.create_task(watch_job(job_id))


def _cancel_kb(job_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("✖ Отменить", f"cx:{job_id}")]])


async def watch_job(job_id: int) -> None:
    last_text = ""
    try:
        while True:
            j = jobs.get(job_id)
            if j is None:
                return
            name = os.path.basename(j["book"])
            title = "Разметка книги" if j["kind"] == "analyze" else "Озвучка"
            if j["status"] in ("queued", "running"):
                text = f"{title} «{name}»\n\n{jobs.status_text(j)}"
                if text != last_text and j["chat_id"] and j["message_id"]:
                    try:
                        await bot.edit_message_text(text, chat_id=j["chat_id"], message_id=j["message_id"],
                                                    reply_markup=_cancel_kb(job_id))
                        last_text = text
                    except Exception as e:
                        if "not modified" not in str(e):
                            logger.warning(f"watch #{job_id} edit: {e}")
                await asyncio.sleep(4)
                continue
            break
        # Доставка результата: при обрыве связи с Telegram (VPN) повторяем, а не теряем книгу до перезапуска
        for attempt in range(1, 7):
            try:
                await finish_job(j)
                jobs.update(job_id, delivered=1)
                return
            except Exception as e:
                logger.error(f"watch #{job_id} доставка, попытка {attempt}: {e}\n{traceback.format_exc()}")
                await asyncio.sleep(min(30 * attempt, 180))
    except Exception as e:
        logger.error(f"watch #{job_id} error: {e}\n{traceback.format_exc()}")
    finally:
        WATCHERS.discard(job_id)


async def _edit_or_send(j: dict, text: str) -> None:
    try:
        await bot.edit_message_text(text, chat_id=j["chat_id"], message_id=j["message_id"])
    except Exception:
        await bot.send_message(j["chat_id"], text)


async def finish_job(j: dict) -> None:
    name = os.path.basename(j["book"])
    if j["status"] == "cancelled":
        await _edit_or_send(j, f"«{name}»: задание отменено.")
        return
    if j["status"] == "error":
        await _edit_or_send(j, f"«{name}»: ошибка.\n{j['error'][:800]}\nЛог: {j['log_path']}")
        return

    if j["kind"] == "analyze":
        state = get_state(j["user_id"])
        script_path = j["result"].get("script")
        if not script_path or not os.path.exists(script_path):
            await _edit_or_send(j, f"Книга «{name}» загружена, но сценарий не создан. Можно сразу нажать «Начать озвучку».")
            return
        with open(script_path, "r", encoding="utf-8") as sf:
            script_data = json.load(sf)
        if state.get("file") == j["book"]:
            state["script"] = script_data
        char_dict = {}
        for item in script_data:
            char_dict[item.get("speaker") or "Рассказчик"] = item.get("voice", state["narrator"])
        if state.get("file") == j["book"]:
            state["characters"] = char_dict
            save_state(j["user_id"])
        char_lines = [f"• {_char_label(n)} ➔ {config.VOICE_CATALOG.get(v, {}).get('name', v)}"
                      for n, v in list(char_dict.items())[:10]]
        stress_note = ""
        try:
            from src import stress as stress_dict
            disputed = stress_dict.read_text(j["book"]).count("<- проверьте")
            if disputed:
                stress_note = (f"\n\n🔤 Спорных ударений в именах: {disputed}. "
                               f"Проверить и поправить: {config.WEB_PUBLIC_URL} (раздел «Ударения»)")
        except Exception:
            pass
        await _edit_or_send(j, (
            f"📖 Книга «{name}» разобрана!\n"
            f"📊 Фрагментов: {len(script_data)}\n"
            f"👥 Голосов в книге (с рассказчиком): {len(char_dict)}\n\n"
            + "\n".join(char_lines) + stress_note +
            "\n\nНажми «🎭 Кастинг героев» чтобы сменить голоса, или «Начать озвучку»!"
        ))
        return

    base = os.path.splitext(name)[0]
    silent = (j["result"] or {}).get("silent_lines")
    warn = (f"\n⚠️ {silent} реплик озвучить не удалось, вместо них тишина 1 с (подробности в журнале задания)"
            if silent else "")
    await _edit_or_send(j, f"Аудиокнига «{base}» собрана! 🎉 Отправляю файлы...{warn}")
    await send_book_files(j["chat_id"], base, j["params"].get("format", "both"), j["result"])


@dp.message(F.text == "Статус")
async def get_status(message: types.Message):
    state = get_state(message.from_user.id)
    fname = os.path.basename(state["file"]) if state["file"] else "не выбрана"
    nname = config.VOICE_CATALOG.get(state["narrator"], {}).get("name", state["narrator"])
    jstyles = getattr(config, "JINGLE_STYLES", {})
    jname = jstyles.get(state.get("jingle_style", "none"), {}).get("name", "Без музыки")
    active = user_jobs(message.from_user.id)
    work = "\n".join(f"• {'Разметка' if j['kind'] == 'analyze' else 'Озвучка'} «{os.path.basename(j['book'])}»: "
                     f"{jobs.status_text(j)}" for j in active) or "нет"
    text = (
        f"Состояние {config.PROJECT_NAME}:\n"
        "────────────────────────\n"
        f"Задания: {work}\n"
        f"Книга: {fname}\n"
        f"Рассказчик: {nname} ⭐\n"
        f"Формат: {state.get('export_format', 'both').upper()}\n"
        f"Джинглы глав: {jname}\n"
        f"Скорость чтения: {config.speed_label(state.get('speed', config.DEFAULT_SPEED))}\n"
        f"Разметка персонажей: {'парсер + Qwen' if state.get('analysis_mode', 'hybrid') == 'hybrid' else 'только парсер'}\n"
        f"Синтез: {config.SYNTH_ENGINES.get(state.get('synth', 'espeech'), 'ESpeech')} (/synth)\n"
    )
    await message.answer(text)


async def send_book_files(chat_id: int, base_name: str, fmt: str, result: dict = None):
    """Отправляет готовую книгу: MP3 как аудио (частями, если больше лимита Telegram), M4B документом или ссылкой.
    Пути берутся из результата задания (book_files): имя файла книги может не совпадать с именем исходника."""
    files = book_files(base_name, result)
    mp3_path, m4b_path, chapters_json = files["mp3"], files["m4b"], files["chapters"]
    if not any(os.path.exists(files[k]) for k in ("mp3", "m4b") if fmt in (k, "both")):
        await bot.send_message(chat_id, f"Не нашёл на сервере файлы книги «{base_name}». "
                                        f"Они есть в вебе: {config.WEB_PUBLIC_URL}")
        return
    limit_mb = getattr(config, "TELEGRAM_MAX_FILE_MB", 48)
    timeout = getattr(config, "TELEGRAM_UPLOAD_TIMEOUT_SEC", 600)
    author = "Lenin Audio Books"
    try:
        with open(chapters_json, "r", encoding="utf-8") as f:
            author = json.load(f).get("author") or author
    except Exception:
        pass

    if fmt in ("mp3", "both") and os.path.exists(mp3_path):
        parts = await asyncio.to_thread(split_for_telegram, mp3_path, chapters_json, limit_mb)
        if len(parts) > 1:
            await bot.send_message(chat_id, f"Книга длинная: отправляю MP3 в {len(parts)} частях (лимит Telegram {limit_mb} МБ).")
        for p in parts:
            title = base_name if p["total"] == 1 else f"{base_name} ({p['index']} из {p['total']})"
            caption = f"🎵 {title}" + (f"\n{p['label']}" if p["label"] else "")
            try:
                await bot.send_audio(chat_id, FSInputFile(p["path"]), title=title, performer=author,
                                     caption=caption[:1000], request_timeout=timeout)
            except Exception as e:
                logger.error(f"send part {p['path']} error: {e}")
                await bot.send_message(chat_id, f"Не удалось отправить {os.path.basename(p['path'])}: {e}")
            if p["total"] > 1:
                try:
                    os.remove(p["path"])  # временная нарезка, полный файл остаётся на сервере
                except OSError:
                    pass

    if fmt in ("m4b", "both") and os.path.exists(m4b_path):
        size_mb = os.path.getsize(m4b_path) / 1048576
        if size_mb <= limit_mb:
            await bot.send_document(chat_id, FSInputFile(m4b_path),
                                    caption=f"📚 {base_name}.m4b (главы и обложка)", request_timeout=timeout)
        else:
            url = f"{config.WEB_PUBLIC_URL}/files/{quote(os.path.basename(m4b_path))}"
            await bot.send_message(chat_id, f"📚 M4B с главами ({size_mb:.0f} МБ) больше лимита Telegram.\n"
                                            f"Скачать в домашней сети: {url}")


@dp.errors()
async def on_error(event: ErrorEvent):
    """Старая кнопка (меню из прошлого сообщения, список голосов поменялся) не должна молча ломать бота."""
    logger.error("handler error: " + "".join(traceback.format_exception(event.exception)))
    cq = event.update.callback_query
    try:
        if cq is not None:
            await cq.answer("Меню устарело, открой его заново", show_alert=False)
        elif event.update.message is not None:
            await event.update.message.answer(f"Ошибка: {event.exception}")
    except Exception:
        pass
    return True


async def wait_for_telegram() -> None:
    """При старте ждём связи с Telegram (VPN мог ещё не подняться), а не падаем и не перезапускаемся."""
    delay = 5
    while True:
        try:
            me = await bot.get_me()
            logger.info(f"Связь с Telegram есть: @{me.username}")
            return
        except Exception as e:
            logger.warning(f"Нет связи с Telegram ({type(e).__name__}), повтор через {delay} с")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)


async def main():
    print(f"{config.PROJECT_NAME} Telegram Bot запущен!", flush=True)
    jobs.init()
    await wait_for_telegram()
    if not allowed_users():
        logger.warning("Список допущенных пользователей пуст: бот закрыт для всех, доступ через /claim КОД")
    # Возобновляем наблюдение за заданиями, начатыми до перезапуска бота
    for j in jobs.undelivered("bot"):
        start_watcher(j["id"])
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
