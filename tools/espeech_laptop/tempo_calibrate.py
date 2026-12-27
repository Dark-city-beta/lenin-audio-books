"""Калибровка темпа голосов ESpeech по реальному выводу (08-09.12.2026).

Каждый голос читает одни и те же три абзаца (через работающий сервер, как в книге), меряются:
- общая длительность: от первого до последнего звука каждого абзаца, с паузами внутри (сумма, с);
- темп артикуляции: миллисекунд на слог без пауз длиннее 80 мс;
- самая длинная пауза внутри абзаца.
Цель: рассказчик ru_alexandr, для всех голосов в обе стороны («x1» один для всех, 08.12.2026). Исключение задаётся
полем "target" записи голоса в tempo_cal.json: орки 0,89 (на 11% медленнее, иначе сминают согласные, 10.12.2026).

Поправка k задаёт серверу время на реплику, поэтому выравнивает ОБЩУЮ длительность:
k_new = k_old * длительность_голоса / длительность_рассказчика (09.12.2026). Раньше k выравнивал темп
слогов, и голоса с медленным образцом получали лишнее время, которое F5 отдавал паузам (общая длительность
до +9%). Темп слогов задаёт сам образец (ступень Silero, Lenin `_espeech_ref`, `ESPEECH_REF_SLOWER`), здесь
он только проверяется: отклонение больше ART_WARN значит, что голосу нужна другая ступень образца.

Итог в D:\\tts_lab\\tempo_cal.json ({голос: {"hash", "k", "total_s", "ms_per_syl", "max_gap"}}), сервер берёт
k оттуда, если хэш образца (sha256 звука и текста) совпадает. Повторный запуск уточняет поправку.
После записи сервер нужно перезапустить. Разметка ударений берётся у RUAccent (/accent).
Запуск: venv_f5\\Scripts\\python.exe -X utf8 scripts\\tempo_calibrate.py [голос ...]"""
import io
import json
import os
import sys
import urllib.request

import numpy as np
import soundfile as sf

URL = "http://127.0.0.1:8792"
CAL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tempo_cal.json")
VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")
TEXTS = [
    "Он поднял руки и потёр глаза. Осколки серебра в груди сместились ближе к стучащим сердцам.",
    "Навигатор оглянулся. В комнате было темно. Светосферы не горели. Даже те, что парили на суспензорных "
    "полях и работали от собственных батарей, погасли.",
    "Павел оглянулся на коренастого чекиста. Работая руками, плечами и кое-где кулаками, взбираясь на чужие "
    "плечи, Павел всё же пробрался в середину вагона.",
]
TARGET_VOICE = "ru_alexandr"
K_RANGE = (0.85, 1.15)
TOL = 0.03       # отклонение общей длительности от рассказчика, которое не правится
ART_WARN = 0.06  # отклонение темпа слогов, при котором голосу нужна другая ступень образца


def post(path, body, timeout=600):
    req = urllib.request.Request(URL + path, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 {"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def envelope(x, sr):
    """Окна 10 мс громче max(0,004, 2,5% пика), от первого до последнего звука."""
    hop = int(sr * 0.01)
    m = len(x) // hop
    en = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(axis=1))
    on = en > max(0.004, en.max() * 0.025)
    idx = np.nonzero(on)[0]
    return on[idx[0]: idx[-1] + 1]


def measure(x, sr, syl):
    """(длительность с, мс на слог без пауз от 80 мс, самая длинная пауза с)."""
    on = envelope(x, sr)
    gaps, longest, i = 0, 0, 0
    while i < len(on):
        if not on[i]:
            j = i
            while j < len(on) and not on[j]:
                j += 1
            if j - i >= 8:
                gaps += j - i
            longest = max(longest, j - i)
            i = j
        else:
            i += 1
    return len(on) * 0.01, (len(on) - gaps) * 10 / syl, longest * 0.01, (len(on) - gaps) * 0.01


def voice_pause(name):
    """Множитель пауз голоса (образец с "pause", например орк 0,55, 10.12.2026). У таких голосов паузы короче
    нарочно, поэтому k выравнивает не общую длительность, а время речи без пауз."""
    try:
        with open(os.path.join(os.path.dirname(CAL), "voices", name + ".json"), encoding="utf-8") as _mf:
            meta = json.load(_mf)
        return float(meta.get("pause") or 1.0)
    except (OSError, ValueError):
        return 1.0


health = json.loads(urllib.request.urlopen(URL + "/health", timeout=10).read())
hashes = health["voices"]
kcur = health["tempo"]["voice_k"]
voices = sys.argv[1:] or sorted(hashes)
if TARGET_VOICE not in voices:
    voices = [TARGET_VOICE] + voices
marked = json.loads(post("/accent", {"texts": TEXTS}))["marked"]
if os.path.exists(CAL):
    with open(CAL, encoding="utf-8") as _cf:
        cal = json.load(_cf)
else:
    cal = {}
meas = {}
for v in voices:
    parts = []
    for t, mk in zip(TEXTS, marked):
        x, sr = sf.read(io.BytesIO(post("/tts", {"voice": v, "text": t, "stressed": mk})), dtype="float32")
        parts.append(measure(x, sr, sum(c in VOWELS for c in t)))
    meas[v] = (sum(p[0] for p in parts), float(np.mean([p[1] for p in parts])), max(p[2] for p in parts),
               sum(p[3] for p in parts))
    print(f"{v}: k {kcur.get(v, 1.0):.2f}, {meas[v][0]:.1f} с, речь {meas[v][3]:.1f} с, {meas[v][1]:.0f} мс/слог, "
          f"пауза до {meas[v][2]:.2f} с", flush=True)
tot_t, art_t, _, sp_t = meas[TARGET_VOICE]
for v in voices:
    if v == TARGET_VOICE:
        continue
    tot, art, gap, sp = meas[v]
    by_speech = voice_pause(v) != 1.0
    ratio = sp / sp_t if by_speech else tot / tot_t
    # «target»: темп голоса относительно рассказчика (орки 0,89 = на 11% медленнее, 10.12.2026), хранится в таблице
    target = float(cal[v].get("target", 1.0)) if isinstance(cal.get(v), dict) else 1.0
    dev = ratio * target  # 1 = голос говорит ровно в своём целевом темпе
    k_old = kcur.get(v, 1.0)
    k_new = k_old if abs(dev - 1) <= TOL else min(K_RANGE[1], max(K_RANGE[0], k_old * dev))
    cal[v] = {"hash": hashes[v], "k": round(k_new, 3), "total_s": round(tot, 2), "ms_per_syl": round(art, 1),
              "max_gap": round(gap, 2)}
    if target != 1.0:
        cal[v]["target"] = target
    if by_speech:
        cal[v].update(speech_s=round(sp, 2), by="речь без пауз")
    note = (f"k {k_old:.2f} без изменений" if k_new == k_old else f"k {k_old:.2f} -> {k_new:.2f}")
    what = (f"речь без пауз {sp:.1f} с против {sp_t:.1f}" if by_speech else f"{tot:.1f} с против {tot_t:.1f}")
    goal = "" if target == 1.0 else f", цель {1 / target - 1:+.0%}"
    print(f"  {v}: {what} у рассказчика ({ratio - 1:+.0%}{goal}), {note}")
    if abs(art / art_t * target - 1) > ART_WARN:
        side = "быстрее" if art < art_t else "медленнее"
        print(f"  ВНИМАНИЕ {v}: слоги {art:.0f} мс против {art_t:.0f}, говорит {side} рассказчика: "
              f"нужна другая ступень образца (Lenin ESPEECH_REF_SLOWER)")
cal[TARGET_VOICE] = {"hash": hashes[TARGET_VOICE], "k": 1.0, "total_s": round(tot_t, 2),
                     "ms_per_syl": round(art_t, 1), "max_gap": round(meas[TARGET_VOICE][2], 2)}
with open(CAL, "w", encoding="utf-8") as _cf:
    json.dump(cal, _cf, ensure_ascii=False, indent=1)
print("записано:", CAL)
