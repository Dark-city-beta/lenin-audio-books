"""Проверка пользовательских джинглов (изолированно в tmp): venv/bin/python3 tests/check_jingles.py"""
import io
import os
import shutil
import subprocess
import sys
import tempfile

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


tmp = tempfile.mkdtemp(prefix="lb_jingles_")
orig_file = config.CUSTOM_JINGLES_FILE
orig_dir = config.CUSTOM_JINGLES_DIR
orig_save = web.save_state
orig_style = web.state.get("jingle_style", "none")
try:
    config.CUSTOM_JINGLES_FILE = os.path.join(tmp, "custom_jingles.json")
    config.CUSTOM_JINGLES_DIR = os.path.join(tmp, "jingles")
    os.makedirs(config.CUSTOM_JINGLES_DIR, exist_ok=True)
    config._CUSTOM_JINGLES_CACHE.update(path=None, mtime=None)
    web.save_state = lambda: None

    # Генерируем короткий тестовый WAV (1.5 с)
    sample_wav = os.path.join(tmp, "src.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
         "-ac", "1", "-ar", "48000", sample_wav],
        check=True,
    )
    wav_bytes = open(sample_wav, "rb").read()

    client = web.app.test_client()

    # 1. Загрузка
    r_up = client.post("/upload_jingle", data={
        "name": "Боевой горн",
        "desc": "Тестовая отбивка",
        "file": (io.BytesIO(wav_bytes), "horn.wav"),
    }, content_type="multipart/form-data")
    du = r_up.get_json()
    check(r_up.status_code == 200 and du.get("ok") is True, f"POST /upload_jingle -> {du.get('id')}")
    jid = du["id"]
    check(jid in config.JINGLE_STYLES and config.JINGLE_STYLES[jid].get("custom") is True, "джингл появился в JINGLE_STYLES")
    check(os.path.exists(config.jingle_wav_path(jid)), "WAV сохранён в CUSTOM_JINGLES_DIR")

    # 2. Прослушка
    r_smp = client.get(f"/sample_jingle/{jid}")
    check(r_smp.status_code == 200 and len(r_smp.data) > 1000, f"GET /sample_jingle/{jid} -> {len(r_smp.data)} bytes")

    # 3. Выбор
    r_sel = client.post("/set_jingle", json={"jingle": jid}).get_json()
    check(r_sel.get("ok") is True and web.state["jingle_style"] == jid, "POST /set_jingle выбирает свой джингл")

    # 4. Переименование + защита встроенного
    r_ren = client.post("/rename_jingle", json={"id": jid, "name": "Громкий горн"}).get_json()
    check(r_ren.get("ok") is True and config.JINGLE_STYLES[jid]["name"] == "Громкий горн", "POST /rename_jingle работает")
    r_ren_bi = client.post("/rename_jingle", json={"id": "classic", "name": "Хак"}).get_json()
    check(r_ren_bi.get("ok") is False, "встроенный джингл classic защищён от переименования")

    # 5. HTML проверка
    html = client.get("/").get_data(as_text=True)
    for needle in ("jingleList", "newJingleName", "newJingleFile", "uploadJingle", "renameJingle", "deleteJingle", "Громкий горн"):
        check(needle in html, f"в HTML есть '{needle}'")

    # 6. Удаление + защита встроенного + сброс активного на none
    r_del_bi = client.post("/delete_jingle", json={"id": "classic"}).get_json()
    check(r_del_bi.get("ok") is False, "встроенный джингл classic защищён от удаления")

    r_del = client.post("/delete_jingle", json={"id": jid}).get_json()
    check(r_del.get("ok") is True and r_del.get("reset_to_none") is True, "POST /delete_jingle удаляет и сбрасывает на none")
    check(jid not in config.JINGLE_STYLES, "удалённый джингл исчез из JINGLE_STYLES")
    check(web.state["jingle_style"] == "none", "активный jingle_style сброшен на none")
    check(not os.path.exists(os.path.join(config.CUSTOM_JINGLES_DIR, f"jingle_{jid}.wav")), "WAV файл удалён")
finally:
    config.CUSTOM_JINGLES_FILE = orig_file
    config.CUSTOM_JINGLES_DIR = orig_dir
    config._CUSTOM_JINGLES_CACHE.update(path=None, mtime=None)
    config.load_custom_jingles(force=True)
    web.state["jingle_style"] = orig_style
    web.save_state = orig_save
    shutil.rmtree(tmp, ignore_errors=True)

print(f"Итог: {ok} OK, {fail} FAIL")
sys.exit(1 if fail else 0)
