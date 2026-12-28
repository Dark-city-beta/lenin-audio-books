"""Живое чтение и правки главы 18 (16.12.2026). venv/bin/python3 tests/check_moods.py
Без ноутбука и модели разметки: образцы под настроение, выбор образца, разметка настроения (модель подменена),
кэш ответов, паузы, проверка дубля Qwen (обрыв конца, высота), абзац целиком, «Он грохнула», «к+орме», «Гл+ава»."""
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

import config
from src import moods, homographs
from src.assembler import AudioAssembler
from src.text_normalizer import fix_he_she
from src.tts_engine import TTSEngine, _HEAD_GLAVA

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


VC, MV = config.VOICE_CATALOG, config.MOOD_VOICES

# 1. Образцы под настроение: отдельные голоса для ноутбука, не в каталоге (веб и кастинг их не видят)
check(set(MV) == {"wtc_narrator.tense", "wtc_narrator.chase", "wtc_narrator.battle", "wtc_narrator.quiet",
                  "wh_commissar.calm", "wh_officer.calm"}, f"образцов под настроение 6 ({sorted(MV)})")
for v, i in MV.items():
    check(v not in VC and i["mood_of"] in VC and i["qwen"] == "ru-stress" and os.path.exists(i["ref_wav"])
          and sf.info(i["ref_wav"]).channels == 1 and i["ref_text"] and (v == "wtc_narrator.quiet" or i["ref_wav"] != VC[i["mood_of"]]["ref_wav"]),
          f"{v}: свой моно-образец с текстом, основа {i['mood_of']}, не в каталоге")
check(VC["wtc_narrator"]["qwen"] == "ru-stress" and VC["wtc_narrator"]["auto_cast"] is False
      and VC[VC["wtc_narrator"]["fallback"]]["gender"] == "male", "рассказчик Кузнецов: Qwen, вручную, запасной Silero мужской")

# 2. Выбор образца: своё настроение, иначе запасное по MOOD_FALLBACK, иначе основной образец
want = {("wh_commissar", "спокойно"): "wh_commissar.calm", ("wh_commissar", "тихо"): "wh_commissar.calm",
        ("wh_commissar", "напряжённо"): "wh_commissar.calm", ("wh_commissar", "бой"): "wh_commissar",
        ("wh_commissar", "погоня"): "wh_commissar", ("wtc_narrator", "спокойно"): "wtc_narrator",
        ("wtc_narrator", "бой"): "wtc_narrator.battle", ("wtc_narrator", "погоня"): "wtc_narrator.chase",
        ("wtc_narrator", "тихо"): "wtc_narrator.quiet", ("eugene", "бой"): "eugene", ("wh_guard", "спокойно"): "wh_guard",
        ("wh_commissar", None): "wh_commissar"}
got = {k: moods.voice_for(*k) for k in want}
check(got == want, "образец по настроению: " + ", ".join(f"{k[0]}+{k[1]}={v}" for k, v in got.items() if want[k] != v) or "все верно")
check(moods.base_voice("wh_commissar.calm") == "wh_commissar" and moods.base_voice("eugene") == "eugene", "основа образца")

# 3. Разметка настроения: модель подменена; кэш по тексту куска; кусок без ответа остаётся без настроения
script = [{"type": "chapter_title", "text": "Глава 18"}]
for k in range(64):
    script.append({"type": "dialogue" if k % 4 == 3 else "narrator", "speaker": "Каин" if k % 4 == 3 else "",
                   "text": f"Абзац {k}: Каин проверил ящики с пайками."})
asked = []


def ask_ok(system, user):
    asked.append(user)
    nums = [int(n) for n in user.rsplit("номерами: ", 1)[1].rstrip(".").split(", ")]
    # все спокойно, кроме 10 (одиночный «бой» среди спокойных абзацев автора) и 40-49 (бой)
    return {"scene": "лагерь", "moods": {str(n): ("бой" if n == 10 or 40 <= n <= 49 else "спокойно") for n in nums}}


tmp = tempfile.mkdtemp(prefix="lb_moods_")
try:
    cache = os.path.join(tmp, "moods", "book.json")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        st = moods.annotate(script, cache_path=cache, ask=ask_ok)
    check(len(asked) == 3 and st["asked"] == 3 and st["missing"] == 0, f"65 частей кусками по 30: 3 запроса ({len(asked)})")
    check("mood" not in script[0], "у заголовка настроения нет")
    check(script[10]["mood"] == "спокойно", "одиночный «бой» среди спокойных абзацев автора сглажен")
    check(script[42]["mood"] == "бой" and script[44]["mood"] == "бой", "сцена боя осталась боем")
    check(script[44]["type"] == "dialogue" and script[40]["mood"] == "бой", "реплики размечены вместе с автором")
    check("Перед этим в главе" in asked[1] and "[26]" in asked[1] and "[30]" in asked[1], "в запросе 4 прежние части")
    asked.clear()
    for e in script:
        e.pop("mood", None)
    with contextlib.redirect_stdout(io.StringIO()):
        st2 = moods.annotate(script, cache_path=cache, ask=ask_ok)
    check(not asked and st2["cached"] == 3 and script[42]["mood"] == "бой", "повторно все ответы из кэша, модель не спрошена")

    calls = []

    def ask_flaky(system, user):
        calls.append(1)
        if len(calls) == 2:
            raise TimeoutError("модель занята")
        return ask_ok(system, user)
    script2 = [dict(e, text=e["text"] + " Ветер стих.") for e in script]
    with contextlib.redirect_stdout(io.StringIO()):
        st3 = moods.annotate(script2, cache_path=cache, ask=ask_flaky)
    check(st3["failed"] == 1 and st3["missing"] == 30 and "mood" not in script2[35] and script2[5].get("mood"),
          "кусок без ответа модели: 30 частей без настроения, остальные размечены")
    with contextlib.redirect_stdout(io.StringIO()):
        st4 = moods.annotate(script2, cache_path=cache, ask=ask_ok)
    check(st4["asked"] == 1 and st4["missing"] == 0, "при следующем запуске спрошен только неотвеченный кусок")

    # 4. Паузы после абзаца автора по настроению; реплики, один абзац, сцена и заголовок как раньше
    P = AudioAssembler._pause_for_part
    n = {"type": "narrator"}
    check(P(dict(n, mood="спокойно"), dict(n, mood="спокойно")) == 800 and P(dict(n, mood="бой"), dict(n, mood="бой")) == 550
          and P(dict(n, mood="тихо"), None) == 1000 and P(dict(n, mood="напряжённо"), n) == 700,
          "пауза: спокойно 0,8 с, бой 0,55, тихо 1,0, напряжённо 0,7")
    check(P(dict(n, mood="бой"), dict(n, mood="спокойно")) == 1200 and P(dict(n, mood="погоня"), dict(n, mood="тихо")) == 1200,
          "на спаде от боя или погони к спокойному 1,2 с")
    check(P(n, n) == config.PAUSE_AFTER_NARRATOR_MS and P({"type": "dialogue", "mood": "бой"}, n) == config.PAUSE_AFTER_DIALOGUE_MS
          and P(dict(n, mood="бой"), dict(n, scene_start=True)) == config.PAUSE_SCENE_BREAK_MS
          and P(dict(n, mood="бой", pid=3), dict(n, pid=3)) == config.PAUSE_SAME_PARAGRAPH_MS,
          "без настроения, после реплики, перед новой сценой и внутри абзаца паузы прежние")

    # 5. Движок без ноутбука: образец под настроение уходит на ноутбук отдельным голосом, абзац целиком,
    #    проверка дубля Qwen с переозвучкой другим зерном
    SR = 48000

    def speech(sec, f0=150.0, fade=True, amp=0.2):
        t = np.arange(int(SR * sec)) / SR
        x = amp * sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 6)) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
        if fade:
            x[-int(SR * 0.15):] *= np.linspace(1, 0, int(SR * 0.15)) ** 3
        return x.astype(np.float32)

    def wav(x):
        b = io.BytesIO()
        sf.write(b, x, SR, format="WAV", subtype="FLOAT")
        return b.getvalue()

    eng = TTSEngine.__new__(TTSEngine)
    eng.sample_rate, eng.synth, eng.cache_dir = SR, "espeech", tmp
    eng._fallback_noted, eng._ref_tags, eng._espeech_voices, eng._espeech_server_voices = set(), {}, set(), {}
    eng._silero_plan, eng.last_engine, eng.qwen_fallback = {}, "", 0
    eng.voice_tempo = lambda v: {}
    eng._get_accentor = lambda: (lambda text, **k: text)
    eng._ref_f0s = {"wh_commissar.calm": 150.0, "wtc_narrator": 150.0, "wh_commissar": 150.0}
    sent, takes = [], []

    def fake(method, path, body=None, timeout=0):
        sent.append((path, body))
        if path == "/tts":
            return 200, wav(takes.pop(0) if takes else speech(1.5)), {"X-Engine": "qwen"}
        return 200, b"{}", {}
    eng._espeech_request = fake
    with contextlib.redirect_stdout(io.StringIO()):
        eng._espeech_voice("wh_commissar.calm")
    b = sent[0][1]
    check(b["name"] == "wh_commissar.calm" and b["qwen"] == "ru-stress" and b["text"] == MV["wh_commissar.calm"]["ref_text"],
          "образец под настроение уходит на ноутбук своим именем, с признаком Qwen")
    check(eng._cache_key("wh_commissar.calm", "Хорошо.") != eng._cache_key("wh_commissar", "Хорошо."),
          "у спокойного образца свои реплики в кэше")
    old_key = lambda v, t: __import__("hashlib").sha256(f"{config.ESPEECH_TAG}|{v}{eng._ref_tag(v)}|{t}".encode()).hexdigest()
    check(eng._cache_key("wh_commissar", "Хорошо.") == old_key("wh_commissar", "Хорошо."),
          "короткие реплики типажей: ключ кэша прежний")
    long_t = "Ящики стояли вдоль стены. " * 12
    check(eng._cache_key("wh_commissar", long_t) != old_key("wh_commissar", long_t), "длинный абзац Qwen: новый ключ (целиком)")

    sent.clear()
    config.TIMBRE_PYTHON = ''  # синусоида вместо речи: ECAPA проверяется отдельно
    with contextlib.redirect_stdout(io.StringIO()):
        eng._synthesize_espeech("Хорошо.", "wh_commissar.calm")
        eng._synthesize_espeech(long_t[:310], "wtc_narrator")
        eng._synthesize_espeech((long_t * 3)[:650], "wtc_narrator")
    tts = [bb for pp, bb in sent if pp == "/tts"]
    check(len(tts) >= 4 and "chunk" not in tts[0] and tts[1].get("chunk") == 0
          and all(b.get("chunk") == 0 and len(b["text"]) <= config.QWEN_LONG_CHUNK for b in tts[2:]),
          f"короткая как раньше, до {config.QWEN_WHOLE_MAX} зн. целиком, длиннее нарезка на Lenin <= {config.QWEN_LONG_CHUNK}")

    sent.clear()
    takes[:] = [speech(1.5, fade=False), speech(1.5, fade=False), speech(2.4)]  # два оборванных дубля, третий целый
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        y = eng._synthesize_espeech("Проверьте ящики.", "wh_commissar.calm")
    seeds = [bb.get("seed") for pp, bb in sent if pp == "/tts"]
    check(seeds == [None, 1001, 1002] and eng.last_engine == "qwen" and "обрыв конца" in out.getvalue(),
          f"обрыв конца: переозвучено другим зерном (зёрна {seeds})")
    check(y.numel() / SR > 2.0, f"в книгу пошёл целый дубль ({y.numel() / SR:.2f} с)")

    sent.clear()
    takes[:] = [speech(1.5, f0=150 * 2 ** (6.5 / 12)), speech(1.5, f0=150 * 2 ** (6 / 12)), speech(1.5, f0=150 * 2 ** (5.5 / 12))]
    with contextlib.redirect_stdout(io.StringIO()):
        y2 = eng._synthesize_espeech("А остальные?", "wh_commissar.calm")
    f0 = eng._median_f0(y2.numpy(), SR, "wh_commissar")
    expected_n = config.QWEN_CHECK_TRIES + 1
    check(len([1 for pp, _ in sent if pp == "/tts"]) == expected_n and f0 and abs(12 * np.log2(f0 / 150) - 5.5) < 0.4,
          f"голос выше образца на 6,5 полутона: {config.QWEN_CHECK_TRIES} повтора, взят ближайший к образцу ({12 * np.log2(f0 / 150):+.1f})")
    sent.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        eng._synthesize_espeech("Хорошо, комиссар.", "wh_commissar.calm")
    check(len([1 for pp, _ in sent if pp == "/tts"]) == 1, "чистый дубль: без повторов")
    takes[:] = [speech(0.3, f0=400)]
    sent.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        eng._synthesize_espeech("Да.", "wh_commissar.calm")
    check(len([1 for pp, _ in sent if pp == "/tts"]) == 1, "по короткому «Да» высоту не судим")

    # 6. Проход по сценарию: голос читает образцом настроения, в книгу идёт основа (громкость общая) и настроение
    # Проверяем новые пороги высоты от базового голоса и тембра ECAPA (на заглушках без модели)
    eng._ref_f0s["wtc_narrator"] = 106.0
    eng._ref_f0s["wtc_narrator.battle"] = 130.0
    orig_sims = eng._timbre_sims
    eng._timbre_sims = lambda x, v, prev_wav=None, book_wav=None: ({"ref": 0.50, "base": 0.42, "prev": 0.62}, {"ref": 0.45, "base": 0.40, "head": 0.58})
    pb = eng._qwen_problems(speech(2.0, f0=141), "wtc_narrator.battle", prev_f0=115.0, prev_wav="/tmp/fake.wav")
    pnames = {p for p, _ in pb}
    check({"высота базы", "тембр", "тембр базы", "дрейф тембра", "дрейф базы", "смена голоса", "стык высота", "стык тембр"} <= pnames,
          f"базовая высота, тембр, дрейф и стык ловят срыв: {pb}")
    check(eng._badness([("тембр базы", 0.42)]) > eng._badness([("тембр базы", 0.51)]), "хуже тембр -> больше badness")
    p31_sample = "Толпы рабов бежали перед Гримуром, забивая коридор криками и телами. Он прорубался через них, даже не замедляясь. Багровая кровь стекала по доспехам, скапливалась во вмятинах и забрызгивала темный мех плаща. Воин убивал с каждым шагом - резал, затаптывал, давил - и он убивал молча, его уста оставались закрытыми, пока оружие и тело работало как единое целое. Он чувствовал лишь толчки секиры, погружающейся в плоть, и отдающуюся в руке дрожь рукояти. Все остальное - кровь на доспехах и вопли мертвых, не значили ровным счетом ничего. Радость от битвы оставила его давным-давно. Резня была тем, чем казалась, тем, чем всегда была: средством дойти до конца."
    chs = eng._split_qwen_chunks(p31_sample, config.QWEN_LONG_CHUNK)
    check(len(chs) >= 2 and all(len(c) <= config.QWEN_LONG_CHUNK for c in chs), f"сбалансированная нарезка part_031: {[len(c) for c in chs]}")
    eng._timbre_sims = orig_sims
    config.TIMBRE_PYTHON = ""
    config.ASR_CHECK = False  # без распознавания: оно проверяется в check_queue_logic и на живом прогоне
    sc = [{"part_id": 1, "type": "dialogue", "speaker": "Каин", "voice": "wh_commissar", "text": "Хорошо.", "mood": "спокойно"},
          {"part_id": 2, "type": "dialogue", "speaker": "Каин", "voice": "wh_commissar", "text": "Огонь!", "mood": "бой"},
          {"part_id": 3, "type": "narrator", "speaker": "", "voice": "eugene", "text": "Тишина.", "mood": "тихо"}]
    used = []

    def render(text, voice):
        used.append(voice)
        p = os.path.join(tmp, f"{voice}.wav")
        sf.write(p, speech(1.0), SR)
        return p, voice, True
    eng.render_line = render
    with contextlib.redirect_stdout(io.StringIO()):
        gen_on = eng.generate_audio_for_script([dict(e) for e in sc], parts_dir=os.path.join(tmp, "on"), moods=True)
        on_used, used[:] = list(used), []
        gen_off = eng.generate_audio_for_script([dict(e) for e in sc], parts_dir=os.path.join(tmp, "off"), moods=False)
    check(on_used == ["wh_commissar.calm", "wh_commissar", "eugene"] and used == ["wh_commissar", "wh_commissar", "eugene"],
          f"живое чтение: {on_used}; выключено: {used}")
    check([g["voice"] for g in gen_on] == ["wh_commissar", "wh_commissar", "eugene"]
          and [g["mood"] for g in gen_on] == ["спокойно", "бой", "тихо"] and all(g["mood"] is None for g in gen_off),
          "в сборку идёт основной голос и настроение (выключено: без настроения)")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# 7. Правки главы 18 «Смерть или слава»
before = "Она повела меня в сарай с огромной дверью, повисло странное ощущение ожидания. «Это должно помочь»"
check(fix_he_she("Он грохнула наружу дверью.", before) == "Она грохнула наружу дверью.", "«Он грохнула» -> «Она грохнула»")
check(fix_he_she("он посмотрела на Зомаса.", "сказала Ниоба.") == "она посмотрела на Зомаса.", "со строчной тоже")
for t, b in (("Объект не перемещался с облаком, он перемещалась прямо сквозь него.", ""),
             ("Он была накрыт герметичным колпаком.", ""),
             ("Адоллам снова увидел это выражение, он видела его так часто.", ""),
             ("Он посмотрел на неё.", ""), ("Она пошла.", "")):
    check(fix_he_she(t, b) == t, f"без правки: «{t[:45]}»")
check(homographs.mark_context("Они жили на подножном корме.") == "Они жили на подножном к+орме."
      and homographs.mark_context("Он стоял на корме.") == "Он стоял на корме.", "«на подножном к+орме», корма корабля не тронута")
sub = lambda s: _HEAD_GLAVA.sub(lambda m: m.group(1) + m.group(2)[:2] + "+" + m.group(2)[2:], s)
check(sub("Глава первая. Сны") == "Гл+ава первая. Сны" and sub("ГЛАВА 12") == "ГЛ+АВА 12" and sub("Главарь банды") == "Главарь банды"
      and sub("Гл+ава вторая") == "Гл+ава вторая", "заголовок: «Гл+ава», «Главарь» не тронут")

# 8. Очистка щелчков на краях кусков и в паузах Qwen (23.12.2026)
t_sr = 48000
sig = np.zeros(int(1.2 * t_sr), dtype=np.float32)
sig[int(0.05 * t_sr):int(0.10 * t_sr)] = 0.006
sig[int(0.30 * t_sr):int(0.90 * t_sr)] = 0.08
trimmed = TTSEngine._trim_chunk_edges(sig, t_sr)
check(len(trimmed) < int(0.75 * t_sr) and float(np.max(np.abs(trimmed))) > 0.07,
      f"_trim_chunk_edges срезает стартовый щелчок и сохраняет речь ({len(trimmed)/t_sr:.2f} с)")
psig = np.zeros(int(2.0 * t_sr), dtype=np.float32)
psig[int(0.10 * t_sr):int(0.60 * t_sr)] = 0.08
psig[int(0.80 * t_sr):int(0.85 * t_sr)] = 0.008
psig[int(1.10 * t_sr):int(1.15 * t_sr)] = 0.08
psig[int(1.40 * t_sr):int(1.85 * t_sr)] = 0.08
pclean = TTSEngine._clean_pause_clicks(psig, t_sr)
check(float(np.max(np.abs(pclean[int(0.80 * t_sr):int(0.85 * t_sr)]))) == 0.0
      and float(np.max(np.abs(pclean[int(1.10 * t_sr):int(1.15 * t_sr)]))) > 0.07
      and float(np.max(np.abs(pclean[int(0.10 * t_sr):int(0.60 * t_sr)]))) > 0.07,
      "_clean_pause_clicks гасит тихий щелчок в паузе и сохраняет речь и громкие звуки")

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
sys.exit(1 if fails else 0)
