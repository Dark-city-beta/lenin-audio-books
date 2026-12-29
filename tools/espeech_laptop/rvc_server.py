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
import ctypes
import gc
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("OMP_NUM_THREADS", "2")

# Отключаем Windows 11 EcoQoS (P-ядра для диспетчера GPU), 2 потока OpenBLAS/OMP оставляют 14+ потоков Windows/браузеру
try:
    class _POWER_THROTTLING(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
    _k32 = ctypes.windll.kernel32
    _k32.GetCurrentProcess.restype = ctypes.c_void_p
    _k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    _k32.SetPriorityClass.restype = ctypes.c_int
    _k32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    _k32.SetProcessInformation.restype = ctypes.c_int
    _hproc = _k32.GetCurrentProcess()
    _k32.SetPriorityClass(_hproc, 0x00000020)  # NORMAL_PRIORITY_CLASS
    _pt = _POWER_THROTTLING(1, 1, 0)
    _k32.SetProcessInformation(_hproc, 4, ctypes.byref(_pt), ctypes.sizeof(_pt))
except Exception:
    pass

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

LOG = os.path.join(LOGS, "rvc_server.log")
_safe = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")


_log_lock = threading.Lock()
_file_logger = logging.getLogger("rvc_server_file")
_file_logger.setLevel(logging.INFO)
_file_logger.propagate = False
if not _file_logger.handlers:
    _fh = RotatingFileHandler(
        LOG,
        maxBytes=5 * 1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    _fh.setFormatter(logging.Formatter("%(message)s"))
    _file_logger.addHandler(_fh)


def _trim_std_logs(max_bytes: int = 2 * 1024 * 1024, keep_bytes: int = 200 * 1024) -> None:
    for fn in ("rvc_out.log", "rvc_err.log"):
        p = os.path.join(LOGS, fn)
        try:
            if os.path.exists(p) and os.path.getsize(p) > max_bytes:
                with open(p, "rb") as f:
                    f.seek(-keep_bytes, os.SEEK_END)
                    tail = f.read()
                with open(p, "wb") as f:
                    f.write(tail)
        except OSError:
            pass


_trim_std_logs()


def log(msg: str) -> None:
    line = f"{time.strftime('%d.%m %H:%M:%S')} {msg}"
    with _log_lock:
        if getattr(sys.stdout, "isatty", lambda: False)():
            print(line, flush=True)
        _file_logger.info(line)


VC = None  # ленивая инициализация VoiceConverter при первом /convert (экономит ~3.5 ГБ commit RAM в простое)
LOCK = threading.Lock()
IDLE_OFFLOAD_SEC = 300  # выгрузка RVC/HuBERT из VRAM через 5 мин простоя
_last_used = 0.0
# Перевод голоса только в одном постоянном потоке (11.12.2026): каждый запрос HTTP-сервер обрабатывает в новом
# потоке, и PyTorch/CUDA оставлял за каждым таким потоком память (сервер дорос до 6,6 ГБ). Как в espeech_server.py.
GPU_EXEC = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")


def _get_vc():
    global VC
    if VC is None:
        from rvc.infer.infer import VoiceConverter
        VC = VoiceConverter()
    return VC


def _unload_rvc():
    if VC is None:
        return False
    import torch
    changed = bool(
        VC.net_g is not None
        or VC.vc is not None
        or VC.hubert_model is not None
        or VC.loaded_model
        or getattr(VC, "loaded_model_key", None) is not None
    )
    VC.net_g = None
    VC.vc = None
    VC.cpt = None
    VC.hubert_model = None
    VC.last_embedder_model = None
    VC.loaded_model = None
    VC.loaded_model_key = None
    VC.model_path = None
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        try:
            torch.cuda.ipc_collect()
        except Exception:
            pass
    return changed


def _idle_watchdog():
    while True:
        time.sleep(30)
        if _last_used > 0 and (time.time() - _last_used) > IDLE_OFFLOAD_SEC:
            if VC is not None and (VC.net_g is not None or VC.hubert_model is not None) and LOCK.acquire(blocking=False):
                try:
                    if GPU_EXEC.submit(_unload_rvc).result():
                        log(f"простой {IDLE_OFFLOAD_SEC // 60} мин: модели RVC выгружены из VRAM")
                finally:
                    LOCK.release()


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
        global _last_used
        _last_used = time.time()
        last_err = None
        for attempt in range(2):
            try:
                vc_inst = _get_vc()
                if vc_inst.vc is None or vc_inst.net_g is None:
                    vc_inst.loaded_model_key = None
                vc_inst.get_vc(pth, 0)
                if not vc_inst.hubert_model:
                    vc_inst.load_hubert("contentvec")
                    vc_inst.last_embedder_model = "contentvec"
                out = vc_inst.vc.pipeline(model=vc_inst.hubert_model, net_g=vc_inst.net_g, sid=0, audio=a16, pitch=int(pitch),
                                     f0_method="rmvpe", file_index=index if os.path.exists(index) else "",
                                     index_rate=float(index_rate), pitch_guidance=vc_inst.use_f0, volume_envelope=1.0,
                                     version=vc_inst.version, protect=float(protect), f0_autotune=False,
                                     f0_autotune_strength=1.0, proposed_pitch=False, proposed_pitch_threshold=155.0)
                try:
                    import torch
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass
                time.sleep(0.12)
                return np.asarray(out, dtype=np.float32), vc_inst.tgt_sr
            except Exception as e:
                last_err = e
                is_oom = "out of memory" in str(e).lower() or "cuda" in str(e).lower()
                if is_oom:
                    _unload_rvc()
                    if attempt == 0:
                        log(f"{name}: CUDA OOM, очистил VRAM и повторяю попытку...")
                        continue
                raise
        raise last_err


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
            loaded = os.path.basename(os.path.dirname(VC.loaded_model or "")) if VC is not None else None
            return self._json(200, {"ok": True, "models": models(),
                                    "loaded": loaded or None})
        self._json(404, {"error": "нет такого адреса"})

    def do_POST(self):
        try:
            if self.path.startswith("/unload"):
                with LOCK:
                    done = GPU_EXEC.submit(_unload_rvc).result()
                if done:
                    log("выгрузка RVC из VRAM по запросу /unload")
                return self._json(200, {"ok": True, "unloaded": done})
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
    threading.Thread(target=_idle_watchdog, daemon=True).start()
    log(f"сервер RVC слушает http://{HOST}:{PORT} (выгрузка из VRAM через {IDLE_OFFLOAD_SEC // 60} мин простоя), модели: {', '.join(models()) or 'нет'}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

