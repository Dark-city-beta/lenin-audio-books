"""
Сервер ESpeech для Lenin Audio Books: синтез на видеокарте ноутбука (RTX 4060).

Слушает только 127.0.0.1:8792. Freeman достаёт до него через обратный ssh-туннель,
который открывает сам ноутбук (start_espeech.ps1), поэтому брандмауэр и права администратора не нужны.

Разметка ударений «гибрид» (её пользователь выбрал на слух 07.12.2026):
  - в словах из двух и более слогов ударение конвейера Lenin (Silero, словари книги и серии,
    правило все/всё): его присылает Freeman в поле "stressed";
  - какие односложные слова выделить во фразе, решает RUAccent (на нём учили ESpeech).

API:
  GET  /health           {"ok": true, "voices": {имя: хэш образца}, ...}
  POST /voice            {"name", "text", "stressed", "wav_b64"}: образец голоса для клонирования
  POST /tts              {"voice", "text", "stressed"} -> audio/wav 48000 Гц моно float32
                         длительность по слогам в темпе рассказчика (см. «Темп»), а не по байтам, как в F5
                         (заголовок X-Markup: итоговая разметка в base64, для лога)
  POST /accent           {"texts": [...]} -> {"marked": [...], "kinds": [[omo|dict|nn, ...], ...]}
                         разметка RUAccent: второе мнение для омографов и словарных слов (Lenin, stress_vote)
"""
import base64
import ctypes
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import soundfile as sf
import torch
import torchaudio


def _sf_load(path, *a, **k):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    return torch.from_numpy(x.T.copy()), sr


torchaudio.load = _sf_load  # torchaudio 2.11 читает через torchcodec, которому нужен FFmpeg

from f5_tts.infer.utils_infer import chunk_text, infer_process, load_model, load_vocoder, preprocess_ref_audio_text
from f5_tts.model import DiT
from huggingface_hub import hf_hub_download
from ruaccent import RUAccent

ROOT = r"D:\tts_lab"
VOICES = os.path.join(ROOT, "voices")
LOGS = os.path.join(ROOT, "logs")
HOST, PORT = "127.0.0.1", 8792
OUT_SR = 48000
NFE_STEP = 48
os.makedirs(VOICES, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

_log_lock = threading.Lock()


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with _log_lock:
        print(line, flush=True)
        with open(os.path.join(LOGS, "espeech_server.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")


# ─── Модели ────────────────────────────────────────────────────────────

t0 = time.time()
REPO = "ESpeech/ESpeech-TTS-1_RL-V2"
MODEL = load_model(DiT, dict(dim=1024, depth=22, heads=16, ff_mult=2, text_dim=512, conv_layers=4),
                   hf_hub_download(REPO, "espeech_tts_rlv2.pt"), vocab_file=hf_hub_download(REPO, "vocab.txt"))
VOCODER = load_vocoder()
ACC = RUAccent()
ACC.load(omograph_model_size="turbo3.1", use_dictionary=True, tiny_mode=False)
GPU = threading.Lock()  # видеокарта одна: синтез строго по очереди
ACC_LOCK = threading.Lock()  # RUAccent общий для /tts и /accent
log(f"модели загружены за {time.time() - t0:.0f} с, устройство {torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU'}")

# ─── Гибридная разметка ────────────────────────────────────────────────

TOK = re.compile(r"[А-Яа-яЁё+]+")
VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")
_VSE_PLUS = re.compile(r"([Вв])с\+е(?![А-Яа-яЁё])")


def accent_info(text: str):
    """Разметка RUAccent и происхождение ударения каждого слова: omo (омограф, решала модель по контексту),
    dict (словарь RUAccent), nn (слова нет в словаре, угадала нейросеть). Для Lenin: второе мнение об ударениях."""
    with ACC_LOCK:
        marked = ACC.process_all(text)
    kinds = []
    for t in TOK.findall(marked):
        w = t.replace("+", "").lower()
        e = w.replace("ё", "е")
        kinds.append("omo" if (w in ACC.omographs or e in ACC.omographs)
                     else "dict" if (w in ACC.accents or e in ACC.accents) else "nn")
    return marked, kinds


def hybrid(text: str, stressed: str) -> str:
    """Многосложные слова из stressed (Lenin), односложные как решил RUAccent."""
    with ACC_LOCK:
        rua = _VSE_PLUS.sub(r"\1се", ACC.process_all(text))
    sil = TOK.findall(stressed)
    ms = list(TOK.finditer(rua))
    if len(ms) != len(sil):
        log(f"  разметка: разное число слов ({len(ms)}/{len(sil)}), беру ударения Lenin")
        return _VSE_PLUS.sub(r"\1се", stressed)
    out, last = [], 0
    for m, s in zip(ms, sil):
        if sum(ch in VOWELS for ch in s) > 1:
            out += [rua[last:m.start()], s]
            last = m.end()
    return "".join(out) + rua[last:]


# ─── Образцы голосов ───────────────────────────────────────────────────

_voices = {}  # имя -> {"hash", "ref_audio", "ref_text"}
_safe = re.compile(r"[^A-Za-z0-9_.-]")


def _load_voice(name: str) -> None:
    meta = json.load(open(os.path.join(VOICES, name + ".json"), encoding="utf-8"))
    ref_audio, ref_text = preprocess_ref_audio_text(os.path.join(VOICES, name + ".wav"),
                                                    hybrid(meta["text"], meta["stressed"]), show_info=lambda *a: None)
    _voices[name] = {"hash": meta["hash"], "ref_audio": ref_audio, "ref_text": ref_text,
                     "ref_s": sf.info(ref_audio).duration, "k": voice_k(ref_audio, ref_text)}


# ─── Темп ──────────────────────────────────────────────────────────────
# F5 сам темпа не знает: длительность реплики он берёт пропорционально числу БАЙТ текста, а темп копирует
# с образца голоса. Отсюда скачки скорости (найдено 08.12.2026 по книге 14): короткие и средние реплики
# выходили на 10-20% быстрее длинных абзацев, персонаж с быстрым образцом (eugene) в 1,5 раза быстрее
# рассказчика. Теперь длительность каждой реплики (и каждого куска длинного абзаца) задаётся по слогам
# и паузам на знаках препинания, одинаково для всех голосов. Коэффициенты сняты с длинных абзацев
# рассказчика ru_alexandr в книге 14 (ошибка модели 2%), то есть привычный темп повествования
# сохраняется, а всё остальное подтягивается к нему. tail: тишина в начале и конце, которую F5 оставляет
# в любом куске (около 0,6 с; начало обрезается, конец обрезает Lenin).
TEMPO = {"syl": 0.171, "comma": 0.090, "stop": 0.213, "tail": 0.6}
_STOP_IN = re.compile(r"[.!?…]+(?=\s)")
_COMMA_IN = re.compile(r"[,;:]|\s[–—-]\s")
CROSS_FADE = 0.15  # как у F5 между кусками длинного абзаца

# Нижняя граница для совсем коротких реплик («Брат?», «Нет!»): меньше 1 с F5 выдаёт пустоту или
# скомканный звук (scripts\test_floor.py, 07.12.2026). Лишнее время модель заполняет тишиной, её обрезаем.
FLOOR = {"min": 1.0}


def speech_seconds(markup: str, tempo: dict = None, k: float = 1.0) -> float:
    """Сколько должен длиться кусок текста в темпе рассказчика (без ведущей и хвостовой тишины).
    k: темп голоса относительно рассказчика (меньше 1 = медленнее)."""
    t = {**TEMPO, **(tempo or {})}
    plain = markup.replace("+", "")
    inner = plain.rstrip(" .!?…»\"")
    return (t["syl"] * sum(ch in VOWELS for ch in plain) + t["comma"] * len(_COMMA_IN.findall(inner))
            + t["stop"] * len(_STOP_IN.findall(inner))) / k


# Темп образца рассказчика ru_alexandr (40 слогов эталонной фразы за 7,4 с речи). Образцы других голосов
# читают ту же фразу от 0,69 (ru_ramilia) до 1,25 (eugene) этого темпа. Персонаж сохраняет часть своей
# манеры: медленные голоса говорят чуть медленнее рассказчика (не меньше 0,85), а быстрее рассказчика
# не говорит никто: именно ускорения резали слух.
NARRATOR_RATE = 5.41
VOICE_K = (0.85, 1.0)


def voice_k(ref_audio: str, ref_text: str) -> float:
    x, sr = sf.read(ref_audio, dtype="float32")
    x = x if x.ndim == 1 else x.mean(axis=1)
    sp = speech_len(x, sr)
    rate = sum(ch in VOWELS for ch in ref_text.replace("+", "")) / sp if sp else NARRATOR_RATE
    return min(VOICE_K[1], max(VOICE_K[0], rate / NARRATOR_RATE))


def target_duration(v: dict, chunk: str, floor_cfg: dict = None, tempo: dict = None, scale: float = 1.0) -> float:
    """fix_duration для F5: образец + речь в темпе голоса (scale: поправка второй попытки)
    + тишина по краям, не меньше нижней границы."""
    t = {**TEMPO, **(tempo or {})}
    f = {**FLOOR, **(floor_cfg or {})}
    return v["ref_s"] + max(f["min"], speech_seconds(chunk, t, v.get("k", 1.0)) * scale + t["tail"])


def speech_len(x: np.ndarray, sr: int) -> float:
    """Длительность речи без тишины по краям (окна 20 мс громче 3% пика)."""
    win = int(sr * 0.02)
    if len(x) < win:
        return 0.0
    en = np.sqrt((x[: len(x) // win * win].reshape(-1, win) ** 2).mean(axis=1))
    act = np.nonzero(en > max(0.01, en.max() * 0.03))[0]
    return (act[-1] - act[0] + 1) * 0.02 if len(act) else 0.0


# Короткие куски F5 иногда проговаривает быстрее заданного и оставляет больше тишины (проверка 08.12.2026:
# реплики 5-15 слогов до 1,28 раза быстрее нормы). Если темп ушёл дальше этого допуска, кусок генерируется
# ещё раз с поправленной длительностью, и берётся вариант ближе к норме.
TEMPO_TOL = 0.08


def _infer_chunk(v: dict, ch: str, floor_cfg: dict, tempo: dict):
    want = speech_seconds(ch, tempo, v.get("k", 1.0))
    best = None
    scale = 1.0
    for attempt in range(2):
        wav, sr, _ = infer_process(v["ref_audio"], v["ref_text"], ch, MODEL, VOCODER,
                                   show_info=lambda *a: None, progress=None, nfe_step=NFE_STEP, speed=1.0,
                                   fix_duration=target_duration(v, ch, floor_cfg, tempo, scale))
        wav = np.asarray(wav, dtype=np.float32)
        sp = speech_len(wav, sr)
        ratio = want / sp if sp > 0 else 1.0
        if best is None or abs(ratio - 1) < abs(best[2] - 1):
            best = (wav, sr, ratio)
        # Совсем короткие («Нет!», «Брат?»): там правит нижняя граница, темп не мерим
        if want < 0.8 or abs(ratio - 1) <= TEMPO_TOL:
            break
        scale = min(1.5, max(0.7, ratio))
    return best


def synth_markup(v: dict, markup: str, floor_cfg: dict = None, tempo: dict = None):
    """Синтез с темпом по слогам. Длинный абзац режется на куски так же, как в F5 (по предложениям,
    не длиннее ~30 с вместе с образцом), но длительность каждому куску своя, по его слогам,
    а не доля по байтам. Куски сшиваются с перекрытием 0,15 с, как в F5."""
    max_chars = int(len(v["ref_text"].encode("utf-8")) / v["ref_s"] * (30 - v["ref_s"]))
    chunks = chunk_text(markup, max_chars=max_chars) or [markup]
    waves, sr, ratios = [], 24000, []
    for ch in chunks:
        wav, sr, ratio = _infer_chunk(v, ch, floor_cfg, tempo)
        waves.append(wav)
        ratios.append(ratio)
    out = waves[0]
    n = int(CROSS_FADE * sr)
    for w in waves[1:]:
        k = min(n, len(out), len(w))
        if k <= 0:
            out = np.concatenate([out, w])
            continue
        mid = out[-k:] * np.linspace(1, 0, k, dtype=np.float32) + w[:k] * np.linspace(0, 1, k, dtype=np.float32)
        out = np.concatenate([out[:-k], mid, w[k:]])
    return out, sr, len(chunks), max(ratios, key=lambda r: abs(r - 1))




for fn in sorted(os.listdir(VOICES)):
    if fn.endswith(".json"):
        try:
            _load_voice(fn[:-5])
        except Exception as e:
            log(f"образец {fn}: {e}")
log(f"образцов голосов: {len(_voices)}; темп к рассказчику: "
    + ", ".join(f"{k} {v['k']:.2f}" for k, v in sorted(_voices.items()) if v["k"] < 0.995))

# ─── Не засыпать, пока идёт озвучка ────────────────────────────────────

_last_request = 0.0


def _keep_awake() -> None:
    """Пока запросы идут (и 10 минут после), Windows не уводит ноутбук в сон. Прав администратора не нужно."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    busy = False
    while True:
        want = time.time() - _last_request < 600
        if want != busy:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0))
            busy = want
            log("озвучка идёт: сон отключён" if want else "простой 10 минут: сон снова разрешён")
        time.sleep(20)


threading.Thread(target=_keep_awake, daemon=True).start()

# ─── HTTP ──────────────────────────────────────────────────────────────

_stats = {"lines": 0, "audio_s": 0.0, "synth_s": 0.0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        if self.path.startswith("/health"):
            return self._json(200, {"ok": True, "model": REPO, "nfe_step": NFE_STEP, "sample_rate": OUT_SR,
                                    "voices": {k: v["hash"] for k, v in _voices.items()}, "stats": _stats,
                                    "tempo": dict(TEMPO, voice_k={k: round(v["k"], 2) for k, v in _voices.items()})})
        self._json(404, {"error": "нет такого адреса"})

    def do_POST(self):
        global _last_request
        _last_request = time.time()
        try:
            req = self._body()
            if self.path.startswith("/voice"):
                return self._voice(req)
            if self.path.startswith("/tts"):
                return self._tts(req)
            if self.path.startswith("/accent"):
                out = [accent_info(t) for t in req.get("texts", [])]
                return self._json(200, {"marked": [m for m, _ in out], "kinds": [k for _, k in out]})
            self._json(404, {"error": "нет такого адреса"})
        except Exception as e:
            log("ОШИБКА " + traceback.format_exc().replace("\n", " | ")[-800:])
            self._json(500, {"error": f"{type(e).__name__}: {e}"})

    def _voice(self, req: dict) -> None:
        name = _safe.sub("_", req["name"])[:60]
        wav = base64.b64decode(req["wav_b64"])
        h = hashlib.sha256(wav + req["text"].encode("utf-8")).hexdigest()[:16]
        with open(os.path.join(VOICES, name + ".wav"), "wb") as f:
            f.write(wav)
        json.dump({"text": req["text"], "stressed": req["stressed"], "hash": h},
                  open(os.path.join(VOICES, name + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
        with GPU:
            _load_voice(name)
        log(f"образец голоса {name}: {sf.info(io.BytesIO(wav)).duration:.1f} с, {_voices[name]['ref_text']!r}")
        self._json(200, {"ok": True, "hash": h})

    def _tts(self, req: dict) -> None:
        name = _safe.sub("_", req["voice"])[:60]
        if name not in _voices:
            return self._json(404, {"error": f"нет образца голоса {name}"})
        v = _voices[name]
        t1 = time.time()
        with GPU:
            markup = hybrid(req["text"], req.get("stressed") or req["text"])
            wav, sr, n_chunks, tempo_x = synth_markup(v, markup, req.get("floor"), req.get("tempo"))
        x = torch.from_numpy(np.asarray(wav, dtype=np.float32))
        x = torchaudio.functional.resample(x, sr, OUT_SR).numpy()
        # Тишина в начале длиннее 50 мс: паузы между репликами расставляет Lenin
        above = np.nonzero(np.abs(x) > 0.01)[0]
        if len(above):
            x = x[max(0, above[0] - int(OUT_SR * 0.05)):]
        buf = io.BytesIO()
        sf.write(buf, x, OUT_SR, format="WAV", subtype="FLOAT")
        took, dur = time.time() - t1, len(x) / OUT_SR
        _stats["lines"] += 1
        _stats["audio_s"] += dur
        _stats["synth_s"] += took
        log(f"{name}: {dur:.1f} с звука за {took:.1f} с, кусков {n_chunks}, темп x{tempo_x:.2f} | {markup[:90]}")
        body = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Markup", base64.b64encode(markup.encode("utf-8")).decode("ascii"))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"сервер ESpeech слушает http://{HOST}:{PORT}")
    srv.serve_forever()
