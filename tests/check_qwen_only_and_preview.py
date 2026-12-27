"""Проверка: отказ от Silero в Qwen-кастинге, сохранение synth=espeech и живое превью реплики."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import web
import worker
from src import casting, espeech_link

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


# 1. synth сохраняется в PERSISTED и по умолчанию равен espeech
check("synth" in web.PERSISTED, "web.PERSISTED содержит synth")

# 2. worker.build_cmd передаёт --synth espeech и при analyze, и при synth
cmd_a = worker.build_cmd({
    "kind": "analyze",
    "book": "input/test.fb2",
    "params": {"narrator": "wtc_narrator", "synth": "espeech", "analysis_mode": "hybrid"},
})
check("--synth" in cmd_a and "espeech" in cmd_a and "--review" in cmd_a,
      f"worker.build_cmd(analyze) передаёт --synth espeech: {cmd_a}")

cmd_s = worker.build_cmd({
    "kind": "synth",
    "book": "input/test.fb2",
    "params": {"narrator": "wtc_narrator", "synth": "espeech", "format": "mp3"},
})
check("--synth" in cmd_s and "espeech" in cmd_s,
      "worker.build_cmd(synth) передаёт --synth espeech")

# 3. В режиме prefer_qwen=True кастинг НЕ назначает Silero/СНГ даже если они не выключены
script = [
    {"type": "dialogue", "speaker": "Азек Ариман", "gender": "male", "text": "Брат, пора идти."},
    {"type": "dialogue", "speaker": "Астинь Эшколь", "gender": "female", "text": "Я вижу свет."},
    {"type": "dialogue", "speaker": "Нико Ашкали", "gender": "female", "text": "Осторожно, там враги!"},
    {"type": "dialogue", "speaker": "Фозис Т'Кар", "gender": "male", "text": "Щиты подняты."},
    {"type": "dialogue", "speaker": "Магнус Красный", "gender": "male", "text": "Знание - это сила."},
]
mp_qwen = casting.cast_voices(
    [dict(x) for x in script],
    narrator_voice="wtc_narrator",
    excluded_voices=[],
    disabled_subgroups=[],
    prefer_qwen=True,
    universe="warhammer40k",
    verbose=False,
)
for spk, vid in mp_qwen.items():
    eng = config.VOICE_CATALOG[vid]["engine"]
    sg = config.VOICE_CATALOG[vid]["subgroup"]
    check(eng not in ("silero", "silero_cis") and sg not in ("silero", "silero_cis"),
          f"prefer_qwen=True: {spk} получил живой голос {vid} ({eng}/{sg}), не Silero")
check(mp_qwen["Магнус Красный"] == "wh40k_magnus",
      f"Магнус Красный получил канон wh40k_magnus ({mp_qwen['Магнус Красный']})")

# 4. В web.py: /preview_character_voice для Qwen-голоса НЕ подменяется на Silero даже при state['synth']='silero'
orig_save = web.save_state
orig_synth = web.state.get("synth")
orig_script = web.state.get("script")
orig_dis = set(web.state.get("disabled_subgroups") or set())
orig_excl = set(web.state.get("excluded") or set())
orig_online = espeech_link.online
orig_engines = dict(web._preview_engines)

tmp_wav = None
try:
    web.save_state = lambda: None
    web.state["script"] = [
        {"type": "dialogue", "speaker": "Магнус", "voice": "wh40k_magnus", "text": "Мы идём вперёд ради Просперо."}
    ]
    client = web.app.test_client()

    # 4a. Если ноутбук оффлайн: быстрый отказ с понятным текстом, без подмены на Silero
    web.state["synth"] = "silero"
    espeech_link.online = lambda: False
    r_off = client.post("/preview_character_voice", json={"character": "Магнус", "voice": "wh40k_magnus"}).get_json()
    check(r_off.get("ok") is False and "Silero" in (r_off.get("error") or ""),
          f"оффлайн ноутбук -> отказ без подмены на Silero: {r_off.get('error')}")

    # 4b. Если ноутбук онлайн: используется движок espeech/Qwen, НЕ silero (даже при state['synth']=='silero')
    espeech_link.online = lambda: True
    fd, tmp_wav = tempfile.mkstemp(prefix="test_qwen_prev_", suffix=".wav", dir=config.CACHE_DIR)
    os.close(fd)
    with open(tmp_wav, "wb") as f:
        f.write(b"RIFF" + b"\x00" * 1024)

    class _FakeQwenEngine:
        def __init__(self):
            self.last_engine = ""
            self.calls = []
        def render_line(self, text, voice):
            self.calls.append((text, voice))
            self.last_engine = "qwen"
            return tmp_wav, voice, False

    fake = _FakeQwenEngine()
    web._preview_engines["espeech"] = fake
    r_on = client.post("/preview_character_voice", json={"character": "Магнус", "voice": "wh40k_magnus"}).get_json()
    check(r_on.get("ok") is True and r_on.get("synth") == "espeech" and r_on.get("voice") == "wh40k_magnus"
          and r_on.get("engine_label") == "Qwen" and not r_on.get("fallback_note"),
          f"онлайн ноутбук -> живое превью Qwen без подмены Silero: {r_on}")
    check(len(fake.calls) == 1 and fake.calls[0][1] == "wh40k_magnus",
          f"вызван render_line для wh40k_magnus: {fake.calls}")

    # 4c. _start_analysis пробрасывает synth в jobs.enqueue
    captured = {}
    orig_enqueue = web.jobs.enqueue
    try:
        def _cap_enqueue(kind, source, book, params, **kw):
            captured["kind"] = kind
            captured["params"] = dict(params)
            return 999999
        web.jobs.enqueue = _cap_enqueue
        web.state["synth"] = "espeech"
        web._start_analysis("input/dummy.fb2")
        check(captured.get("kind") == "analyze" and captured.get("params", {}).get("synth") == "espeech",
              f"_start_analysis передаёт synth=espeech в очередь: {captured}")
    finally:
        web.jobs.enqueue = orig_enqueue
finally:
    espeech_link.online = orig_online
    web._preview_engines.clear()
    web._preview_engines.update(orig_engines)
    web.state["synth"] = orig_synth
    web.state["script"] = orig_script
    web.state["disabled_subgroups"] = orig_dis
    web.state["excluded"] = orig_excl
    web.state["is_analyzing"] = False
    web.state["analysis_job"] = None
    web.save_state = orig_save
    if tmp_wav and os.path.exists(tmp_wav):
        try:
            os.remove(tmp_wav)
        except OSError:
            pass


# 5. Серия со старым Silero-голосом и неканоничным примархом корректно обновляется
import shutil
from src import series as series_db

s_fixed_script = [
    {"type": "dialogue", "speaker": "Азек Ариман", "gender": "male", "text": "Вперёд, братья."},
    {"type": "dialogue", "speaker": "Магнус", "gender": "male", "text": "Просперо выстоит."},
    {"type": "dialogue", "speaker": "Форрикс", "gender": "male", "text": "Приказ принят."},
]
mp_ser = casting.cast_voices(
    s_fixed_script,
    narrator_voice="wtc_narrator",
    fixed={"Азек Ариман": "eugene", "Магнус": "wtc_foltest", "Форрикс": "usr_rs001_brutal"},
    prefer_qwen=True,
    universe="warhammer40k",
    verbose=False,
)
check(config.VOICE_CATALOG[mp_ser["Азек Ариман"]]["subgroup"] not in ("silero", "silero_cis"),
      f"series fixed Silero отброшен в режиме Qwen: {mp_ser['Азек Ариман']}")
check(mp_ser["Магнус"] == "wh40k_magnus",
      f"канон WH40k перекрыл старый голос серии для Магнуса: {mp_ser['Магнус']}")
check(mp_ser["Форрикс"] == "usr_rs001_brutal",
      f"валидный Qwen-голос серии сохранён для Форрикса: {mp_ser['Форрикс']}")

tmp_sdir = tempfile.mkdtemp(prefix="lenin_series_chk_")
orig_sdir = series_db.SERIES_DIR
try:
    series_db.SERIES_DIR = tmp_sdir
    seed = {
        "name": "Тест Серия",
        "characters": {
            "Азек Ариман": {"gender": "male", "aliases": [], "voice": "eugene", "lines": 5, "books": ["b1.fb2"]},
            "Старый Герой": {"gender": "male", "aliases": [], "voice": "deleted_voice_xyz", "lines": 3, "books": ["b1.fb2"]},
            "Магнус": {"gender": "male", "aliases": [], "voice": "wtc_foltest", "lines": 5, "books": ["b1.fb2"]},
        },
        "books": ["b1.fb2"],
    }
    series_db._save("Тест Серия", seed)
    upd_script = [
        {"type": "dialogue", "speaker": "Азек Ариман", "gender": "male", "voice": "usr_rs007_bariton", "text": "Привет."},
        {"type": "dialogue", "speaker": "Старый Герой", "gender": "male", "voice": "usr_rs010_solidnyy", "text": "Я здесь."},
        {"type": "dialogue", "speaker": "Магнус", "gender": "male", "voice": "wh40k_magnus", "cast_reason": "канон вселенной (warhammer40k)", "text": "Слушай."},
    ]
    series_db.update("Тест Серия", "b2.fb2", upd_script)
    after = series_db.load("Тест Серия")["characters"]
    check(after["Азек Ариман"]["voice"] == "usr_rs007_bariton", "series.update обновил Silero -> Qwen")
    check(after["Старый Герой"]["voice"] == "usr_rs010_solidnyy", "series.update заменил удалённый голос")
    check(after["Магнус"]["voice"] == "wh40k_magnus", "series.update обновил голос на каноничный")
finally:
    series_db.SERIES_DIR = orig_sdir
    shutil.rmtree(tmp_sdir, ignore_errors=True)

# 6. Инвалидация кэша превью при изменении пользовательского голоса
class _DummyEng:
    def __init__(self):
        self._ref_tags = {"v_test": "tag1"}
        self._ref_f0s = {"v_test": 120.0}
        self._espeech_voices = {"v_test"}

d_eng = _DummyEng()
orig_pe = dict(web._preview_engines)
try:
    web._preview_engines["espeech"] = d_eng
    web._invalidate_preview_voice("v_test")
    check("v_test" not in d_eng._ref_tags and "v_test" not in d_eng._ref_f0s and "v_test" not in d_eng._espeech_voices,
          "_invalidate_preview_voice очищает кэш движка превью")
finally:
    web._preview_engines.clear()
    web._preview_engines.update(orig_pe)

# 7. Целостность каталога: у всех голосов есть сэмпл .mp3 и валидные ref_wav
missing_smp = [v for v in config.VOICE_CATALOG if not os.path.exists(os.path.join(config.VOICE_SAMPLES_DIR, f"{v}.mp3"))]
check(not missing_smp, f"у всех {len(config.VOICE_CATALOG)} голосов есть mp3-сэмплы (отсутствуют: {missing_smp})")

# 8. Режим «Только живые (Qwen)»: подсветка кнопки и блокировка Silero
orig_save2 = web.save_state
orig_lq = web.state.get("live_qwen_only")
orig_dis2 = set(web.state.get("disabled_subgroups") or set())
orig_exc2 = set(web.state.get("excluded") or set())
orig_nar2 = web.state.get("narrator")
try:
    web.save_state = lambda: None
    web.state["live_qwen_only"] = False
    web.state["disabled_subgroups"] = set()
    web.state["excluded"] = set()
    cl = web.app.test_client()

    r_on = cl.post("/voice_preset/live_qwen", json={"toggle": True}).get_json()
    check(r_on.get("ok") is True and r_on.get("live_qwen_only") is True,
          "включение live_qwen активирует блокировку Silero")
    html_on = cl.get("/").get_data(as_text=True)
    check("preset-live-active" in html_on and "Только живые (Qwen): ВКЛ" in html_on and "cat-locked" in html_on,
          "кнопка горит (.preset-live-active) и категории Silero помечены cat-locked")

    check(cl.post("/toggle_subgroup/silero").get_json().get("ok") is False,
          "блокировка: нельзя включить категорию silero при активном live_qwen")
    check(cl.post("/toggle_subgroup/silero_cis").get_json().get("ok") is False,
          "блокировка: нельзя включить категорию silero_cis при активном live_qwen")
    check(cl.post("/toggle/eugene").get_json().get("ok") is False,
          "блокировка: нельзя включить голос eugene при активном live_qwen")
    check(cl.post("/narrator/ru_alexandr").get_json().get("ok") is False,
          "блокировка: нельзя поставить Silero-рассказчика при активном live_qwen")
    check(cl.post("/update_character_voice", json={"character": "Магнус", "voice": "eugene"}).get_json().get("ok") is False,
          "блокировка: нельзя назначить персонажу голос Silero при активном live_qwen")

    # Повторное нажатие с toggle=True снимает блокировку
    r_off = cl.post("/voice_preset/live_qwen", json={"toggle": True}).get_json()
    check(r_off.get("ok") is True and r_off.get("live_qwen_only") is False,
          "повторное нажатие кнопки снимает блокировку Silero")
    check(cl.post("/toggle_subgroup/silero").get_json().get("ok") is True,
          "после снятия блокировки категорию silero можно включить снова")
finally:
    web.state["live_qwen_only"] = orig_lq
    web.state["disabled_subgroups"] = orig_dis2
    web.state["excluded"] = orig_exc2
    web.state["narrator"] = orig_nar2
    web.save_state = orig_save2

# 9. Регрессия: /preview_audio/<hash>.espeech.wav отдаёт HTTP 200 (не 404!)
tmp_es = os.path.join(config.CACHE_DIR, "deadbeef12345678.espeech.wav")
try:
    with open(tmp_es, "wb") as f:
        f.write(b"RIFF" + b"\x00" * 1024)
    r_es = web.app.test_client().get("/preview_audio/deadbeef12345678.espeech.wav")
    check(r_es.status_code == 200 and len(r_es.data) > 100,
          f"GET /preview_audio/deadbeef12345678.espeech.wav -> {r_es.status_code} ({len(r_es.data)} bytes)")
finally:
    if os.path.exists(tmp_es):
        os.remove(tmp_es)

print(f"Итог (расширенный): {ok} OK, {fail} FAIL")
if fail:
    sys.exit(1)
