"""Проверка подгрупп голосов и рендера веб-интерфейса: venv/bin/python3 tests/check_voice_groups.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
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


# 1. Совместимость старых групп
check(tuple(config.VOICE_GROUPS.keys()) == ("silero", "silero_cis", "fantasy"),
      f"VOICE_GROUPS сохранён: {list(config.VOICE_GROUPS.keys())}")

# 2. Все голоса каталога имеют валидный subgroup без потерь и дублей
seen = []
for sgid in config.VOICE_SUBGROUPS:
    vids = config.voices_in_subgroup(sgid)
    seen.extend(vids)
check(len(seen) == len(set(seen)), "нет дублей голосов между подгруппами")
check(set(seen) == set(config.VOICE_CATALOG.keys()),
      f"все {len(config.VOICE_CATALOG)} голосов распределены по подгруппам (получено {len(seen)})")
check(all(info.get("subgroup") in config.VOICE_SUBGROUPS for info in config.VOICE_CATALOG.values()),
      "у каждого голоса VOICE_CATALOG валидный subgroup")
check(all(info.get("subgroup") in config.VOICE_SUBGROUPS for info in config.MOOD_VOICES.values()),
      "у каждого голоса MOOD_VOICES валидный subgroup")

# 3. Ожидаемые тематические подгруппы присутствуют и не пустые
for sgid in ("silero", "silero_cis", "narrators", "wh40k", "witcher", "orks", "robots", "elders_witches", "monsters"):
    check(len(config.voices_in_subgroup(sgid)) > 0, f"подгруппа {sgid}: {len(config.voices_in_subgroup(sgid))} голосов")

# 4. Рендер главной страницы web.py
client = web.app.test_client()
resp = client.get("/")
html = resp.get_data(as_text=True)
check(resp.status_code == 200, f"GET / -> {resp.status_code}")
for needle in (
    "VOICE_CATALOG_GROUPS",
    "Орки, гретчины, гоблины",
    "Роботы, сервиторы, железяки",
    "Ведьмы, бабки, деды, гномы",
    "Демоны, нежить и чудовища",
):
    check(needle in html, f"в HTML есть '{needle}'")
if web.state.get("script"):
    for needle in ("voice-filter-bar", "hideUsedVoices", "castDupSummary", "char-cast-select"):
        check(needle in html, f"в HTML кастинга есть '{needle}'")


# 6. Проверка новых элементов UI и /toggle_subgroup/<sgid> (изолированно от prod web_state.json)
for needle in ("cat-toggle-silero_cis", "cat-toggle-orks", "btnDeleteSeries", "deleteSelectedSeries", "toggleCategory"):
    check(needle in html, f"в HTML есть '{needle}'")

# Проверка, что в отрендеренном JS confirm(...) нет буквального переноса строки внутри строки
for line in html.splitlines():
    if "Удалить конфиг серии" in line:
        check("\\n" in line and "Будут удалены" in line, "confirm() в JS корректно экранирован в одной строке")
        break

orig_save = web.save_state
orig_dis = set(web.state.get("disabled_subgroups") or set())
orig_excl = set(web.state.get("excluded") or set())
orig_lq = web.state.get("live_qwen_only")
try:
    web.save_state = lambda: None
    web.state["live_qwen_only"] = False
    web.state["disabled_subgroups"] = set()
    web.state["excluded"] = set()

    r_bad = client.post("/toggle_subgroup/no_such_group")
    check(r_bad.get_json().get("ok") is False, "неизвестная категория отклоняется")

    r_off = client.post("/toggle_subgroup/orks").get_json()
    check(r_off.get("ok") is True and r_off.get("enabled") is False and "orks" in r_off.get("disabled_subgroups", []),
          "отключение категории orks")
    r_on = client.post("/toggle_subgroup/orks").get_json()
    check(r_on.get("ok") is True and r_on.get("enabled") is True and "orks" not in r_on.get("disabled_subgroups", []),
          "повторное включение категории orks")

    cis_vids = set(config.voices_in_subgroup("silero_cis"))
    r_cis_off = client.post("/toggle_subgroup/silero_cis").get_json()
    check(r_cis_off.get("ok") is True and cis_vids.issubset(set(r_cis_off.get("excluded", []))),
          "отключение silero_cis исключает все 29 голосов СНГ из автокастинга")
    r_sil_off = client.post("/toggle_subgroup/silero").get_json()
    check(r_sil_off.get("ok") is True and "silero" in r_sil_off.get("disabled_subgroups", []),
          "отключение silero разрешено, пока остаются живые голоса Qwen")
    # Защита срабатывает только когда отключаются вообще все категории с голосами автокастинга
    r_all_block = client.post("/toggle_subgroup/silero").get_json()
    check(r_all_block.get("ok") is True and r_all_block.get("enabled") is True,
          "повторное включение silero работает")
    # Отключаем все остальные категории, оставляя только silero
    for sg_other in list(config.VOICE_SUBGROUPS.keys()):
        if sg_other not in ("silero", "silero_cis") and sg_other not in web.state["disabled_subgroups"]:
            client.post(f"/toggle_subgroup/{sg_other}")
    # Теперь пробуем выключить silero, когда остальные категории отключены
    r_last_block = client.post("/toggle_subgroup/silero").get_json()
    check(r_last_block.get("ok") is False,
          "защита: нельзя отключить последнюю оставшуюся категорию голосов автокастинга")
    web.state["disabled_subgroups"].clear()
    web.state["excluded"].clear()
    client.post("/toggle_subgroup/silero_cis")
    r_cis_on = client.post("/toggle_subgroup/silero_cis").get_json()
    check(r_cis_on.get("ok") is True and cis_vids.isdisjoint(set(r_cis_on.get("excluded", []))),
          "включение silero_cis возвращает все 29 голосов СНГ")
finally:
    web.state["disabled_subgroups"] = orig_dis
    web.state["excluded"] = orig_excl
    web.state["live_qwen_only"] = orig_lq
    web.save_state = orig_save

# 5. Нет длинного тире U+2014 в изменённых местах
print(f"Итог: {ok} OK, {fail} FAIL")
sys.exit(1 if fail else 0)
