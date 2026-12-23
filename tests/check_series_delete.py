"""Проверка удаления конфигов серий (изолированно в tmp): venv/bin/python3 tests/check_series_delete.py"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import series as series_db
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


# 1. Проверка HTML главной страницы (с реальными сериями, без модификации)
client = web.app.test_client()
resp = client.get("/")
html = resp.get_data(as_text=True)
check(resp.status_code == 200, f"GET / -> {resp.status_code}")
for needle in ("seriesManage", "seriesManageList", "deleteSeriesItem", "Сохранённые серии"):
    check(needle in html, f"в HTML есть '{needle}'")

# 2. Изолированная проверка удаления во временной директории
tmp = tempfile.mkdtemp(prefix="lb_series_del_")
orig_dir = series_db.SERIES_DIR
orig_series = web.state.get("series", "")
orig_file = web.state.get("file")
orig_save = web.save_state
try:
    web.save_state = lambda: None
    series_db.SERIES_DIR = tmp
    s_name = "Тестовый Сет"
    s_slug = series_db.slug(s_name)
    json_p = os.path.join(tmp, s_slug + ".json")
    stress_p = os.path.join(tmp, s_slug + ".stress.txt")
    lock_p = os.path.join(tmp, s_slug + ".json.lock")
    with open(json_p, "w", encoding="utf-8") as f:
        json.dump({"name": s_name, "characters": {"Герой": {"voice": "eugene"}}, "books": ["book1.fb2"]}, f, ensure_ascii=False)
    with open(stress_p, "w", encoding="utf-8") as f:
        f.write("тест = т+ест\n")
    with open(lock_p, "w", encoding="utf-8") as f:
        f.write("")

    lst = series_db.list_series()
    check(len(lst) == 1 and lst[0]["slug"] == s_slug and lst[0]["has_stress"] is True,
          f"list_series() видит тестовую серию: {lst}")

    # Не трогаем state['file'], чтобы не перезаписывать _meta.json реальной книги
    web.state["file"] = None
    web.state["series"] = s_name

    r_empty = client.post("/delete_series", json={})
    check(r_empty.get_json().get("ok") is False, "пустой запрос отклоняется")

    r_trav = client.post("/delete_series", json={"slug": "../etc/passwd"})
    check(r_trav.get_json().get("ok") is False, "path traversal отклоняется")

    r_del = client.post("/delete_series", json={"series": s_name, "slug": s_slug, "delete_stress": True})
    data = r_del.get_json()
    check(r_del.status_code == 200 and data.get("ok") is True, f"POST /delete_series -> {data}")
    check(not os.path.exists(json_p) and not os.path.exists(stress_p) and not os.path.exists(lock_p),
          "удалены .json, .stress.txt и .json.lock")
    check(data.get("cleared_current") is True and web.state.get("series") == "",
          "активная выбранная серия в state очищена")
    check(data.get("series_all") == [], "список серий после удаления пуст")

    r_again = client.post("/delete_series", json={"slug": s_slug})
    check(r_again.get_json().get("ok") is False, "повторное удаление возвращает ok=False")
finally:
    series_db.SERIES_DIR = orig_dir
    web.state["series"] = orig_series
    web.state["file"] = orig_file
    web.save_state = orig_save
    shutil.rmtree(tmp, ignore_errors=True)

print(f"Итог: {ok} OK, {fail} FAIL")
sys.exit(1 if fail else 0)
