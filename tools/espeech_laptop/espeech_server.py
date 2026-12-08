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

from f5_tts.infer.utils_infer import infer_process, load_model, load_vocoder, preprocess_ref_audio_text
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
                     "ref_s": sf.info(ref_audio).duration}


# Подобрано 07.12.2026 (scripts\test_floor.py): при границах 0,7-1,2 с модель говорит в обычном темпе
# (0,16-0,24 с на слог), остаток заполняет тишиной; без границы короткие реплики выходили пустыми.
FLOOR = {"base": 0.4, "syl": 0.25, "min": 1.0}


def min_duration(v: dict, markup: str, floor_cfg: dict = None):
    """
    Длительность для коротких реплик. F5 считает её по числу байт текста, и на «Брат?», «Ариман?»
    времени не хватает: реплика выходит пустой или скомканной. Нижняя граница по слогам
    (base + syl на слог, не меньше min); лишнее время модель заполняет тишиной, её обрезаем.
    Для длинных реплик (оценка F5 больше границы) None.
    """
    f = {**FLOOR, **(floor_cfg or {})}
    if len(markup) >= 60:
        return None
    syl = sum(ch in VOWELS for ch in markup)
    est = v["ref_s"] / len(v["ref_text"].encode("utf-8")) * len(markup.encode("utf-8"))
    floor = max(f["min"], f["base"] + f["syl"] * syl)
    return v["ref_s"] + floor if est < floor else None


for fn in sorted(os.listdir(VOICES)):
    if fn.endswith(".json"):
        try:
            _load_voice(fn[:-5])
        except Exception as e:
            log(f"образец {fn}: {e}")
log(f"образцов голосов: {len(_voices)}")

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
                                    "voices": {k: v["hash"] for k, v in _voices.items()}, "stats": _stats})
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
            wav, sr, _ = infer_process(v["ref_audio"], v["ref_text"], markup, MODEL, VOCODER,
                                       show_info=lambda *a: None, progress=None, nfe_step=NFE_STEP, speed=1.0,
                                       fix_duration=min_duration(v, markup, req.get("floor")))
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
        log(f"{name}: {dur:.1f} с звука за {took:.1f} с | {markup[:90]}")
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
