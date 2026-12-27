"""Проверка Этапа 3 (Студия голосов + динамические пользовательские голоса): venv/bin/python3 tests/check_stage3.py"""
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import voice_studio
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


# 1. Метрики качества клипа (чистый vs шумный)
sr = 16000
t = np.linspace(0, 6.0, int(sr * 6.0), endpoint=False, dtype=np.float32)
clean = (0.4 * np.sin(2 * np.pi * 120.0 * t)) * (np.sin(2 * np.pi * 2.0 * t) > 0).astype(np.float32)
noisy = clean + np.random.default_rng(0).normal(0, 0.12, clean.shape).astype(np.float32)
mc = voice_studio.analyze_clip_metrics(clean, sr)
mn = voice_studio.analyze_clip_metrics(noisy, sr)
check(mc["noise_floor_db"] < mn["noise_floor_db"], f"чистый ({mc['noise_floor_db']} дБ) тише шумного ({mn['noise_floor_db']} дБ)")
check(100 <= mc["f0_hz"] <= 145 and mc["gender"] == "male", f"F0 чистого сигнала ~120 Гц (получено {mc['f0_hz']})")

# 2. Склейка сегментов в кандидаты 5-11.5 с
segs = [
    {"start": 0.0, "end": 2.4, "text": "Раз два три."},
    {"start": 2.7, "end": 6.2, "text": "Четыре пять шесть семь."},
    {"start": 10.0, "end": 11.2, "text": "Короткий."},
]
cands = voice_studio.build_candidates(segs, min_dur=5.0, max_dur=11.5)
check(len(cands) == 1 and 5.0 <= cands[0]["dur"] <= 11.5, f"build_candidates -> {cands}")

# 3. Изолированный тест реестра пользовательских голосов и роутов /voice_studio
tmp = tempfile.mkdtemp(prefix="lb_stage3_")
orig_custom_file = config.CUSTOM_VOICES_FILE
orig_v3_dir = config.VOICES_V3_DIR
orig_roles_file = config.VOICE_ROLES_FILE
orig_studio_dir = config.VOICE_STUDIO_DIR
orig_ref_dir = config.VOICES_REF_DIR
orig_smp_dir = config.VOICE_SAMPLES_DIR
orig_save = web.save_state
try:
    config.CUSTOM_VOICES_FILE = os.path.join(tmp, "custom_voices.json")
    config.VOICES_V3_DIR = os.path.join(tmp, "voices_v3")
    config.VOICE_ROLES_FILE = os.path.join(tmp, "voice_roles.json")
    config.VOICE_STUDIO_DIR = os.path.join(tmp, "studio")
    config.VOICES_REF_DIR = os.path.join(tmp, "refs")
    config.VOICE_SAMPLES_DIR = os.path.join(tmp, "samples")
    os.makedirs(config.VOICE_STUDIO_DIR, exist_ok=True)
    os.makedirs(config.VOICES_REF_DIR, exist_ok=True)
    os.makedirs(config.VOICE_SAMPLES_DIR, exist_ok=True)
    config._CUSTOM_VOICES_CACHE.update(path=None, mtime=None)
    config._VOICE_ROLES_CACHE.update(path=None, mtime=None, data={})
    web.save_state = lambda: None

    client = web.app.test_client()

    # Защита от удаления встроенного голоса
    r_bi = config.delete_custom_voice("eugene")
    check(r_bi.get("ok") is False, "встроенный голос eugene защищён от удаления")

    # Регистрация/удаление пользовательского голоса + появление в GET /
    reg = config.register_custom_voice({
        "id": "usr_test_voice",
        "name": "Тестовый Диктор",
        "gender": "male",
        "f0": 118,
        "subgroup": "custom",
        "engine_mode": "espeech",
        "ref_wav": "custom_usr_test_voice.wav",
        "ref_text": "Это тестовый образец голоса для проверки студии.",
        "roles": ["human", "warrior"],
    })
    check("usr_test_voice" in config.VOICE_CATALOG and config.VOICE_CATALOG["usr_test_voice"].get("custom") is True,
          f"голос зарегистрирован в VOICE_CATALOG: {reg['id']}")
    r_home = client.get("/")
    check(r_home.status_code == 200 and "usr_test_voice" in r_home.get_data(as_text=True),
          "пользовательский голос появился в HTML главной страницы")
    check("Студия голосов" in r_home.get_data(as_text=True), "на главной странице есть ссылка на Студию голосов")

    # UI /voice_studio
    r_vs = client.get("/voice_studio")
    vs_html = r_vs.get_data(as_text=True)
    check(r_vs.status_code == 200, f"GET /voice_studio -> {r_vs.status_code}")
    for needle in ("Студия голосов", "browseServer", "testClone", "addVoiceToComplex", "Тестовый Диктор"):
        check(needle in vs_html, f"в /voice_studio есть '{needle}'")

    # Браузер файлов
    r_br = client.get("/voice_studio/browse?path=/mnt/city17").get_json()
    check(r_br.get("ok") is True and isinstance(r_br.get("dirs"), list), "browse /mnt/city17 работает")
    r_bad = client.get("/voice_studio/browse?path=/etc").get_json()
    check(r_bad.get("ok") is False, "browse /etc отклонён")

    # Добавление голоса из реального короткого WAV-клипа сессии
    sid = "st_20261223_000000_abcd"
    clips_dir = os.path.join(config.VOICE_STUDIO_DIR, sid, "clips")
    os.makedirs(clips_dir, exist_ok=True)
    clip_wav = os.path.join(clips_dir, "cand_001.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=130:duration=2",
         "-ac", "1", "-ar", "48000", clip_wav],
        check=True,
    )
    r_add = client.post("/voice_studio/add_voice", json={
        "session_id": sid,
        "clip_id": "cand_001",
        "id": "usr_studio_ok",
        "name": "Студийный Тест",
        "gender": "male",
        "f0": 130,
        "subgroup": "custom",
        "engine_mode": "qwen",
        "ref_text": "Это проверочная фраза из студии.",
        "roles": ["ork"],
    }).get_json()
    check(r_add.get("ok") is True and "usr_studio_ok" in config.VOICE_CATALOG, f"POST /voice_studio/add_voice -> {r_add.get('ok')}")
    check(os.path.exists(os.path.join(config.VOICES_REF_DIR, "custom_usr_studio_ok.wav")), "создан custom_usr_studio_ok.wav")
    check(os.path.exists(os.path.join(config.VOICE_SAMPLES_DIR, "usr_studio_ok.mp3")), "создан сэмпл usr_studio_ok.mp3")

    r_del = client.post("/voice_studio/delete_voice", json={"voice_id": "usr_studio_ok"}).get_json()
    check(r_del.get("ok") is True and "usr_studio_ok" not in config.VOICE_CATALOG, "POST /voice_studio/delete_voice удалил голос")
    check(not os.path.exists(os.path.join(config.VOICES_REF_DIR, "custom_usr_studio_ok.wav")), "удалён custom_usr_studio_ok.wav")
    check(not os.path.exists(os.path.join(config.VOICE_SAMPLES_DIR, "usr_studio_ok.mp3")), "удалён сэмпл usr_studio_ok.mp3")

    # 7. Защита от случайной перезаписи пользовательского голоса
    r_add2 = client.post("/voice_studio/add_voice", json={
        "session_id": sid, "clip_id": "cand_001", "id": "usr_studio_dup",
        "name": "Дубль Тест", "gender": "male", "f0": 130, "subgroup": "custom",
        "engine_mode": "espeech", "ref_text": "Тестовая фраза.",
    }).get_json()
    check(r_add2.get("ok") is True, "первое добавление usr_studio_dup ok")
    r_add2_again = client.post("/voice_studio/add_voice", json={
        "session_id": sid, "clip_id": "cand_001", "id": "usr_studio_dup",
        "name": "Дубль Тест", "gender": "male", "f0": 130, "subgroup": "custom",
        "engine_mode": "espeech", "ref_text": "Тестовая фраза.",
    }).get_json()
    check(r_add2_again.get("ok") is False, "повторное добавление с тем же ID отклоняется")

    # 8. Удаление голоса, выбранного рассказчиком -> откат на DEFAULT_NARRATOR_VOICE
    orig_narr = web.state.get("narrator")
    web.state["narrator"] = "usr_studio_dup"
    client.post("/voice_studio/delete_voice", json={"voice_id": "usr_studio_dup"})
    expected_def = web._default_live_narrator() if web._is_silero_locked() else config.DEFAULT_NARRATOR_VOICE
    check(web.state["narrator"] == expected_def, f"удаление рассказчика откатывает на default ({expected_def})")
    web.state["narrator"] = orig_narr

    # 9. Осиротевшая running-сессия -> interrupted; delete_session чистит source/
    sid_o, sdir_o = voice_studio.create_session_dir()
    src_f = os.path.join(sdir_o, "source", "test.wav")
    open(src_f, "wb").write(b"123")
    voice_studio._write_json(os.path.join(sdir_o, "status.json"), {"id": sid_o, "status": "running", "progress": 30, "stage": "ASR"})
    gs = voice_studio.get_session(sid_o)
    check(gs.get("status", {}).get("status") == "interrupted", "осиротевшая running-сессия переведена в interrupted")
    voice_studio.delete_session(sid_o)
    check(not os.path.exists(sdir_o), "delete_session удаляет всю папку вместе с source/")

    # 9b. finish_workbench архивирует голоса со стола (оставляя в комплексе!) и удаляет временные сессии с диска
    sid_wb, sdir_wb = voice_studio.create_session_dir()
    os.makedirs(os.path.join(sdir_wb, "clips"), exist_ok=True)
    open(os.path.join(sdir_wb, "clips", "cand_001.wav"), "wb").write(b"RIFF" + b"0" * 100)
    r_wb = client.post("/voice_studio/finish_workbench", json={})
    d_wb = r_wb.get_json() or {}
    check(r_wb.status_code == 200 and d_wb.get("ok") is True and d_wb.get("sessions_removed", 0) >= 1,
          f"POST /voice_studio/finish_workbench удалил временные сессии ({d_wb})")
    check(not os.path.exists(sdir_wb), "finish_workbench удалил папку временной сессии с диска")
    check("usr_test_voice" in config.VOICE_CATALOG and "usr_test_voice" in voice_studio.get_archived_workbench_ids(),
          "finish_workbench оставил голос в комплексе и убрал со стола в архив")

    # 10. Включение голоса из выключенной категории снимает disabled_subgroups
    orig_dis = set(web.state.get("disabled_subgroups") or set())
    orig_exc = set(web.state.get("excluded") or set())
    web.state["disabled_subgroups"] = set()
    web.state["excluded"] = set()
    client.post("/toggle_subgroup/silero_cis")
    r_tog = client.post("/toggle/ru_alexandr").get_json()
    check(r_tog.get("ok") is True and r_tog.get("subgroup_enabled") is True and "silero_cis" not in web.state["disabled_subgroups"],
          "включение ru_alexandr снимает silero_cis из disabled_subgroups")
    web.state["disabled_subgroups"] = orig_dis
    web.state["excluded"] = orig_exc

    # 11. node --check для всех <script> блоков на / и /voice_studio
    import re as _re
    for url in ("/", "/voice_studio"):
        page_html = client.get(url).get_data(as_text=True)
        for idx, sc in enumerate(_re.findall(r"<script[^>]*>(.*?)</script>", page_html, _re.S)):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
                tf.write(sc)
                tp = tf.name
            r_nd = subprocess.run(["node", "--check", tp], capture_output=True, text=True)
            os.remove(tp)
            check(r_nd.returncode == 0, f"node --check {url} script#{idx}")
finally:
    config.CUSTOM_VOICES_FILE = orig_custom_file
    config.VOICES_V3_DIR = orig_v3_dir
    config.VOICE_ROLES_FILE = orig_roles_file
    config.VOICE_STUDIO_DIR = orig_studio_dir
    config.VOICES_REF_DIR = orig_ref_dir
    config.VOICE_SAMPLES_DIR = orig_smp_dir
    config._CUSTOM_VOICES_CACHE.update(path=None, mtime=None)
    config._VOICE_ROLES_CACHE.update(path=None, mtime=None, data={})
    config.load_custom_voices(force=True)
    web.save_state = orig_save
    shutil.rmtree(tmp, ignore_errors=True)

print(f"Итог: {ok} OK, {fail} FAIL")
sys.exit(1 if fail else 0)
