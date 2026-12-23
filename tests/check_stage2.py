"""Проверка Этапа 2 (роли автокастинга + превью реплик): venv/bin/python3 tests/check_stage2.py"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import archetypes, casting
import web

ok = 0
fail = 0


def check(cond, msg):
    global ok, fail
    if cond:
        ok += 1
        print(f"OK   {msg}")
    else:
        fail += 1
        print(f"FAIL {msg}")


# 1. Допуски ролей у всех голосов
check(len(config.VOICE_ROLES) == 7, f"VOICE_ROLES: {len(config.VOICE_ROLES)} ролей")
all_valid = all(
    isinstance(info.get("default_roles"), list) and all(r in config.VOICE_ROLES for r in info["default_roles"])
    for info in config.VOICE_CATALOG.values()
)
check(all_valid, "у всех голосов валидный default_roles")

# 2. Правила классификации персонажей
cases = [
    ("Гретчин Макари", "ork"),
    ("Орк-варбосс Гразг", "ork"),
    ("Техножрец Кауль", "robot"),
    ("Сервитор-4", "robot"),
    ("Ведьма Хейзел", "elder_witch"),
    ("Бабка Агафья", "elder_witch"),
    ("Демон Тзинча", "demon"),
    ("Комиссар Каин", "warrior"),
    ("Иван Петров", "human"),
]
for name, expected in cases:
    got = archetypes.detect_role_by_rules(name)
    check(got == expected, f"detect_role_by_rules({name!r}) == {got!r} (ожид. {expected!r})")

# 3. Автокастинг с ролями и disabled_subgroups (в изолированном temp VOICE_ROLES_FILE)
tmp = tempfile.mkdtemp(prefix="lb_stage2_")
orig_roles_file = config.VOICE_ROLES_FILE
orig_save = web.save_state
orig_synth = web.state.get("synth")
try:
    config.VOICE_ROLES_FILE = os.path.join(tmp, "voice_roles.json")
    config._VOICE_ROLES_CACHE.update(path=None, mtime=None, data={})
    web.save_state = lambda: None

    saved = config.save_voice_roles("ork_boy", ["ork", "warrior"])
    check(saved == ["warrior", "ork"], f"save_voice_roles: {saved}")
    check(config.get_voice_roles("ork_boy") == ["warrior", "ork"], "get_voice_roles читает из файла")
    config.save_voice_roles("ork_boy", ["ork"])

    script = [
        {"type": "dialogue", "speaker": "Орк Гразг", "gender": "male", "text": "Вааах! В драку!"},
        {"type": "dialogue", "speaker": "Сервитор-4", "gender": "male", "text": "Слава Омниссии."},
        {"type": "dialogue", "speaker": "Бабка Агафья", "gender": "female", "text": "Ох, сынок, беда."},
        {"type": "dialogue", "speaker": "Иван Петров", "gender": "male", "text": "Доброе утро."},
    ]
    roles = archetypes.classify_characters(script, use_llm=False)
    mp = casting.cast_voices(script, "eugene", verbose=False, char_roles=roles)
    check(config.VOICE_CATALOG[mp["Орк Гразг"]]["subgroup"] == "orks", f"орку выдан орк: {mp['Орк Гразг']}")
    check(config.VOICE_CATALOG[mp["Сервитор-4"]]["subgroup"] == "robots", f"сервитору выдан робот: {mp['Сервитор-4']}")
    check(config.VOICE_CATALOG[mp["Бабка Агафья"]]["subgroup"] == "elders_witches", f"бабке выдана бабка/ведьма: {mp['Бабка Агафья']}")
    check(config.VOICE_CATALOG[mp["Иван Петров"]]["subgroup"] in ("silero", "silero_cis"), f"Ивану выдан базовый голос: {mp['Иван Петров']}")

    # С отключением подгруппы orks
    mp2 = casting.cast_voices(script, "eugene", verbose=False, char_roles=roles, disabled_subgroups=["orks"])
    check(config.VOICE_CATALOG[mp2["Орк Гразг"]]["subgroup"] != "orks",
          f"при disabled_subgroups=['orks'] орк получил откат: {mp2['Орк Гразг']}")

    # 4. API и HTML проверки
    client = web.app.test_client()
    r_set = client.post("/set_voice_roles", json={"voice": "wtc_krepp", "roles": ["elder_witch"]})
    check(r_set.status_code == 200 and r_set.get_json().get("roles") == ["elder_witch"],
          "POST /set_voice_roles работает")

    html = client.get("/").get_data(as_text=True)
    for needle in ("cast-line-play", "cast-line-next", "voice-roles-row", "toggleVoiceRole", "playCharLine", "nextCharLine"):
        check(needle in html, f"в HTML есть '{needle}'")

    # 5. Синтез превью реальной реплики в режиме Silero (подставляем тестовый script в памяти)
    orig_script = web.state.get("script")
    web.state["script"] = [{"type": "narrator", "speaker": "Рассказчик", "voice": "eugene", "text": "Проверка прослушки реплики персонажа работает хорошо."}]
    web.state["synth"] = "silero"
    r_prev = client.post("/preview_character_voice", json={"character": "Рассказчик", "voice": "eugene"})
    dp = r_prev.get_json()
    check(r_prev.status_code == 200 and dp.get("ok") is True and dp.get("audio_url", "").endswith(".wav"),
          f"POST /preview_character_voice -> {dp.get('audio_url')} (cache={dp.get('from_cache')})")
    if dp.get("ok"):
        r_aud = client.get(dp["audio_url"])
        check(r_aud.status_code == 200 and len(r_aud.data) > 1000,
              f"GET {dp['audio_url']} -> {r_aud.status_code}, {len(r_aud.data)} bytes")
finally:
    config.VOICE_ROLES_FILE = orig_roles_file
    config._VOICE_ROLES_CACHE.update(path=None, mtime=None, data={})
    web.state["script"] = orig_script
    web.state["synth"] = orig_synth
    web.save_state = orig_save
    shutil.rmtree(tmp, ignore_errors=True)

print(f"Итог: {ok} OK, {fail} FAIL")
sys.exit(1 if fail else 0)
