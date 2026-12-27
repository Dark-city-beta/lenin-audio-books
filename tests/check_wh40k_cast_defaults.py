"""Проверка канонических голосов вселенной Warhammer 40 000 (Император, Малкадор + 17 примархов без Ангрона)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from src.casting import UNIVERSE_CANONICAL_VOICES, apply_universe_canonical_voices, cast_voices, match_universe_voice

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


# 1. Ангрон удалён из каталога и не закреплён в каноне
check("wh40k_angron" not in config.VOICE_CATALOG, "wh40k_angron удалён из VOICE_CATALOG")
check("wh40k_angron" not in UNIVERSE_CANONICAL_VOICES["warhammer40k"], "wh40k_angron отсутствует в каноне WH40k")
check(match_universe_voice("Ангрон", "warhammer40k") is None, "Ангрон не получает закреплённый голос")

# 2. Все 19 закреплённых голосов на месте и сопоставляются по имени и алиасам
expected_cases = [
    ("Император", "wh40k_emperor"),
    ("Император Человечества", "wh40k_emperor"),
    ("Малкадор", "wh40k_malcador"),
    ("Малкадор Сигиллит", "wh40k_malcador"),
    ("Регент Терры", "wh40k_malcador"),
    ("Лев Эль'Джонсон", "wh40k_lion"),
    ("Фулгрим", "wh40k_fulgrim"),
    ("Пертурабо", "wh40k_perturabo"),
    ("Примарх Пертурабо", "wh40k_perturabo"),
    ("Джагатай Хан", "wh40k_khan"),
    ("Леман Русс", "wh40k_russ"),
    ("Волчий Король", "wh40k_russ"),
    ("Рогал Дорн", "wh40k_dorn"),
    ("Конрад Кёрз", "wh40k_curze"),
    ("Ночной Призрак", "wh40k_curze"),
    ("Сангвиний", "wh40k_sanguinius"),
    ("Феррус Манус", "wh40k_ferrus"),
    ("Робут Жиллиман", "wh40k_guilliman"),
    ("Мортарион", "wh40k_mortarion"),
    ("Магнус", "wh40k_magnus"),
    ("Магнус Красный", "wh40k_magnus"),
    ("Алый Король", "wh40k_magnus"),
    ("Хорус Луперкаль", "wh40k_horus"),
    ("Гор", "wh40k_horus"),
    ("Лоргар Аврелиан", "wh40k_lorgar"),
    ("Вулкан", "wh40k_vulkan"),
    ("Корвус Коракс", "wh40k_corax"),
    ("Альфарий", "wh40k_alpharius"),
    ("Омегон", "wh40k_alpharius"),
]
for spk, exp_vid in expected_cases:
    got = match_universe_voice(spk, "warhammer40k")
    check(got == exp_vid, f"WH40k match '{spk}' -> {got} (ожидалось {exp_vid})")

# 3. Защита от ложных совпадений и не-WH40k вселенных
for false_spk in ("Сын Хоруса", "Жрец Императора", "Воин Льва", "Капитан Дорна", "Слуга Малкадора", "Форрикс", "Азек Ариман"):
    check(match_universe_voice(false_spk, "warhammer40k") is None, f"нет ложного срабатывания на '{false_spk}'")

check(match_universe_voice("Магнус", "") is None, "при пустой вселенной канон WH40k не применяется")
check(match_universe_voice("Император", "none") is None, "при universe='none' канон WH40k не применяется")

# 4. Полный cast_voices() на мини-сценарии книги по WH40k: канон ставится, а обычные герои не воруют голоса примархов
script = [
    {"type": "dialogue", "speaker": "Магнус", "gender": "male", "text": "На Просперо мы ищем истину."},
    {"type": "dialogue", "speaker": "Пертурабо", "gender": "male", "text": "Из железа рождается сила."},
    {"type": "dialogue", "speaker": "Император", "gender": "male", "text": "Они - мой оплот против Ужаса."},
    {"type": "dialogue", "speaker": "Малкадор Сигиллит", "gender": "male", "text": "Мы хранили древние тайны."},
    {"type": "dialogue", "speaker": "Ангрон", "gender": "male", "text": "Я не буду рабом."},
    {"type": "dialogue", "speaker": "Форрикс", "gender": "male", "text": "Приказ выполнен, повелитель."},
    {"type": "dialogue", "speaker": "Атхарва", "gender": "male", "text": "Путь открыт."},
]
res = cast_voices(script, "eugene", verbose=False, universe="warhammer40k")
check(res["Магнус"] == "wh40k_magnus", f"cast_voices: Магнус -> {res['Магнус']}")
check(res["Пертурабо"] == "wh40k_perturabo", f"cast_voices: Пертурабо -> {res['Пертурабо']}")
check(res["Император"] == "wh40k_emperor", f"cast_voices: Император -> {res['Император']}")
check(res["Малкадор Сигиллит"] == "wh40k_malcador", f"cast_voices: Малкадор -> {res['Малкадор Сигиллит']}")
canon_all = set(UNIVERSE_CANONICAL_VOICES["warhammer40k"].keys())
check(res["Форрикс"] not in canon_all, f"обычный персонаж Форрикс ({res['Форрикс']}) не украл голос примарха")
check(res["Атхарва"] not in canon_all, f"обычный персонаж Атхарва ({res['Атхарва']}) не украл голос примарха")
check(res["Ангрон"] not in canon_all, f"Ангрон ({res['Ангрон']}) не получил чужого примарха")

# 5. Изолированный тест /set_universe в web.py (не трогая prod web_state.json и output/script.json)
import web

orig_save_state = web.save_state
orig_save_script = web._save_script
orig_universe = web.state.get("universe")
orig_script = web.state.get("script")
orig_chars = web.state.get("characters")
orig_file = web.state.get("file")
try:
    web.save_state = lambda: None
    web._save_script = lambda: None
    web.state["file"] = ""
    web.state["script"] = [
        {"type": "dialogue", "speaker": "Магнус", "gender": "male", "voice": "eugene", "text": "Тест."},
        {"type": "dialogue", "speaker": "Малкадор", "gender": "male", "voice": "aidar", "text": "Тест."},
        {"type": "dialogue", "speaker": "Форрикс", "gender": "male", "voice": "aidar", "text": "Тест."},
    ]
    web.state["characters"] = [
        {"name": "Магнус", "voice": "eugene"},
        {"name": "Малкадор", "voice": "aidar"},
        {"name": "Форрикс", "voice": "aidar"},
    ]
    client = web.app.test_client()
    r = client.post("/set_universe", json={"universe": "warhammer40k"}).get_json()
    check(r.get("ok") is True and len(r.get("applied") or []) == 2, f"/set_universe применил канон: {r.get('applied')}")
    check(web.state["script"][0]["voice"] == "wh40k_magnus", "/set_universe обновил голос Магнуса в script")
    check(web.state["script"][1]["voice"] == "wh40k_malcador", "/set_universe обновил голос Малкадора в script")
    check(web.state["script"][2]["voice"] == "aidar", "/set_universe не тронул голос Форрикса")
finally:
    web.state["universe"] = orig_universe
    web.state["script"] = orig_script
    web.state["characters"] = orig_chars
    web.state["file"] = orig_file
    web.save_state = orig_save_state
    web._save_script = orig_save_script

print(f"Итог: {ok} OK, {fail} FAIL")
sys.exit(1 if fail else 0)
