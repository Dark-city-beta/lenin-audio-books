"""
Сервер RVC для Lenin Audio Books: перекрашивает голос реплики ESpeech моделью RVC (Applio) на видеокарте ноутбука.

Его зовёт только сервер ESpeech (espeech_server.py) для голосов, у которых в образце указана модель "rvc"
(например, орк по озвучке друга: клон орка ESpeech + модель ork_friend). Слушает только 127.0.0.1:8795.
Запуск окружением venv_rvc (свой torch, отдельно от ESpeech): scripts\\rvc_loop.cmd из start_espeech.ps1.

Модели: D:\\tts_lab\\rvc_voices\\<имя>\\model.pth и model.index (index необязателен). Модель и HuBERT (contentvec)
грузятся один раз и держатся в памяти; настройки перевода те же, что в пробах (scripts\\rvc_batch.py):
rmvpe, contentvec, protect 0,33, без смешивания громкости.

API:
  GET  /health   {"ok": true, "models": [...], "loaded": имя}
  POST /convert  {"model", "pitch", "index_rate", "protect", "wav_b64": WAV любой частоты}
                 -> audio/wav (частота модели, моно float32)
"""
import base64
import concurrent.futures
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
from scipy.signal import resample_poly

ROOT = r"D:\tts_lab"
APPLIO = os.path.join(ROOT, "applio")
MODELS = os.path.join(ROOT, "rvc_voices")
LOGS = os.path.join(ROOT, "logs")
HOST, PORT = "127.0.0.1", 8795
os.makedirs(LOGS, exist_ok=True)
os.chdir(APPLIO)  # Applio ищет свои модели (contentvec, rmvpe) от своей папки
sys.path.insert(0, APPLIO)

from rvc.infer.infer import VoiceConverter  # noqa: E402

LOG = os.path.join(LOGS, "rvc_server.log")
_safe = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")


def log(msg: str) -> None:
    line = f"{time.strftime('%d.%m %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


VC = VoiceConverter()
LOCK = threading.Lock()
# Перевод голоса только в одном постоянном потоке (11.12.2026): каждый запрос HTTP-сервер обрабатывает в новом
# потоке, и PyTorch/CUDA оставлял за каждым таким потоком память (сервер дорос до 6,6 ГБ). Как в espeech_server.py.
GPU_EXEC = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")


def models() -> list:
    return sorted(d for d in os.listdir(MODELS) if os.path.isfile(os.path.join(MODELS, d, "model.pth"))) \
        if os.path.isdir(MODELS) else []


def convert(name: str, x: np.ndarray, sr: int, pitch: int, index_rate: float, protect: float):
    if not _safe.match(name) or name not in models():
        raise ValueError(f"нет модели RVC {name!r} в {MODELS}")
    pth = os.path.join(MODELS, name, "model.pth")
    index = os.path.join(MODELS, name, "model.index")
    if x.ndim > 1:
        x = x.mean(axis=1)
    g = np.gcd(16000, sr)
    a16 = resample_poly(x.astype(np.float64), 16000 // g, sr // g).astype(np.float32)
    peak = np.abs(a16).max() / 0.95  # как load_audio_infer + convert_audio в Applio
    if peak > 1:
        a16 /= peak
    with LOCK:
        VC.get_vc(pth, 0)
        if not VC.hubert_model:
            VC.load_hubert("contentvec")
            VC.last_embedder_model = "contentvec"
        out = VC.vc.pipeline(model=VC.hubert_model, net_g=VC.net_g, sid=0, audio=a16, pitch=int(pitch),
                             f0_method="rmvpe", file_index=index if os.path.exists(index) else "",
                             index_rate=float(index_rate), pitch_guidance=VC.use_f0, volume_envelope=1.0,
                             version=VC.version, protect=float(protect), f0_autotune=False,
                             f0_autotune_strength=1.0, proposed_pitch=False, proposed_pitch_threshold=155.0)
        return np.asarray(out, dtype=np.float32), VC.tgt_sr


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

    def do_GET(self):
        if self.path.startswith("/health"):
            return self._json(200, {"ok": True, "models": models(),
                                    "loaded": os.path.basename(os.path.dirname(VC.loaded_model or "")) or None})
        self._json(404, {"error": "нет такого адреса"})

    def do_POST(self):
        try:
            if not self.path.startswith("/convert"):
                return self._json(404, {"error": "нет такого адреса"})
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n).decode("utf-8"))
            x, sr = sf.read(io.BytesIO(base64.b64decode(req["wav_b64"])), dtype="float32")
            t = time.time()
            y, ysr = GPU_EXEC.submit(convert, req["model"], x, sr, req.get("pitch", 0), req.get("index_rate", 0.5),
                                     req.get("protect", 0.33)).result()
            buf = io.BytesIO()
            sf.write(buf, y, ysr, format="WAV", subtype="FLOAT")
            body = buf.getvalue()
            log(f"{req['model']}: {len(x) / sr:.1f} с за {time.time() - t:.1f} с")
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:
            log("ОШИБКА " + traceback.format_exc().replace("\n", " | ")[-800:])
            self._json(500, {"error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    log(f"сервер RVC слушает http://{HOST}:{PORT}, модели: {', '.join(models()) or 'нет'}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
