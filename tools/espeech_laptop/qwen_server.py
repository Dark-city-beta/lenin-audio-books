"""
Сервер Qwen3-TTS с ударениями для Lenin Audio Books: реплики голосов типажей (космодесантник, комиссар...).

Модель siriusfreak/qwen3-tts-12hz-1.7b-ru-stress-cf: Qwen3-TTS Base 1.7B, дообученный на русские ударения, знак
U+0301 после ударной гласной соблюдает (проба 12.12.2026: на слух владельца верно все 20 слов словаря у двух голосов).
Разметку делает Lenin так же, как для ESpeech (словари вселенной, омографы, Silero): «+» перед ударной гласной.
Здесь «+а» -> «а» + U+0301, «+ё» -> «ё».

Его зовёт только сервер ESpeech (espeech_server.py) для голосов, у которых в образце указано "qwen".
Слушает только 127.0.0.1:8796. Запуск окружением venv_qwen: scripts\\qwen_loop.cmd из start_espeech.ps1.

Память (урок утечки 11.12.2026, см. espeech_server.py): всё, что трогает torch/CUDA, идёт в одном постоянном потоке
GPU_EXEC; потоки HTTP только разбирают запрос, ждут и упаковывают WAV (numpy/scipy). Образцы голосов готовятся один раз
и хранятся в ограниченном словаре. После каждого запроса кэш видеопамяти отдаётся (ESpeech и RVC в других процессах).
Реплики и куски длинных реплик идут в модель по одному (пачка быстрее вдвое, но меняет расчёт и на слух хуже, см. _generate).
Утечки нет (13.12.2026, qwen_leak_probe.py, 400 реплик: +0,06 МБ на реплику в пределах шума, дескрипторы и потоки
не растут, видеопамять стоит). Выделенная память процесса (private) на Windows включает и его видеопамять (драйвер
WDDM засчитывает её, чтобы мочь выгрузить): из ~7,9 ГБ около 4,2 ГБ это модель на видеокарте, оперативки 0,2-1,6 ГБ.

API:
  GET  /health  {"ok", "model", "revision", "voices": {имя: хэш}, "stats", "vram_mib"}
  POST /voice   {"name", "text", "wav_b64", "hash"}  ->  {"ok", "hash", "rate"}
  POST /tts     {"items": [{"voice", "stressed", "seed"?, "chunk"?}]}
                ->  {"items": [{"wav_b64": WAV 48 кГц PCM16 или null, "sec", "tries", "error"?}]}
                "chunk": длина куска в знаках, 0 = реплика целиком одним дублем; без него CHUNK_CHARS.
                Целиком нет стыков: каждый кусок это отдельный дубль, и на стыке меняются высота и манера
                (владелец 14.12.2026 услышал «склейку из 2 голосов» в абзацах рассказчика).
                404 {"missing": [имена]}, если образца голоса нет (сервер ESpeech передаёт его и повторяет)
"""
import base64
import collections
import concurrent.futures
import ctypes
import gc
import hashlib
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

# Отключаем Windows 11 EcoQoS (чтобы диспетчер GPU не зажимался на медленных E-ядрах),
# но держим OPENBLAS/OMP = 2 потока, оставляя 14+ потоков CPU свободными для Windows и браузера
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
    _pt = _POWER_THROTTLING(1, 1, 0)  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED = OFF
    _k32.SetProcessInformation(_hproc, 4, ctypes.byref(_pt), ctypes.sizeof(_pt))
except Exception:
    pass

# OPENBLAS_NUM_THREADS=1 проверено 13.12.2026 и НЕ включено: резерв выделенной памяти меньше на 1,1 ГБ (буферы
# OpenBLAS на 16 потоков, это не оперативка), но синтез медленнее в 2 парах прогонов из 3, в среднем на 7%
# (qwen_ab_bench.py: x0,697 против x0,749).

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

ROOT = r"D:\tts_lab"
LOGS = os.path.join(ROOT, "logs")
HOST, PORT = "127.0.0.1", 8796
REPO = "siriusfreak/qwen3-tts-12hz-1.7b-ru-stress-cf"
REVISION = "c16b3af3db3095120efc1ebb73f6522442bcb3b1"
SNAP = os.path.join(ROOT, "hf", "hub", "models--" + REPO.replace("/", "--"), "snapshots", REVISION)
OUT_SR = 48000
CHUNK_CHARS = 250    # длинная реплика режется по предложениям на куски не длиннее этого
CHUNK_PAUSE = 0.30   # пауза между кусками одной реплики, с
TRIES = 3            # попыток на кусок, если длина звука не похожа на длину текста
LEN_OK = (0.45, 2.2) # допустимое отношение длины речи к ожидаемой по слогам и темпу образца
MAX_VOICES = 24      # образцов в памяти (самые давние выпадают)
IDLE_OFFLOAD_SEC = 300  # через 5 мин простоя выгружаем модель из VRAM (при новом запросе вернётся сама)
MIN_COMMIT_GB = 4.0     # минимум свободной виртуальной памяти Windows перед загрузкой Qwen (защита от 1455)
THERMAL_WARM_C = 74     # >= 74 C: снижаем потолок батча до 2 и паузу до 2.0 с
THERMAL_HOT_C = 78      # >= 78 C: переходим на batch=1 и паузу 4.0 с
THERMAL_CRIT_C = 81     # >= 81 C: пауза остывания до THERMAL_RESUME_C (запас ~10-15 C до отсечки EC)
THERMAL_RESUME_C = 74
THERMAL_MAX_WAIT_S = 90
BASE_BATCH_PAUSE_S = 0.5
VOW = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
os.makedirs(LOGS, exist_ok=True)

_log_lock = threading.Lock()
_file_logger = logging.getLogger("qwen_server_file")
_file_logger.setLevel(logging.INFO)
_file_logger.propagate = False
if not _file_logger.handlers:
    _fh = RotatingFileHandler(
        os.path.join(LOGS, "qwen_server.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    _fh.setFormatter(logging.Formatter("%(message)s"))
    _file_logger.addHandler(_fh)


def _trim_std_logs(max_bytes: int = 2 * 1024 * 1024, keep_bytes: int = 200 * 1024) -> None:
    """Обрезает qwen_out.log / qwen_err.log, если они разрослись сверх 2 МБ."""
    for fn in ("qwen_out.log", "qwen_err.log"):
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
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with _log_lock:
        if getattr(sys.stdout, "isatty", lambda: False)():
            print(line, flush=True)
        _file_logger.info(line)


# ─── Видеокарта: один постоянный поток ─────────────────────────────────

GPU_EXEC = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")


def on_gpu(fn, *a, **k):
    """Выполнить fn в постоянном потоке видеокарты и дождаться результата."""
    return GPU_EXEC.submit(fn, *a, **k).result()


_g = {}  # torch и модель живут только в потоке GPU_EXEC
_gpu_busy = threading.Lock()
_last_activity = 0.0


def _avail_commit_gb() -> float:
    """Свободная виртуальная память (RAM + файл подкачки) в ГБ, чтобы не упираться в os error 1455."""
    try:
        class _MEMSTAT(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MEMSTAT()
        st.dwLength = ctypes.sizeof(st)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullAvailPageFile / (1024 ** 3)
    except Exception:
        pass
    return 99.0


def _load():
    avail = _avail_commit_gb()
    if avail < MIN_COMMIT_GB:
        raise MemoryError(
            f"Недостаточно свободной виртуальной памяти Windows для Qwen ({avail:.1f} ГБ < {MIN_COMMIT_GB:.1f} ГБ)"
        )
    import torch
    from qwen_tts import Qwen3TTSModel
    t0 = time.time()
    _g["torch"] = torch
    try:
        _g["model"] = Qwen3TTSModel.from_pretrained(
            SNAP, device_map="cuda:0", dtype=torch.bfloat16,
            attn_implementation="sdpa", low_cpu_mem_usage=True,
        )
    except Exception:
        _g["model"] = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        raise
    return time.time() - t0, torch.cuda.get_device_name(0)


def _ensure_loaded():
    if _g.get("model") is None:
        took, dev = _load()
        _state["vram"] = _vram_mib()
        log(f"модель Qwen подгружена в VRAM по запросу за {took:.1f} с ({dev}), видеопамять {_state['vram']}")


def _unload_model():
    if _g.get("model") is None:
        return False
    _g["model"] = None
    with _voices_lock:
        _voices.clear()
    gc.collect()
    torch = _g.get("torch")
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()
        try:
            torch.cuda.ipc_collect()
        except Exception:
            pass
    _state["vram"] = _vram_mib() if torch is not None else {"allocated": 0, "reserved": 0}
    return True


def _vram_mib():
    torch = _g.get("torch")
    if torch is None or not torch.cuda.is_available():
        return {"allocated": 0, "reserved": 0}
    return {"allocated": int(torch.cuda.memory_allocated() / 2**20), "reserved": int(torch.cuda.memory_reserved() / 2**20)}


def _process_commit_gb() -> float:
    """Текущий commit (PrivateUsage) этого процесса на Windows в ГБ."""
    try:
        class _PMC_EX(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]
        pmc = _PMC_EX()
        pmc.cb = ctypes.sizeof(pmc)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        hproc = k32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
            return max(pmc.PrivateUsage, pmc.PagefileUsage) / (1024 ** 3)
    except Exception:
        pass
    return 0.0


def _idle_watchdog():
    while True:
        time.sleep(30)
        if _g.get("model") is not None and _last_activity > 0 and (time.time() - _last_activity) > IDLE_OFFLOAD_SEC:
            if _gpu_busy.acquire(blocking=False):
                should_restart = False
                try:
                    if _g.get("model") is not None and (time.time() - _last_activity) > IDLE_OFFLOAD_SEC:
                        if on_gpu(_unload_model):
                            _trim_std_logs()
                            commit_gb = _process_commit_gb()
                            log(f"простой {IDLE_OFFLOAD_SEC // 60} мин: модель Qwen выгружена из VRAM ({_state['vram']}), commit={commit_gb:.2f} ГБ")
                            if commit_gb > 2.5:
                                log("сброс commit-арены Windows: мягкий перезапуск qwen_server через qwen_loop.cmd")
                                should_restart = True
                finally:
                    _gpu_busy.release()
                if should_restart:
                    os._exit(0)


# ─── Текст ─────────────────────────────────────────────────────────────

_plus = re.compile(rf"\+([{VOW}])")


def to_model_text(stressed: str) -> str:
    """«+» перед гласной (разметка Lenin) -> знак ударения после неё; у «ё» знак не нужен."""
    t = stressed.replace("+ё", "ё").replace("+Ё", "Ё")
    return _plus.sub(lambda m: m.group(1) + "\u0301", t).replace("+", "")


def syllables(text: str) -> int:
    return sum(ch in VOW for ch in text)


_sent = re.compile(r"(?<=[.!?…])\s+")


def chunks(text: str, size: int = CHUNK_CHARS) -> list:
    """Куски не длиннее size по границам предложений (предложение длиннее режется по запятым); size 0: целиком."""
    if size <= 0:
        return [text.strip()]
    parts = []
    for s in _sent.split(text.strip()):
        while len(s) > size:
            cut = s.rfind(", ", 0, size)
            cut = cut + 1 if cut > size // 3 else size
            parts.append(s[:cut].strip())
            s = s[cut:].strip()
        if s:
            parts.append(s)
    out = []
    for p in parts:
        if out and len(out[-1]) + 1 + len(p) <= size:
            out[-1] += " " + p
        else:
            out.append(p)
    return out or [text]


# ─── Звук (numpy, любой поток) ─────────────────────────────────────────

def speech_bounds(x: np.ndarray, sr: int, thr: float = 0.008):
    above = np.nonzero(np.abs(x) > thr)[0]
    return (int(above[0]), int(above[-1])) if len(above) else (0, 0)


def speech_seconds(x: np.ndarray, sr: int) -> float:
    a, b = speech_bounds(x, sr)
    return (b - a) / sr


def trim(x: np.ndarray, sr: int, pre: float = 0.05, post: float = 0.08) -> np.ndarray:
    """Тишину по краям до 50 мс в начале и 80 мс в конце, плавный Hann-фейд 20 мс против щелчков на склейках."""
    a, b = speech_bounds(x, sr)
    if b <= a:
        return x[:0]
    y = x[max(0, a - int(sr * pre)):min(len(x), b + int(sr * post))].copy()
    fade = min(int(sr * 0.02), len(y) // 4)
    if fade > 0:
        w = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade, dtype=np.float32)))
        y[:fade] *= w
        y[-fade:] *= w[::-1]
    return y


def wav_b64(x: np.ndarray, sr: int) -> str:
    buf = io.BytesIO()
    sf.write(buf, np.clip(x, -1.0, 1.0), sr, format="WAV", subtype="PCM_16")
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ─── Голоса ────────────────────────────────────────────────────────────

_voices = collections.OrderedDict()  # имя -> {"hash", "prompt", "rate"}; prompt создаётся и живёт в потоке GPU
_voices_lock = threading.Lock()


def _make_prompt(wav: np.ndarray, sr: int, text: str):
    _ensure_loaded()
    return _g["model"].create_voice_clone_prompt(ref_audio=(wav, sr), ref_text=text)


def add_voice(name: str, text: str, wav_bytes: bytes, h: str) -> float:
    x, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    prompt = on_gpu(_make_prompt, x, sr, text)
    span = speech_seconds(x, sr)
    rate = syllables(text) / span if span > 0.5 else 5.0  # слогов в секунду у образца: Qwen держит его темп
    with _voices_lock:
        _voices[name] = {"hash": h, "prompt": prompt, "rate": rate}
        _voices.move_to_end(name)
        while len(_voices) > MAX_VOICES:
            _voices.popitem(last=False)
    return rate


# ─── Синтез ────────────────────────────────────────────────────────────

def _calc_max_tokens(expect_sec: float) -> int:
    """Жёсткий потолок токенов кодека (12.5 Гц): не даёт зависшему <EOS> раздуть KV-кэш сверх 8 ГБ VRAM."""
    return max(96, min(600, int(max(expect_sec, 0.5) * 12.5 * 2.4) + 64))


def _generate(text: str, prompt, seed: int, max_tokens: int = 600):
    """Один кусок в потоке GPU: float32 24 кГц (non_streaming_mode=True, с защитой max_new_tokens)."""
    _ensure_loaded()
    torch = _g["torch"]
    with torch.inference_mode():
        torch.manual_seed(seed)
        wavs, sr = _g["model"].generate_voice_clone(
            text=[text], language=["Russian"], voice_clone_prompt=[prompt],
            non_streaming_mode=True, max_new_tokens=int(max_tokens),
        )
        return np.asarray(wavs[0], dtype=np.float32), sr


def _generate_batch(texts: list, prompts: list, seed: int, max_tokens: int = 600):
    """Безопасный батч 2-3 реплик одного голоса близкой длины на GPU с автооткатом при OOM."""
    _ensure_loaded()
    torch = _g["torch"]
    n = len(texts)
    if n == 1:
        w, sr = _generate(texts[0], prompts[0], seed, max_tokens=max_tokens)
        return [(w, sr)]
    try:
        with torch.inference_mode():
            torch.manual_seed(seed)
            wavs, sr = _g["model"].generate_voice_clone(
                text=texts, language=["Russian"] * n, voice_clone_prompt=prompts,
                non_streaming_mode=True, max_new_tokens=int(max_tokens),
            )
            return [(np.asarray(w, dtype=np.float32), sr) for w in wavs]
    except RuntimeError as e:
        if "out of memory" in str(e).lower() or "cuda" in str(e).lower():
            log(f"batch={n} не влез в VRAM ({e}), очищаю кэш и доделываю по 1 реплике")
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            return [_generate(t, p, seed + idx, max_tokens=max_tokens) for idx, (t, p) in enumerate(zip(texts, prompts))]
        raise


_nvml_state = {"inited": False, "lib": None, "handle": None}
_nvml_lock = threading.Lock()


def _gpu_temp_c() -> int:
    """Читает реальную температуру GPU через системную nvml.dll за <1 мс (0 при недоступности)."""
    with _nvml_lock:
        if not _nvml_state["inited"]:
            _nvml_state["inited"] = True
            try:
                lib = ctypes.WinDLL("nvml.dll")
                if lib.nvmlInit_v2() == 0:
                    h = ctypes.c_void_p()
                    if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) == 0:
                        _nvml_state["lib"] = lib
                        _nvml_state["handle"] = h
            except Exception:
                pass
        lib, h = _nvml_state["lib"], _nvml_state["handle"]
        if lib is None or h is None:
            return 0
        try:
            t = ctypes.c_uint()
            if lib.nvmlDeviceGetTemperature(h, 0, ctypes.byref(t)) == 0:
                return int(t.value)
        except Exception:
            pass
        return 0


def _thermal_policy() -> tuple:
    """Термо-круиз-контроль GPU: при >= 81 C ждёт остывания до <= 74 C. Возвращает (max_batch, pause_s, temp_c)."""
    temp = _gpu_temp_c()
    if temp >= THERMAL_CRIT_C:
        log(f"термоконтроль: GPU {temp} C >= {THERMAL_CRIT_C} C, пауза остывания до <= {THERMAL_RESUME_C} C...")
        try:
            on_gpu(_release)
        except Exception:
            pass
        t0 = time.time()
        while (time.time() - t0) < THERMAL_MAX_WAIT_S:
            time.sleep(3.0)
            temp = _gpu_temp_c()
            if temp == 0 or temp <= THERMAL_RESUME_C:
                break
        log(f"термоконтроль: пауза завершена за {time.time() - t0:.0f} с, GPU {temp} C")
    if temp >= THERMAL_HOT_C:
        return 1, 4.0, temp
    if temp >= THERMAL_WARM_C:
        return 2, 2.0, temp
    return 3, BASE_BATCH_PAUSE_S, temp


def _pack_gpu_batches(todo: list, max_batch: int = 3) -> list:
    """Пакует реплики одного голоса близкой длины в безопасные батчи (с учётом max_batch от термоконтроля)."""
    max_batch = max(1, min(3, int(max_batch)))
    if len(todo) <= 1 or max_batch <= 1:
        return [[jb] for jb in todo]
    by_voice = collections.OrderedDict()
    for jb in todo:
        by_voice.setdefault(jb["voice"], []).append(jb)
    batches = []
    for _, vjobs in by_voice.items():
        vjobs.sort(key=lambda j: len(j["text"]))
        cur = []
        for jb in vjobs:
            clen = len(jb["text"])
            if clen > 340:
                if cur:
                    batches.append(cur)
                    cur = []
                batches.append([jb])
                continue
            if not cur:
                cur = [jb]
                continue
            min_l = max(1, len(cur[0]["text"]))
            max_l = max(len(x["text"]) for x in cur + [jb])
            eff_limit = min(max_batch, 3 if max_l <= 200 else 2)
            if len(cur) < eff_limit and (max_l / min_l) <= 1.65:
                cur.append(jb)
            else:
                batches.append(cur)
                cur = [jb]
        if cur:
            batches.append(cur)
    return batches


def _release():
    _g["torch"].cuda.empty_cache()  # отдать неиспользуемую видеопамять: ESpeech и RVC в других процессах
    return _vram_mib()


_state = {"vram": None}  # видеопамять после последнего запроса: /health не ждёт поток видеокарты


def synth_items(items: list) -> list:
    """items: [{"voice", "stressed", "seed"?, "chunk"?}] -> [{"x": float32 48 кГц, "tries", "sec"} или {"error"}]."""
    jobs = []  # (номер реплики, номер куска, голос, текст модели, ожидаемая длина речи)
    for i, it in enumerate(items):
        v = _voices[it["voice"]]
        size = CHUNK_CHARS if it.get("chunk") is None else int(it["chunk"])
        for j, ch in enumerate(chunks(to_model_text(it["stressed"]), size)):
            jobs.append({"i": i, "j": j, "voice": it["voice"], "text": ch, "prompt": v["prompt"][0],
                         "expect": max(0.4, syllables(ch) / v["rate"]), "seed": int(it.get("seed") or 0),
                         "best": None, "score": None, "tries": 0})
    todo = list(jobs)
    last_pause_s = BASE_BATCH_PAUSE_S
    for rnd in range(TRIES):
        if not todo:
            break
        max_b, pause_s, _ = _thermal_policy()
        last_pause_s = pause_s
        batches = _pack_gpu_batches(todo, max_batch=max_b)
        for bi, batch in enumerate(batches):
            if bi > 0:
                _, pause_s, _ = _thermal_policy()
                last_pause_s = pause_s
            max_tok = _calc_max_tokens(max(jb["expect"] for jb in batch))
            if len(batch) == 1:
                jb = batch[0]
                key = f"{jb['text']}|{rnd}|{jb['seed']}"
                seed = int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)
                results = [on_gpu(_generate, jb["text"], jb["prompt"], seed, max_tok)]
            else:
                key = "|".join(f"{jb['text']}:{jb['seed']}" for jb in batch) + f"|{rnd}"
                seed = int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)
                results = on_gpu(
                    _generate_batch,
                    [jb["text"] for jb in batch],
                    [jb["prompt"] for jb in batch],
                    seed,
                    max_tok,
                )
            for jb, (w, sr) in zip(batch, results):
                jb["tries"] += 1
                ratio = speech_seconds(w, sr) / jb["expect"]
                score = abs(np.log(max(ratio, 1e-3)))
                if jb["best"] is None or score < jb["score"]:
                    jb["best"], jb["score"], jb["ratio"], jb["sr"] = w, score, ratio, sr
            del results
            if bi + 1 < len(batches):
                time.sleep(pause_s)  # пауза охлаждения и уступка кванта DWM Windows между батчами
        todo = [jb for jb in todo if not (LEN_OK[0] <= jb["ratio"] <= LEN_OK[1])]
    _state["vram"] = on_gpu(_release)
    _state["pause_s"] = last_pause_s
    out = []
    for i in range(len(items)):
        parts = sorted((jb for jb in jobs if jb["i"] == i), key=lambda jb: jb["j"])
        sr = parts[0]["sr"]
        pause = np.zeros(int(sr * CHUNK_PAUSE), dtype=np.float32)
        segs = []
        for k, jb in enumerate(parts):
            seg = trim(jb["best"], sr)
            if k:
                segs.append(pause)
            segs.append(seg)
        x = np.concatenate(segs) if segs else np.zeros(0, dtype=np.float32)
        x = resample_poly(x, OUT_SR // 8000, sr // 8000).astype(np.float32) if sr != OUT_SR else x
        bad = [round(jb["ratio"], 2) for jb in parts if not (LEN_OK[0] <= jb["ratio"] <= LEN_OK[1])]
        out.append({"x": x, "tries": max(jb["tries"] for jb in parts), "chunks": len(parts),
                    "ratio": [round(jb["ratio"], 2) for jb in parts], "suspect": bad})
        for jb in parts:
            jb["best"] = None  # не держать звук дольше ответа
    return out


# ─── HTTP ──────────────────────────────────────────────────────────────

_stats = {"lines": 0, "audio_s": 0.0, "synth_s": 0.0, "retries": 0, "suspect": 0}
_stats_lock = threading.Lock()
_safe = re.compile(r"[^A-Za-z0-9_.-]")  # как в espeech_server.py


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        if self.path.startswith("/health"):
            with _voices_lock:
                voices = {k: v["hash"] for k, v in _voices.items()}
            return self._json(200, {"ok": True, "model": REPO, "revision": REVISION, "sample_rate": OUT_SR,
                                    "loaded": _g.get("model") is not None, "gpu_temp_c": _gpu_temp_c(),
                                    "voices": voices, "stats": _stats, "vram_mib": _state["vram"]})
        self._json(404, {"error": "нет такого адреса"})

    def do_POST(self):
        global _last_activity
        try:
            req = self._body()
            if self.path.startswith("/unload"):
                with _gpu_busy:
                    done = on_gpu(_unload_model)
                return self._json(200, {"ok": True, "unloaded": done, "vram_mib": _state["vram"]})
            _last_activity = time.time()
            if self.path.startswith("/voice"):
                name = _safe.sub("_", req["name"])[:60]
                wav = base64.b64decode(req["wav_b64"])
                h = req.get("hash") or hashlib.sha256(wav + req["text"].encode("utf-8")).hexdigest()[:16]
                with _gpu_busy:
                    rate = add_voice(name, req["text"], wav, h)
                log(f"образец голоса {name}: {sf.info(io.BytesIO(wav)).duration:.1f} с, темп {rate:.2f} слог/с")
                return self._json(200, {"ok": True, "hash": h, "rate": round(rate, 2)})
            if self.path.startswith("/tts"):
                with _gpu_busy:
                    return self._tts(req)
            self._json(404, {"error": "нет такого адреса"})
        except Exception as e:
            log("ОШИБКА " + traceback.format_exc().replace("\n", " | ")[-800:])
            self._json(500, {"error": f"{type(e).__name__}: {e}"})

    def _tts(self, req: dict) -> None:
        items = req.get("items") or []
        for it in items:
            it["voice"] = _safe.sub("_", it["voice"])[:60]
        with _voices_lock:
            missing = sorted({it["voice"] for it in items if it["voice"] not in _voices})
            for it in items:
                if it["voice"] in _voices:
                    _voices.move_to_end(it["voice"])
        if missing:
            return self._json(404, {"missing": missing})
        t1 = time.time()
        res = synth_items(items)
        took = time.time() - t1
        pause_after = float(_state.get("pause_s") or BASE_BATCH_PAUSE_S)
        time.sleep(pause_after)  # пауза охлаждения и уступка кванта DWM Windows
        out, audio = [], 0.0
        for it, r in zip(items, res):
            sec = len(r["x"]) / OUT_SR
            audio += sec
            out.append({"wav_b64": wav_b64(r["x"], OUT_SR) if sec > 0.05 else None, "sec": round(sec, 2),
                        "tries": r["tries"], "chunks": r["chunks"], "ratio": r["ratio"], "suspect": r["suspect"]})
            if r["suspect"]:
                log(f"ПОДОЗРИТЕЛЬНО {it['voice']}: длина не похожа на текст {r['suspect']} | {it['stressed'][:80]}")
        with _stats_lock:
            _stats["lines"] += len(items)
            _stats["audio_s"] = round(_stats["audio_s"] + audio, 1)
            _stats["synth_s"] = round(_stats["synth_s"] + took, 1)
            _stats["retries"] += sum(r["tries"] - 1 for r in res)
            _stats["suspect"] += sum(bool(r["suspect"]) for r in res)
        voices = ",".join(sorted({it["voice"] for it in items}))
        temp_now = _gpu_temp_c()
        t_str = f", t={temp_now}C" if temp_now else ""
        log(f"{len(items)} реплик ({voices}): {audio:.1f} с звука за {took:.1f} с, x{took / max(audio, 0.01):.2f}{t_str}")
        self._json(200, {"items": out})


if __name__ == "__main__":
    _state["vram"] = {"allocated": 0, "reserved": 0}
    threading.Thread(target=_idle_watchdog, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"сервер Qwen слушает http://{HOST}:{PORT} (ленивая загрузка в VRAM + выгрузка через {IDLE_OFFLOAD_SEC // 60} мин простоя)")
    srv.serve_forever()

