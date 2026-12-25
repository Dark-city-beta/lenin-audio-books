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

import numpy as np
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
PUB = [v for v, *_ in config._PUB_VOICES]
WTC = ["wtc_geralt", "wtc_foltest", "wtc_krepp", "wtc_mousesack", "wtc_tchoon", "wtc_soltys", "wtc_babka",
       "wtc_nivellen"]  # голоса из «Ведьмака» (Кузнецов), 14.12.2026
QWEN = [v for v, *_ in config._QWEN_VOICES]  # типажи WH40k на Qwen (tests/check_qwen_voices.py)
FXV = [v for v, *_ in config._FX_VOICES]     # голоса с эффектом поверх голоса каталога
builtin_fantasy = [v for v in config.voices_in_group("fantasy") if not config.VOICE_CATALOG[v].get("custom")]
check(builtin_fantasy == ["grt_makari", "grt_sluga", "ork_boy", "grt_makari2", "ork_goff", "ork_nozgrot"]
      + WTC + PUB + QWEN + FXV, f"встроенный раздел «Фэнтези/Фантастика»: {builtin_fantasy}")
# готовые голоса RVC: основа = образец обычного голоса (эталонная фраза), своя модель, поправка темпа как у основы
import json as _j
_cal = _j.load(open(os.path.join(ROOT, "tools", "espeech_laptop", "tempo_cal.json"), encoding="utf-8"))
check(len(PUB) == 11, f"готовых голосов RVC 11 ({len(PUB)})")
for vid in PUB:
    info = config.VOICE_CATALOG[vid]
    base = info["base_voice"]
    check(info["ref_text"] == config.ESPEECH_REF_TEXT and info["fallback"] == base and info["rvc"]["model"]
          and "pause" not in info, f"{vid}: основа {base}, модель {info['rvc']['model']}, высота {info['rvc']['pitch']}")
    cb, cv = _cal.get(base, {}), _cal.get(vid, {})
    check(cv.get("k") == cb.get("k") and cv.get("hash"), f"{vid}: поправка темпа как у {base} ({cv.get('k')} / {cb.get('k')})")
    # образец-основа = копия образца голоса-основы из кэша: если комплекс пересоздал образец eugene (новая ступень
    # темпа, другая модель Silero), копию и поправку темпа готовых голосов нужно обновить вместе с ним
    live = os.path.join(getattr(config, "CACHE_DIR", ""), "espeech_refs", f"{base}.wav")
    if os.path.exists(live):
        check(open(live, "rb").read() == open(info["ref_wav"], "rb").read(),
              f"{vid}: образец-основа совпадает с нынешним образцом {base}")
for vid, info in REF.items():
    ok_file = os.path.exists(info["ref_wav"])
    dur = sf.info(info["ref_wav"]).duration if ok_file else 0
    fb = config.VOICE_CATALOG.get(info.get("fallback"), {})
    lo, words = (3.5, 7) if info.get("qwen") else (5, 8)  # Qwen клонирует и по 4 с (образцы с принятых записей)
    check(ok_file and lo <= dur <= 11.5, f"{vid}: образец есть, {dur:.1f} с")
    check(len(info.get("ref_text", "").split()) >= words, f"{vid}: текст образца")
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
    eng._silero_plan = {}
    eng.voice_tempo = lambda v: {}
    eng._get_accentor = lambda: (lambda t, **k: t)
    said = []
    eng._synthesize = lambda text, voice, **k: said.append(voice) or torch.zeros(4800)
    with contextlib.redirect_stdout(io.StringIO()):
        _, used, _ = eng.render_line("Слушаюсь, хозяин.", "grt_makari")
    check(used == "ru_igor" and said == ["ru_igor"], f"режим Silero: гретчин звучит запасным голосом ({used})")
    check(eng.silero_voice("ru_roman") == "ru_roman", "обычный голос в режиме Silero без замены")

    # План замен в режиме Silero: у девяти готовых голосов запасной eugene, в книге они не сливаются
    def _script(*pairs):
        return [{"voice": v} for v, n in pairs for _ in range(n)]
    sc = _script(("pub_stanley", 6), ("ork_goff", 2), ("pub_archaon", 1), ("pub_shrek", 1), ("ork_nozgrot", 1),
                 ("grt_makari2", 1), ("ork_boy", 1), ("pub_hazel", 1), ("pub_kuzya", 1))
    plan = eng.plan_silero_voices(sc)
    VC = config.VOICE_CATALOG
    check(plan["pub_stanley"] == "eugene", f"план Silero: рассказчик Стэнли (чаще всех) звучит своим eugene ({plan['pub_stanley']})")
    check(len(set(plan.values())) == len(plan), f"план Silero: все голоса книги разные ({sorted(plan.values())})")
    check(all(VC[plan[v]]["engine"] in config.SILERO_MODEL_FILES and VC[plan[v]]["gender"] == VC[v]["gender"] for v in plan),
          "план Silero: замены только голосами Silero того же пола")
    check(plan["ork_goff"] == "ru_kejilgan" and plan["pub_hazel"] == "baya" and plan["ork_boy"] == "ru_safarhuja"
          and plan["ork_nozgrot"] == "ru_roman" and plan["grt_makari2"] == "ru_gamat",
          f"план Silero: замена не отбирает запасные у других голосов книги ({plan})")
    # свой голос Silero у персонажа совпал с запасным рассказчика: рассказчик (чаще) остаётся, персонаж уходит
    plan2 = eng.plan_silero_voices(_script(("pub_stanley", 5), ("eugene", 2), ("ru_roman", 1), ("pub_archaon", 1)),
                                   exclude={"ru_safarhuja"})
    check(plan2["pub_stanley"] == "eugene" and plan2["eugene"] not in ("eugene", "ru_roman", "ru_safarhuja")
          and plan2["pub_archaon"] not in ("eugene", "ru_roman", "ru_safarhuja", plan2["eugene"]),
          f"план Silero: занятые голоса книги и исключённые в замену не идут ({plan2})")
    check(plan2["ru_roman"] == "ru_roman", "план Silero: обычный голос без совпадения остаётся собой")
    # без совпадений план ничего не меняет
    check(eng.plan_silero_voices(_script(("aidar", 3), ("pub_archaon", 1))) == {"aidar": "aidar", "pub_archaon": "eugene"},
          "план Silero: без совпадений заявленный запасной")
    eng._silero_plan = plan
    with contextlib.redirect_stdout(io.StringIO()) as out:
        _, used_a, _ = eng.render_line("Кровь для бога крови.", "pub_archaon")
        _, used_e, _ = eng.render_line("Добрый день.", "eugene")
    check(used_a == plan["pub_archaon"] and used_e == "eugene", f"реплика идёт голосом из плана ({used_a})")
    check("уже у более частого голоса" in out.getvalue(), "в журнале сказано, почему запасной заменён")
    eng._silero_plan, eng._fallback_noted = {}, set()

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
    check("rvc" not in body and "pause" not in body, "у гретчина нет модели RVC и своих пауз")

    # орк: тот же образец по записи + модель RVC и короткие паузы (ноутбук перекрашивает реплику после синтеза)
    oinfo = config.VOICE_CATALOG["ork_boy"]
    with contextlib.redirect_stdout(io.StringIO()):
        eng._espeech_voice("ork_boy")
    ob = sent[-1][1] if len(sent) == 2 else {}
    check(ob.get("name") == "ork_boy" and ob.get("rvc", {}).get("model") == "ork_friend" and ob.get("pause") == 0.55,
          f"орк уходит на ноутбук с моделью RVC и паузами ({ob.get('rvc')}, {ob.get('pause')})")
    import hashlib, json as _json
    wav_o = open(oinfo["ref_wav"], "rb").read()
    want_h = hashlib.sha256(wav_o + oinfo["ref_text"].encode("utf-8") + _json.dumps(
        {"pause": 0.55, "rvc": oinfo["rvc"]}, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    check(eng._espeech_server_voices.get("ork_boy") == want_h, "хэш орка с настройками, как на ноутбуке")
    wav_s = open(info["ref_wav"], "rb").read()
    check(eng._espeech_server_voices.get("grt_sluga") ==
          hashlib.sha256(wav_s + info["ref_text"].encode("utf-8")).hexdigest()[:16], "хэш гретчина прежний")

    eng.synth = "espeech"
    k_ref = eng._cache_key("grt_sluga", "Да, хозяин.")
    eng._ref_tags["grt_sluga"] = "@другой"
    check(k_ref != eng._cache_key("grt_sluga", "Да, хозяин."), "новый образец = новые реплики в кэше ESpeech")
    check(eng._ref_tag("ru_roman") == "", "у обычных голосов ключ кэша ESpeech прежний")
    t_ork = eng._ref_tag("ork_boy")
    plain = "@" + hashlib.sha256(wav_o + oinfo["ref_text"].encode("utf-8")).hexdigest()[:12]
    check(t_ork.startswith("@") and t_ork != plain, "модель RVC входит в ключ кэша орка")
    eng._ref_tags.clear()
    k_grt, k_ord = eng._cache_key("grt_sluga", "Да, хозяин."), eng._cache_key("ru_roman", "Да, хозяин.")
    saved_tag = config.ESPEECH_REF_TEMPO_TAG
    config.ESPEECH_REF_TEMPO_TAG = "другая калибровка"
    eng._ref_tags.clear()
    check(eng._cache_key("grt_sluga", "Да, хозяин.") != k_grt and eng._cache_key("ru_roman", "Да, хозяин.") == k_ord,
          "новая калибровка темпа голосов по записи = новые реплики, у обычных голосов кэш прежний")
    config.ESPEECH_REF_TEMPO_TAG = saved_tag
    eng._ref_tags.clear()
    saved_lufs = config.REF_VOICE_LUFS
    config.REF_VOICE_LUFS = -23.0
    check(eng._cache_key("grt_sluga", "Да, хозяин.") != k_grt and eng._cache_key("ru_roman", "Да, хозяин.") == k_ord,
          "другой уровень громкости голосов по записи = новые реплики, у обычных голосов кэш прежний")
    config.REF_VOICE_LUFS = saved_lufs
    eng._ref_tags.clear()
    check(eng._cache_key("grt_sluga", "Да, хозяин.") == k_grt, "ключ кэша гретчина вернулся к прежнему")

    # громкость: реплика голоса по записи громче рассказчика опускается до REF_VOICE_LUFS; обычные голоса,
    # совсем короткие реплики не меняются. Сигналы через numpy: torch.sin (ядро MKL VML) на процессоре Freeman без AVX2
    # иногда падает с «Illegal instruction» (10.12.2026, всегда одно место libtorch_cpu.so)
    tt = np.arange(48000 * 2) / 48000
    ref_sine = 0.1 * np.sin(2 * np.pi * 997 * tt)  # синус 997 Гц, пик 0,1: по BS.1770 около -23,0 LUFS
    check(abs(TTSEngine._lufs(ref_sine, 48000) + 23.0) < 0.2, f"замер громкости по BS.1770 ({TTSEngine._lufs(ref_sine, 48000):.2f} LUFS)")
    loud = torch.from_numpy((0.5 * np.sin(2 * np.pi * 220 * tt)).astype(np.float32))
    quiet = loud * 0.01
    got = TTSEngine._lufs(eng._match_loudness(loud, "grt_sluga").numpy(), 48000)
    check(abs(got - config.REF_VOICE_LUFS) < 0.3, f"громкая реплика гретчина опущена до {config.REF_VOICE_LUFS} LUFS ({got:.1f})")
    got_o = TTSEngine._lufs(eng._match_loudness(loud, "ork_goff").numpy(), 48000)
    check(abs(got_o - config.REF_VOICE_LUFS) < 0.3, f"громкая реплика орка опущена до {config.REF_VOICE_LUFS} LUFS ({got_o:.1f})")
    check(torch.equal(eng._match_loudness(loud, "ru_roman"), loud), "обычный голос без изменения громкости")
    check(torch.equal(eng._match_loudness(loud[:4800], "grt_sluga"), loud[:4800]), "реплика короче 0,5 с не меряется")
    # тихая реплика (готовые модели RVC бывают на 3-6 LU тише): поднимается до уровня, пик не выше TTS_RAW_MAX_PEAK,
    # длина та же; почти беззвучная поднимается не больше чем на REF_VOICE_MAX_BOOST
    mp = config.TTS_RAW_MAX_PEAK if hasattr(config, "TTS_RAW_MAX_PEAK") else 0.92
    tt3 = np.arange(48000 * 3) / 48000
    speechy = torch.from_numpy((0.05 * np.sin(2 * np.pi * 150 * tt3) * (1 + np.sin(2 * np.pi * 3 * tt3))).astype(np.float32))
    speechy[48000:48000 + 240] = 0.9  # редкий острый пик: простое усиление упёрлось бы в него
    lq = TTSEngine._lufs(speechy.numpy(), 48000)
    up = eng._match_loudness(speechy, "pub_archaon")
    lu = TTSEngine._lufs(up.numpy(), 48000)
    check(lq < config.REF_VOICE_LUFS - 3 and abs(lu - config.REF_VOICE_LUFS) < 0.5,
          f"тихая реплика готового голоса поднята до уровня ({lq:.1f} -> {lu:.1f} LUFS)")
    check(float(up.abs().max()) <= mp + 0.01 and up.numel() == speechy.numel(),
          f"пик после подъёма {float(up.abs().max()):.2f} (не выше {mp}), длина та же")
    got_q = TTSEngine._lufs(eng._match_loudness(quiet, "grt_sluga").numpy(), 48000)
    check(abs(got_q - (TTSEngine._lufs(quiet.numpy(), 48000) + config.REF_VOICE_MAX_BOOST)) < 0.3,
          f"почти беззвучная реплика поднята только на {config.REF_VOICE_MAX_BOOST:.0f} дБ ({got_q:.1f} LUFS)")
    check(torch.equal(eng._match_loudness(speechy, "ru_roman"), speechy), "обычный тихий голос не трогается")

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
check('id="voice-grt_makari"' in html and 'id="voice-grt_sluga"' in html and '"id": "grt_sluga"' in html,
      "гретчины в каталоге веба")
check('id="voice-ork_boy"' in html and '"id": "ork_boy"' in html, "орк в каталоге веба")
check(all(f'id="voice-{v}"' in html and f'"id": "{v}"' in html for v in ("grt_makari2", "ork_goff", "ork_nozgrot")),
      "персонажи друга (Макари-ворчун, Гофф, Нозгрот) в каталоге веба")
check(all(f'id="voice-{v}"' in html and f'"id": "{v}"' in html for v in PUB), "готовые голоса RVC в каталоге веба")
check(all(f'id="voice-{v}"' in html and f'"id": "{v}"' in html for v in WTC), "голоса из «Ведьмака» в каталоге веба")
check(html.count("voice-toggle manual") == len(REF) + len(FXV), "у голосов существ нет галочки автораздачи")

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
sys.exit(1 if fails else 0)
