"""Калибровка темпа голосов ESpeech по реальному выводу (08.12.2026).

Каждый голос читает одни и те же три абзаца (через работающий сервер, как в книге), меряется темп
артикуляции: миллисекунд на слог без пауз длиннее 80 мс. Поправка голоса k_new = k_old * a_голоса / a_цель,
где цель: темп рассказчика ru_alexandr. Итог в D:\\tts_lab\\tempo_cal.json ({голос: {"hash", "k", "ms_per_syl"}}),
сервер берёт k оттуда, если хэш образца совпадает. Повторный запуск уточняет поправку (итерация).
Разметка ударений берётся у RUAccent (/accent), на темп она не влияет.
Запуск: venv_f5\\Scripts\\python.exe scripts\\tempo_calibrate.py [голос ...]"""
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
K_RANGE = (0.75, 1.15)


def post(path, body, timeout=600):
    req = urllib.request.Request(URL + path, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 {"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def articulation(x, sr, syl):
    """мс на слог без пауз от 80 мс (окна 10 мс тише 2,5% пика)."""
    hop = int(sr * 0.01)
    m = len(x) // hop
    en = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(axis=1))
    on = en > max(0.004, en.max() * 0.025)
    idx = np.nonzero(on)[0]
    on = on[idx[0]: idx[-1] + 1]
    gaps, i = 0, 0
    while i < len(on):
        if not on[i]:
            j = i
            while j < len(on) and not on[j]:
                j += 1
            if j - i >= 8:
                gaps += j - i
            i = j
        else:
            i += 1
    return (len(on) - gaps) * 10 / syl


health = json.loads(urllib.request.urlopen(URL + "/health", timeout=10).read())
hashes = health["voices"]
kcur = health["tempo"]["voice_k"]
voices = sys.argv[1:] or sorted(hashes)
if TARGET_VOICE not in voices:
    voices = [TARGET_VOICE] + voices
marked = json.loads(post("/accent", {"texts": TEXTS}))["marked"]
cal = json.load(open(CAL, encoding="utf-8")) if os.path.exists(CAL) else {}
meas = {}
for v in voices:
    rates = []
    for t, mk in zip(TEXTS, marked):
        x, sr = sf.read(io.BytesIO(post("/tts", {"voice": v, "text": t, "stressed": mk})), dtype="float32")
        rates.append(articulation(x, sr, sum(c in VOWELS for c in t)))
    meas[v] = float(np.mean(rates))
    print(f"{v}: k {kcur.get(v, 1.0):.2f}, {meas[v]:.0f} мс/слог ({', '.join(f'{r:.0f}' for r in rates)})", flush=True)
target = meas[TARGET_VOICE]
for v in voices:
    if v == TARGET_VOICE:
        continue
    # Подтягиваем только тех, кто быстрее рассказчика (жалобы были на ускорения), и уже откалиброванных
    # (уточнение). Медленные голоса сохраняют задуманную неспешность персонажа (k до 0,85 по образцу).
    if meas[v] >= target * 0.97 and v not in cal:
        print(f"  {v}: {meas[v]:.0f} мс/слог, не быстрее рассказчика, без поправки")
        continue
    k_new = min(K_RANGE[1], max(K_RANGE[0], kcur.get(v, 1.0) * meas[v] / target))
    cal[v] = {"hash": hashes[v], "k": round(k_new, 3), "ms_per_syl": round(meas[v], 1)}
    print(f"  {v}: {meas[v]:.0f} мс/слог против {target:.0f} у рассказчика, k {kcur.get(v, 1.0):.2f} -> {k_new:.2f}")
cal[TARGET_VOICE] = {"hash": hashes[TARGET_VOICE], "k": 1.0, "ms_per_syl": round(target, 1)}
json.dump(cal, open(CAL, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("записано:", CAL)
