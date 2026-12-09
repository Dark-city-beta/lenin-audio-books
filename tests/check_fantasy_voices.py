"""Голоса существ ESpeech по настоящим записям (фэнтези): venv/bin/python3 tests/check_fantasy_voices.py
Без ноутбука и моделей: каталог, образцы, автораздача, режим Silero (запасной голос), передача образца в ESpeech,
ключ кэша, раздел в вебе."""
import base64
import contextlib
import io
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import soundfile as sf
import torch

import config
from src.casting import voice_pool

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


REF = {v: i for v, i in config.VOICE_CATALOG.items() if i.get("ref_wav")}

# 1. Каталог: группа, образец 5-11,5 с (F5 обрезает длиннее 12 с), текст, запасной голос Silero, только вручную
check(config.voices_in_group("fantasy") == ["grt_makari", "grt_sluga"],
      f"раздел «Фэнтези/Фантастика»: {config.voices_in_group('fantasy')}")
for vid, info in REF.items():
    ok_file = os.path.exists(info["ref_wav"])
    dur = sf.info(info["ref_wav"]).duration if ok_file else 0
    fb = config.VOICE_CATALOG.get(info.get("fallback"), {})
    check(ok_file and 5 <= dur <= 11.5, f"{vid}: образец есть, {dur:.1f} с")
    check(len(info.get("ref_text", "").split()) >= 8, f"{vid}: текст образца")
    check(info["group"] in config.VOICE_GROUPS and info["engine"] == "espeech_ref", f"{vid}: группа {info['group']}")
    check(fb.get("engine") in config.SILERO_MODEL_FILES, f"{vid}: запасной голос Silero {info.get('fallback')}")
    check(info["auto_cast"] is False, f"{vid}: только вручную")

# 2. Автораздача не отдаёт голоса существ, даже если все обычные голоса отключены
ordinary = [v for v, i in config.VOICE_CATALOG.items() if i.get("auto_cast", True)]
for excl in ([], ordinary):
    pool = voice_pool("male", "eugene", excl)
    check(not set(pool) & set(REF), f"автораздача без голосов существ (отключено обычных: {len(excl)})")

# 3. Движок без моделей: режим Silero, передача образца в ESpeech, ключ кэша
from src.tts_engine import TTSEngine, save_voice_sample

tmp = tempfile.mkdtemp(prefix="lb_fantasy_")
try:
    eng = TTSEngine.__new__(TTSEngine)
    eng.sample_rate, eng.synth, eng.cache_dir = 48000, "silero", tmp
    eng._fallback_noted, eng._ref_tags, eng._espeech_voices, eng._espeech_server_voices = set(), {}, set(), {}
    eng.voice_tempo = lambda v: {}
    eng._get_accentor = lambda: (lambda t, **k: t)
    said = []
    eng._synthesize = lambda text, voice, **k: said.append(voice) or torch.zeros(4800)
    with contextlib.redirect_stdout(io.StringIO()):
        _, used, _ = eng.render_line("Слушаюсь, хозяин.", "grt_makari")
    check(used == "ru_igor" and said == ["ru_igor"], f"режим Silero: гретчин звучит запасным голосом ({used})")
    check(eng.silero_voice("ru_roman") == "ru_roman", "обычный голос в режиме Silero без замены")

    sent = []
    eng._espeech_request = lambda method, path, body=None, timeout=0: sent.append((path, body)) or (200, b"{}", {})
    with contextlib.redirect_stdout(io.StringIO()):
        eng._espeech_voice("grt_sluga")
    info = config.VOICE_CATALOG["grt_sluga"]
    body = sent[0][1] if sent else {}
    check(sent and sent[0][0] == "/voice" and body["name"] == "grt_sluga", "образец уходит на ноутбук под своим именем")
    check(body.get("text") == info["ref_text"], "с точным текстом записи, а не эталонной фразой")
    check(body.get("wav_b64") and base64.b64decode(body["wav_b64"]) == open(info["ref_wav"], "rb").read(),
          "сама запись, без Silero")
    with contextlib.redirect_stdout(io.StringIO()):
        eng._espeech_voice("grt_sluga")
    check(len(sent) == 1, "повторно образец не передаётся")

    eng.synth = "espeech"
    k_ref = eng._cache_key("grt_sluga", "Да, хозяин.")
    eng._ref_tags["grt_sluga"] = "@другой"
    check(k_ref != eng._cache_key("grt_sluga", "Да, хозяин."), "новый образец = новые реплики в кэше ESpeech")
    check(eng._ref_tag("ru_roman") == "", "у обычных голосов ключ кэша ESpeech прежний")

    # сэмпл голоса существа озвучивается ESpeech даже из движка Silero
    eng.synth = "silero"
    got = []
    eng._synthesize_espeech = lambda text, voice: got.append((voice, text)) or torch.zeros(48000)
    save_voice_sample(eng, "grt_makari", os.path.join(tmp, "s.mp3"))
    check(got and got[0][0] == "grt_makari" and "Хозяин" in got[0][1], "сэмпл гретчина через ESpeech, свой текст")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# 4. Веб: отдельный раздел, голоса в списках ролей, вместо галочки «только вручную»
import web

html = web.app.test_client().get("/").get_data(as_text=True)
check("Фэнтези/Фантастика" in html, "в вебе есть раздел «Фэнтези/Фантастика»")
check('id="voice-grt_makari"' in html and 'id="voice-grt_sluga"' in html and 'value="grt_sluga"' in html,
      "гретчины в каталоге веба")
check(html.count("voice-toggle manual") == len(REF), "у голосов существ нет галочки автораздачи")

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
