"""Проверка v0.9.17: прогресс, stall-watchdog, отмена, очистка window_16k.wav, фиксы 0-значений в Студии голосов."""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from src import voice_studio
import web

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [OK] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name}: {detail}")


print("=== 1. _run_cancellable: live on_line, stall watchdog, cancel ===")
sid = "st_20261230_999999_abcd"
with voice_studio._SESSION_LOCK:
    voice_studio._CANCEL_EVENTS[sid] = threading.Event()
try:
    lines = []
    voice_studio._run_cancellable(
        sid,
        [sys.executable, "-u", "-c", "import time; print('PROGRESS 1.0 10.0 2', flush=True); time.sleep(0.1); print('PROGRESS 10.0 10.0 5', flush=True)"],
        timeout=10,
        stall_timeout=5,
        on_line=lines.append,
    )
    check("on_line получил обе строки PROGRESS", len(lines) == 2 and lines[0].startswith("PROGRESS 1.0"), str(lines))

    # Проверка stall_timeout
    stalled = False
    try:
        voice_studio._run_cancellable(
            sid,
            [sys.executable, "-u", "-c", "import time; time.sleep(30)"],
            timeout=20,
            stall_timeout=1.2,
            on_line=lambda _l: None,
        )
    except RuntimeError as e:
        stalled = "завис" in str(e)
    check("stall_timeout убивает зависший процесс", stalled)

    # Проверка отмены через _CANCEL_EVENTS
    cancelled = False
    def _trig():
        time.sleep(0.5)
        with voice_studio._SESSION_LOCK:
            voice_studio._CANCEL_EVENTS[sid].set()
    threading.Thread(target=_trig, daemon=True).start()
    try:
        voice_studio._run_cancellable(
            sid,
            [sys.executable, "-u", "-c", "import time; time.sleep(30)"],
            timeout=20,
            stall_timeout=10,
        )
    except voice_studio._SessionCancelled:
        cancelled = True
    check("cancel_session немедленно прерывает subprocess", cancelled)
finally:
    with voice_studio._SESSION_LOCK:
        voice_studio._CANCEL_EVENTS.pop(sid, None)
        voice_studio._ACTIVE_PROCS.pop(sid, None)

print("=== 2. Проверка фикса 0 or 15 и 0 || 12 + UI /voice_studio ===")
orig_save = web.save_state
orig_dir = config.VOICE_STUDIO_DIR
orig_start = voice_studio.start_parse_job
web.save_state = lambda: None
captured = {}
try:
    with tempfile.TemporaryDirectory() as td:
        config.VOICE_STUDIO_DIR = td
        c = web.app.test_client()
        r = c.get("/voice_studio")
        html = r.get_data(as_text=True)
        check("GET /voice_studio -> 200", r.status_code == 200)
        check("В HTML есть кнопка отмены btnCancelParse", "btnCancelParse" in html)
        check("В HTML есть актуальная config.VERSION", config.VERSION in html)
        check("В JS нет бага || 12 для maxClusters", "|| 12" not in html)

        # Проверка, что max_min=0 и max_clusters=0 доходят как 0, а не 15 / 12
        def fake_start(path, start_min=0.0, max_min=15.0, max_clusters=0, precreated_sid=None):
            captured.update({"path": path, "start_min": start_min, "max_min": max_min, "max_clusters": max_clusters})
            return "st_20261230_000000_0001"
        voice_studio.start_parse_job = fake_start
        resp = c.post("/voice_studio/parse_server_file", json={
            "path": "/mnt/city17/fake.mp3",
            "start_min": 0,
            "max_min": 0,
            "max_clusters": 0,
        })
        d = resp.get_json()
        check("POST parse_server_file ok", d.get("ok") is True, str(d))
        check("max_min=0 (Весь файл) не превратился в 15", captured.get("max_min") == 0.0, str(captured))
        check("max_clusters=0 (Авто все) не превратился в 12", captured.get("max_clusters") == 0, str(captured))
finally:
    web.save_state = orig_save
    config.VOICE_STUDIO_DIR = orig_dir
    voice_studio.start_parse_job = orig_start

print("=== 3. Проверка параметров tools/studio_asr.py ===")
with open("tools/studio_asr.py", encoding="utf-8") as f:
    asr_src = f.read()
check("studio_asr использует beam_size=1", "beam_size=1" in asr_src)
check("studio_asr использует temperature=0.0", "temperature=0.0" in asr_src)
check("studio_asr использует condition_on_previous_text=False", "condition_on_previous_text=False" in asr_src)
check("studio_asr печатает PROGRESS", "PROGRESS " in asr_src)


print("=== 4. Проверка полировки v0.9.18 (preload=none, neutral пол, выбор сэмпла) ===")
with open("src/voice_studio_ui.py", encoding="utf-8") as f:
    ui_src = f.read()
check("Архивные/настольные плееры используют data-preload=none", ui_src.count('data-preload="none" data-src="/sample/{{ vid }}"') == 2)
check("Динамическая карточка поддерживает пол Нейтр", "'Нейтр'" in ui_src and "vc.gender === 'female' ? 'Жен' : 'Нейтр'" in ui_src)
check("Предупреждение при откате Тест Qwen на espeech-fallback", "espeech-fallback" in ui_src or "indexOf('fallback')" in ui_src)
with open("src/voice_studio.py", encoding="utf-8") as f:
    vs_src = f.read()
check("Выбор сэмпла не берёт q3_quiet/q3_angry", "_q3_neutral_" in vs_src)

print(f"\nИТОГ: {passed} OK, {failed} FAIL")
sys.exit(1 if failed else 0)
