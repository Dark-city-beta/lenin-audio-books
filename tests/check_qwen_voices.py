"""Голоса типажей WH40k: Qwen с ударениями и голоса с эффектом (13.12.2026). venv/bin/python3 tests/check_qwen_voices.py
Без ноутбука и моделей: каталог, передача образца, ключ кэша, запасной ESpeech-клон, озвучка по одной,
эффекты src/voice_fx.py, голоса с эффектом в обоих режимах."""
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

import numpy as np
import soundfile as sf
import torch

import config
from src import voice_fx
from src.text_utils import clean_for_tts

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


VC = config.VOICE_CATALOG
QWEN = [v for v, *_ in config._QWEN_VOICES]
FXV = [v for v, *_ in config._FX_VOICES]
SILERO = config.SILERO_MODEL_FILES

# 1. Каталог
check(len(QWEN) == 11 and all(VC[v].get("qwen") == "ru-stress" for v in QWEN),
      f"голосов Qwen 11: 10 типажей и рассказчик живого чтения ({len(QWEN)})")
check(len(FXV) == 4, f"голосов с эффектом 4 ({len(FXV)})")
check(config.QWEN_TAG and not hasattr(config, "QWEN_BATCH"), f"QWEN_TAG {config.QWEN_TAG}, пачек нет")
for v in QWEN:
    i, fb = VC[v], VC.get(VC[v]["fallback"], {})
    check(fb.get("engine") in SILERO and fb.get("gender") == i["gender"],
          f"{v}: запасной голос Silero того же пола ({i['fallback']})")
    check(i["auto_cast"] is False and i["group"] == "fantasy", f"{v}: только вручную, раздел фэнтези")
    check(sf.info(i["ref_wav"]).channels == 1, f"{v}: образец моно")
    if i.get("fx"):
        check(i["fx"] in voice_fx.CHAINS, f"{v}: эффект {i['fx']} есть в src/voice_fx.py")
check(VC["wh_demon"].get("fx") == "demonl1", "демон с эффектом demonl1 (страница «типажи 3»)")
for v in FXV:
    i, base = VC[v], VC.get(VC[v]["fx_base"], {})
    check(base.get("engine") in SILERO and i["fx"] in voice_fx.CHAINS and i["fallback"] == i["fx_base"],
          f"{v}: основа {i['fx_base']} (Silero), эффект {i['fx']}")
    check(i["engine"] == "fx" and i["auto_cast"] is False and not i.get("ref_wav"), f"{v}: движок fx, только вручную")

# 2. Эффекты: сигнал, похожий на речь (гармоники 120 Гц, слоги по 4 Гц). numpy, а не torch.sin (см. check_fantasy_voices)
SR = 48000
t = np.arange(SR * 2) / SR
voice = sum(np.sin(2 * np.pi * 120 * k * t) / k for k in range(1, 12)) * (0.5 + 0.5 * np.sin(2 * np.pi * 4 * t)) ** 2
voice = (0.15 * voice / np.abs(voice).max()).astype(np.float32)
for chain in voice_fx.CHAINS:
    y = voice_fx.apply(voice, chain, SR)
    tail = (len(y) - len(voice)) / SR  # отзвук: у псайкера 1,69 с (нарастает перед фразой), у остальных до 0,8 с
    gain = 20 * np.log10(voice_fx.speech_rms(y) / voice_fx.speech_rms(voice.astype(np.float64)))
    check(y.dtype == np.float32 and y.ndim == 1 and np.isfinite(y).all() and np.abs(y).max() <= 1.0,
          f"эффект {chain}: float32 моно без выбросов")
    check(-0.05 <= tail <= 2.0 and abs(gain) < 1.0, f"эффект {chain}: хвост {tail:+.2f} с, громкость речи {gain:+.2f} дБ")
for chain in ("psy3b", "nec3b"):  # без Praat: одинаково при каждом запуске (Praat «Change gender» плавает сам)
    check(np.array_equal(voice_fx.apply(voice, chain, SR), voice_fx.apply(voice, chain, SR)), f"эффект {chain} повторяется точно")
try:
    voice_fx.apply(voice, "psy3b", 24000)
    check(False, "эффект на 24 кГц отвергается")
except ValueError:
    check(True, "эффект на 24 кГц отвергается")


# 3. Движок без моделей и ноутбука
def wav_bytes(sec, sr=SR, amp=0.2):
    tt = np.arange(int(sr * sec)) / sr
    x = (amp * np.sin(2 * np.pi * 150 * tt) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * tt))).astype(np.float32)
    b = io.BytesIO()
    sf.write(b, x, sr, format="WAV", subtype="PCM_16")
    return b.getvalue()


from src.tts_engine import TTSEngine, save_voice_sample

tmp = tempfile.mkdtemp(prefix="lb_qwen_")
config.QWEN_CHECK_TRIES = 0  # синусоида вместо речи: проверка дубля (обрыв, высота) отдельно в check_moods.py
try:
    eng = TTSEngine.__new__(TTSEngine)
    eng.sample_rate, eng.synth, eng.cache_dir = SR, "espeech", tmp
    eng._fallback_noted, eng._ref_tags, eng._espeech_voices, eng._espeech_server_voices = set(), {}, set(), {}
    eng._silero_plan, eng.last_engine, eng.qwen_fallback = {}, "", 0
    eng.voice_tempo = lambda v: {}
    eng._get_accentor = lambda: (lambda text, **k: text.replace("Император", "Импер+атор"))
    sent, engine_hdr = [], {"v": "qwen"}

    def fake(method, path, body=None, timeout=0):
        sent.append((path, body))
        if path == "/voice":
            return 200, b"{}", {}
        if path == "/tts":
            return 200, wav_bytes(1.5), {"X-Engine": engine_hdr["v"]}
        return 404, b"", {}
    eng._espeech_request = fake

    # образец Qwen уходит на ноутбук с признаком qwen, сама запись
    with contextlib.redirect_stdout(io.StringIO()):
        eng._espeech_voice("wh_astartes")
    b = sent[0][1] if sent else {}
    check(b.get("qwen") == "ru-stress" and base64.b64decode(b.get("wav_b64", "")) == open(VC["wh_astartes"]["ref_wav"], "rb").read()
          and b.get("text") == VC["wh_astartes"]["ref_text"], "образец Qwen: запись, её текст и признак qwen")
    with contextlib.redirect_stdout(io.StringIO()):
        eng._espeech_voice("wh_demon")
    bd = sent[-1][1] if len(sent) == 2 else {}
    check(bd.get("name") == "wh_demon" and bd.get("qwen") and "fx" not in bd,
          "эффект демона на ноутбук не уходит (считается на Freeman)")

    # ключ кэша: модель Qwen и поправка темпа входят, у обычных голосов и голосов по записи без Qwen ключ прежний
    k_q, k_o, k_g = (eng._cache_key(v, "Да.") for v in ("wh_astartes", "ru_roman", "grt_sluga"))
    saved = config.QWEN_TAG
    config.QWEN_TAG = "другая модель"
    eng._ref_tags.clear()
    check(eng._cache_key("wh_astartes", "Да.") != k_q and eng._cache_key("ru_roman", "Да.") == k_o
          and eng._cache_key("grt_sluga", "Да.") == k_g, "другая модель Qwen = новые реплики Qwen, остальные прежние")
    config.QWEN_TAG = saved
    config.QWEN_TEMPO["wh_astartes"] = 0.9
    eng._ref_tags.clear()
    check(eng._cache_key("wh_astartes", "Да.") != k_q, "поправка темпа голоса Qwen = новые реплики")
    del config.QWEN_TEMPO["wh_astartes"]
    eng._ref_tags.clear()
    check(eng._cache_key("wh_astartes", "Да.") == k_q, "ключ вернулся к прежнему")

    # реплика: звук Qwen в основной кэш; запасной ESpeech-клон рядом (.espeech.wav), в следующий раз снова Qwen
    with contextlib.redirect_stdout(io.StringIO()):
        p1, used, hit = eng.render_line("Император защищает.", "wh_astartes")
    tts = [bb for pp, bb in sent if pp == "/tts"]
    check(eng.last_engine == "qwen" and p1 == eng._cache_path("wh_astartes", "Император защищает.") and not hit,
          "звук Qwen лёг в основной кэш")
    check(tts and tts[-1]["stressed"] == "Импер+атор защищает." and "seed" not in tts[-1], "разметка ударений та же, что у ESpeech")
    engine_hdr["v"] = "espeech-fallback"
    with contextlib.redirect_stdout(io.StringIO()):
        p2, _, _ = eng.render_line("Сестра, назад!", "wh_sister")
    check(p2.endswith(".espeech.wav") and not os.path.exists(eng._cache_path("wh_sister", "Сестра, назад!"))
          and eng.qwen_fallback == 1, "запасной клон не в основном ключе, счётчик запасных 1")
    engine_hdr["v"] = "qwen"
    with contextlib.redirect_stdout(io.StringIO()):
        p3, _, hit3 = eng.render_line("Сестра, назад!", "wh_sister")
    check(p3 == eng._cache_path("wh_sister", "Сестра, назад!") and not hit3, "при следующем запуске реплика снова идёт в Qwen")
    with contextlib.redirect_stdout(io.StringIO()):
        eng._synthesize_espeech("Сестра, назад!", "wh_sister", attempt=2)
    check([bb for pp, bb in sent if pp == "/tts"][-1].get("seed") == 2, "переозвучка просит у Qwen другое зерно")

    # темп голоса Qwen: только к звуку Qwen (ESpeech-клон уже в темпе рассказчика)
    x = torch.from_numpy(sf.read(io.BytesIO(wav_bytes(2.0)), dtype="float32")[0])
    config.QWEN_TEMPO["wh_guard"] = 1.25
    n_q = eng._post_ref(x, "wh_guard", "qwen").numel()
    n_e = eng._post_ref(x, "wh_guard", "espeech-fallback").numel()
    del config.QWEN_TEMPO["wh_guard"]
    check(abs(n_q / x.numel() - 0.8) < 0.03 and abs(n_e / x.numel() - 1.0) < 0.03,
          f"темп Qwen x1,25: длина x{n_q / x.numel():.2f}, у запасного клона x{n_e / x.numel():.2f}")

    # голос с эффектом (ESpeech): основа своим путём и из своего кэша, сверху эффект, второй раз из кэша
    made = []
    real_se = eng._synthesize_espeech
    eng._synthesize_espeech = lambda text, voice, attempt=0: (made.append(voice), setattr(eng, "last_engine", "espeech"),
                                                               torch.from_numpy(sf.read(io.BytesIO(wav_bytes(1.2)), dtype="float32")[0]))[2]
    pm, used_m, hit_m = eng.render_line("Слава Омниссии.", "wh_magos")
    base_p = eng._cache_path("ru_kejilgan", "Слава Омниссии.")
    check(made == ["ru_kejilgan"] and os.path.exists(base_p) and pm != base_p and used_m == "wh_magos" and not hit_m,
          "техножрец: основа ru_kejilgan в своём кэше, реплика с эффектом отдельно")
    a, b_ = sf.read(pm)[0], sf.read(base_p)[0]
    check(len(a) > len(b_) and not np.allclose(a[:len(b_)], b_, atol=1e-3), f"эффект изменил звук основы (хвост {(len(a) - len(b_)) / SR:.2f} с)")
    pm2, _, hit_m2 = eng.render_line("Слава Омниссии.", "wh_magos")
    _, _, hit_b = eng.render_line("Слава Омниссии.", "ru_kejilgan")
    check(pm2 == pm and hit_m2 and hit_b and made == ["ru_kejilgan"], "повторно и техножрец, и Камиль берутся из кэша")
    eng._synthesize_espeech = real_se

    # режим Silero: техножрец = Silero ru_kejilgan + эффект; демон = его запасной голос Silero + свой эффект
    eng.synth, said = "silero", []
    eng._synthesize = lambda text, voice, **k: said.append(voice) or torch.from_numpy(
        sf.read(io.BytesIO(wav_bytes(1.0)), dtype="float32")[0])
    with contextlib.redirect_stdout(io.StringIO()):
        ps, used_s, _ = eng.render_line("Дух машины гневается.", "wh_magos")
        pd, used_d, _ = eng.render_line("Беги, смертный.", "wh_demon")
    check(said == ["ru_kejilgan", "ru_safarhuja"] and used_s == "wh_magos" and used_d == "wh_demon",
          f"режим Silero: основы {said}, эффекты поверх")
    # план замен Silero: голоса с эффектом не занимают запасные голоса
    plan = eng.plan_silero_voices([{"voice": v} for v in ("wh_magos", "wh_magos", "wh_psyker", "ru_igor", "wh_astartes")])
    check("wh_magos" not in plan and "wh_psyker" not in plan and plan.get("ru_igor") == "ru_igor",
          f"план Silero без голосов с эффектом ({plan})")
    eng.synth = "espeech"

    # реплики типажей по одной в основном проходе (пачка меняет расчёт модели, на слух хуже): каждая своим /tts,
    # повтор из кэша, пачками ничего не уходит
    script = [("wh_commissar", "Ни шагу назад!"), ("eugene", "Комиссар поднял пистолет."), ("wh_guard", "Они прорвались!"),
              ("wh_commissar", "Ни шагу назад!"), ("wh_sergeant", "Шевелитесь!.."), ("wh_officer", "Всем лечь!")]
    eng._ref_tags.clear()
    config.QWEN_TAG, saved = "по одной", config.QWEN_TAG
    sent.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        for v, tx in script:
            eng.render_line(clean_for_tts(tx, keep_ellipsis=True), v)
    config.QWEN_TAG = saved
    eng._ref_tags.clear()
    tts = [bb.get("voice") for pp, bb in sent if pp == "/tts"]
    check(not hasattr(eng, "_prefetch_qwen") and {pp for pp, _ in sent} <= {"/tts", "/voice"} and
          sorted(v for v in tts if v.startswith("wh_")) == ["wh_commissar", "wh_guard", "wh_officer", "wh_sergeant"],
          f"по одной: 4 новые реплики типажей, каждая своим /tts, повтор из кэша ({tts})")

    # сэмпл голоса с эффектом для веба
    eng._synthesize_espeech = lambda text, voice, attempt=0: torch.from_numpy(sf.read(io.BytesIO(wav_bytes(1.0)), dtype="float32")[0])
    with contextlib.redirect_stdout(io.StringIO()):
        save_voice_sample(eng, "wh_necron", os.path.join(tmp, "n.mp3"))
    check(os.path.getsize(os.path.join(tmp, "n.mp3")) > 1000, "сэмпл некрона готов")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
