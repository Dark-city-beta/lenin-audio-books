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
                         + необязательно "pause" (множитель пауз между предложениями, орк друга 0,55)
                         и "rvc" {"model", "pitch", "index_rate", "protect"}: после синтеза реплика
                         перекрашивается моделью RVC (сервер rvc_server.py на 127.0.0.1:8795, окружение venv_rvc)
  POST /tts              {"voice", "text", "stressed"} -> audio/wav 48000 Гц моно float32
                         длительность по слогам в темпе рассказчика (см. «Темп»), а не по байтам, как в F5
                         (заголовок X-Markup: итоговая разметка в base64, для лога)
  POST /accent           {"texts": [...]} -> {"marked": [...], "kinds": [[omo|dict|nn, ...], ...]}
                         разметка RUAccent: второе мнение для омографов и словарных слов (Lenin, stress_vote)
"""
import base64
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
import urllib.error
import urllib.request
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
import torch
import torchaudio


def _sf_load(path, *a, **k):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    return torch.from_numpy(x.T.copy()), sr


torchaudio.load = _sf_load  # torchaudio 2.11 читает через torchcodec, которому нужен FFmpeg

import concurrent.futures

import f5_tts.infer.utils_infer as _f5_infer
from f5_tts.infer.utils_infer import chunk_text, infer_process, load_model, load_vocoder, preprocess_ref_audio_text
from f5_tts.model import DiT


# ─── Один поток для видеокарты ─────────────────────────────────────────
# Утечка памяти (найдена 11.12.2026): HTTP-сервер обрабатывает каждый запрос в новом потоке, а f5-tts внутри
# infer_process заводит ещё один ThreadPoolExecutor на каждый вызов. Каждый новый поток, тронувший CUDA, оставлял
# в процессе служебные структуры PyTorch/CUDA: около 25 МБ памяти и 30 дескрипторов Windows на реплику, за
# 6 часов 30 ГБ и падение по памяти. Теперь весь синтез идёт в одном постоянном потоке GPU_EXEC, а f5-tts
# выполняет свой «пул» прямо в нём (_InlineExecutor).

class _InlineExecutor:
    """Подмена ThreadPoolExecutor для f5-tts: задачи выполняются сразу в вызывающем потоке."""

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, *a, **k):
        f = concurrent.futures.Future()
        try:
            f.set_result(fn(*a, **k))
        except BaseException as e:  # ошибку отдаст future.result(), как у настоящего пула
            f.set_exception(e)
        return f

    def shutdown(self, *a, **k):
        pass


_f5_infer.ThreadPoolExecutor = _InlineExecutor
GPU_EXEC = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")


def on_gpu(fn, *a, **k):
    """Выполнить fn в постоянном потоке видеокарты и дождаться результата."""
    return GPU_EXEC.submit(fn, *a, **k).result()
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
_file_logger = logging.getLogger("espeech_server_file")
_file_logger.setLevel(logging.INFO)
_file_logger.propagate = False
if not _file_logger.handlers:
    _fh = RotatingFileHandler(
        os.path.join(LOGS, "espeech_server.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    _fh.setFormatter(logging.Formatter("%(message)s"))
    _file_logger.addHandler(_fh)


def _trim_std_logs(max_bytes: int = 2 * 1024 * 1024, keep_bytes: int = 200 * 1024) -> None:
    """Обрезает server_out.log / server_err.log, если они разрослись сверх 2 МБ."""
    for fn in ("server_out.log", "server_err.log"):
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
IDLE_OFFLOAD_SEC = 300  # через 5 мин простоя ESpeech переносим MODEL/VOCODER на CPU, освобождая VRAM
_last_espeech_gpu = 0.0
_espeech_on_gpu = False
_qwen_cooldown_until = 0.0
QWEN_COOLDOWN_SEC = 180  # пауза после ошибки памяти/связи Qwen (чтобы не дёргать файл подкачки на каждой реплике)


def _move_module_all(mod, device: str):
    """Переносит модуль, все его подмодули и незарегистрированные буферы на device без рассинхрона CPU/CUDA."""
    mod.to(device)
    for sub in mod.modules():
        for attr in ("freqs_cis", "pos_emb", "pe", "mel_basis", "hann_window"):
            val = getattr(sub, attr, None)
            if isinstance(val, torch.Tensor) and str(val.device) != device:
                try:
                    setattr(sub, attr, val.to(device))
                except Exception:
                    pass


def _offload_espeech_to_cpu():
    global _espeech_on_gpu
    if torch.cuda.is_available():
        _move_module_all(MODEL, "cpu")
        _move_module_all(VOCODER, "cpu")
        gc.collect()
        torch.cuda.empty_cache()
    _espeech_on_gpu = False


def _ensure_espeech_on_gpu():
    global _espeech_on_gpu, _last_espeech_gpu
    _last_espeech_gpu = time.time()
    if not _espeech_on_gpu and torch.cuda.is_available():
        _move_module_all(MODEL, "cuda")
        _move_module_all(VOCODER, "cuda")
        MODEL.eval()
        VOCODER.eval()
        _espeech_on_gpu = True


on_gpu(_offload_espeech_to_cpu)
log(f"модели загружены за {time.time() - t0:.0f} с (VRAM освобождена до первого запроса ESpeech), устройство {torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU'}")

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


def _load_voice_meta(name: str) -> None:
    """Быстрая индексация голоса при старте без тяжёлой нарезки аудио (ленивая подготовка в _ensure_voice_ready)."""
    with open(os.path.join(VOICES, name + ".json"), encoding="utf-8") as _f:
        meta = json.load(_f)
    cal = _tempo_cal().get(name)
    k = float(cal["k"]) if (cal and cal.get("hash") == meta["hash"]) else 1.0
    _voices[name] = {
        "hash": meta["hash"], "meta": meta, "ready": False,
        "ref_audio": None, "ref_text": meta.get("stressed") or meta.get("text") or "",
        "ref_s": 0.0, "k": k,
        "pause": float(meta.get("pause") or 1.0), "rvc": meta.get("rvc"), "qwen": meta.get("qwen"),
    }


def _load_voice(name: str) -> None:
    with open(os.path.join(VOICES, name + ".json"), encoding="utf-8") as _f:
        meta = json.load(_f)
    ref_audio, ref_text = preprocess_ref_audio_text(os.path.join(VOICES, name + ".wav"),
                                                    hybrid(meta["text"], meta["stressed"]), show_info=lambda *a: None)
    k = voice_k(ref_audio, ref_text)
    cal = _tempo_cal().get(name)
    if cal and cal.get("hash") == meta["hash"]:  # калибровка по реальному выводу (scripts\tempo_calibrate.py)
        k = float(cal["k"])
    _voices[name] = {"hash": meta["hash"], "meta": meta, "ready": True, "ref_audio": ref_audio, "ref_text": ref_text,
                     "ref_s": sf.info(ref_audio).duration, "k": k,
                     "pause": float(meta.get("pause") or 1.0), "rvc": meta.get("rvc"), "qwen": meta.get("qwen")}


def _ensure_voice_ready(name: str) -> dict:
    v = _voices[name]
    if not v.get("ready"):
        _load_voice(name)
        v = _voices[name]
    return v


def voice_hash(wav: bytes, text: str, extra: dict) -> str:
    """Хэш образца; настройки голоса (pause, rvc) входят в него, только если заданы, поэтому у старых
    голосов хэш прежний. Та же формула в Lenin (src/tts_engine.py, _espeech_voice)."""
    tail = json.dumps(extra, ensure_ascii=False, sort_keys=True) if extra else ""
    return hashlib.sha256(wav + text.encode("utf-8") + tail.encode("utf-8")).hexdigest()[:16]


RVC_BASE = "http://127.0.0.1:8795"
RVC_URL = RVC_BASE + "/convert"


def rvc_unload() -> None:
    """Попросить сервер RVC освободить VRAM перед запуском ESpeech/Qwen."""
    try:
        req = urllib.request.Request(RVC_BASE + "/unload", data=b"{}", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read()
    except Exception:
        pass


def qwen_unload() -> None:
    """Попросить сервер Qwen освободить VRAM перед запуском ESpeech/RVC."""
    try:
        req = urllib.request.Request(QWEN_URL + "/unload", data=b"{}", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            r.read()
    except Exception:
        pass


def rvc_convert(x: np.ndarray, sr: int, rvc: dict):
    """Реплика -> сервер RVC -> (звук, частота). Сервер RVC не отвечает: ошибка, а не тихая подмена голоса."""
    buf = io.BytesIO()
    sf.write(buf, x, sr, format="WAV", subtype="FLOAT")
    body = json.dumps(dict(rvc, wav_b64=base64.b64encode(buf.getvalue()).decode("ascii"))).encode("utf-8")
    req = urllib.request.Request(RVC_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            y, ysr = sf.read(io.BytesIO(r.read()), dtype="float32")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"сервер RVC: {e.code} {e.read()[:300].decode('utf-8', 'replace')}")
    except OSError as e:
        raise RuntimeError(f"сервер RVC не отвечает ({type(e).__name__}): запустите D:\\tts_lab\\start_espeech.cmd")
    return y, ysr


# ─── Qwen с ударениями: голоса типажей (12.12.2026) ─────────────────────
# Голоса, у которых в образце указано "qwen", озвучивает сервер qwen_server.py (127.0.0.1:8796, своё окружение
# venv_qwen, своя видеопамять). Здесь запросы только пересылаются: в потоках HTTP нет torch. Если Qwen не отвечает,
# реплику озвучивает ESpeech-клон того же образца (владелец принял его запасным 12.12.2026), ответ помечен X-Engine.
QWEN_URL = "http://127.0.0.1:8796"


def qwen_call(path: str, body: dict, timeout: float = 900):
    """(код, json) сервера Qwen. OSError, если он не отвечает."""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(QWEN_URL + path, data=data, headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": raw[:300]}


def qwen_push(name: str) -> None:
    """Передать образец голоса серверу Qwen (после его перезапуска образцов там нет)."""
    with open(os.path.join(VOICES, name + ".json"), encoding="utf-8") as _f:
        meta = json.load(_f)
    with open(os.path.join(VOICES, name + ".wav"), "rb") as _wf:
        wav = _wf.read()
    code, r = qwen_call("/voice", {"name": name, "text": meta["text"], "hash": meta["hash"],
                                   "wav_b64": base64.b64encode(wav).decode("ascii")}, timeout=180)
    if code != 200:
        raise RuntimeError(f"сервер Qwen не принял образец {name}: {code} {r}")


def qwen_tts(items: list) -> list:
    """[{"voice", "stressed", "seed"}] -> ответы сервера Qwen. Недостающие там образцы передаются, запрос повторяется."""
    for _ in range(2):
        code, r = qwen_call("/tts", {"items": items})
        if code == 404 and r.get("missing"):
            for name in r["missing"]:
                qwen_push(name)
            continue
        if code != 200:
            raise RuntimeError(f"сервер Qwen: {code} {str(r)[:300]}")
        return r["items"]
    raise RuntimeError("сервер Qwen не принимает образцы")


def qwen_health():
    try:
        with urllib.request.urlopen(QWEN_URL + "/health", timeout=3) as r:
            h = json.loads(r.read().decode("utf-8"))
        return {"ok": True, "revision": h.get("revision", "")[:8], "stats": h.get("stats"), "vram_mib": h.get("vram_mib")}
    except (OSError, ValueError) as e:
        return {"ok": False, "error": type(e).__name__}


_qwen_stats = {"lines": 0, "fallback": 0}


TEMPO_CAL = os.path.join(ROOT, "tempo_cal.json")


def _tempo_cal() -> dict:
    """Поправки темпа голосов, снятые с реального вывода: голос с быстрой артикуляцией (eugene) получает
    больше времени, чтобы слог у всех голосов шёл как у рассказчика ru_alexandr."""
    try:
        with open(TEMPO_CAL, encoding="utf-8") as _tf:
            return json.load(_tf)
    except (OSError, ValueError):
        return {}


# ─── Темп ──────────────────────────────────────────────────────────────
# F5 сам темпа не знает: длительность реплики он берёт пропорционально числу БАЙТ текста, а темп копирует
# с образца голоса. Отсюда скачки скорости (найдено 08.12.2026 по книге 14): короткие и средние реплики
# выходили на 10-20% быстрее длинных абзацев, персонаж с быстрым образцом (eugene) в 1,5 раза быстрее
# рассказчика. Теперь длительность каждой реплики (и каждого куска длинного абзаца) задаётся по слогам
# и паузам на знаках препинания, одинаково для всех голосов. Коэффициенты сняты с длинных абзацев
# рассказчика ru_alexandr в книге 14 (ошибка модели 2%), то есть привычный темп повествования
# сохраняется, а всё остальное подтягивается к нему. tail: тишина в начале и конце, которую F5 оставляет
# в любом куске (около 0,6 с; начало обрезается, конец обрезает Lenin).
#
# 08.12.2026, версия 2 (по предложениям). Прослушка владельца проекта и замеры показали: внутри длинной
# реплики F5 сам делает паузы около 0,5 с на точке и 0,4 с на запятой, а модель темпа давала на них 0,21
# и 0,09 с. Время на паузы F5 отнимал у слов: в репликах из многих предложений слог шёл 0,145 с против
# 0,17-0,18 в коротких (до 25% быстрее), паузы между предложениями пропадали («скороговорка»), а в кусках
# по 20 с F5 ещё и глотал слова («из-за путя» вместо «из-за путешествия, которое она»). Теперь каждое
# предложение синтезируется отдельно со своей длительностью, тишина по краям срезается, а паузы между
# предложениями вставляются явно (SENT_PAUSE). syl: слог без пауз (замер: «ровные» места 0,155-0,17).
TEMPO = {"syl": 0.162, "comma": 0.30, "stop": 0.50, "tail": 0.6}
_STOP_IN = re.compile(r"[.!?…]+(?=\s)")
_COMMA_IN = re.compile(r"[,;:]|\s[–—-]\s")
SENT_PAUSE = {".": 0.50, "?": 0.55, "!": 0.55, "…": 0.70}  # тишина после предложения, с
PIECE_PAUSE = 0.30  # между кусками одного очень длинного предложения (режутся по запятым)
MIN_SENT_SYL = 3    # предложения короче («Да.», «Тук-тук.») озвучиваются вместе со следующим
_SENT_END = re.compile(r"(?<=[.!?…])\s+")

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

# Паузы внутри куска (08.12.2026). Владелец услышал «умввв» после «Через минуту,» и «Рабо-ботая» у eugene:
# F5 отдал лишнее время паузе 1,2-1,6 с посреди предложения, рядом гудение и повторы слогов, а слова сжал.
# Общая длительность при этом была в норме, и проверка темпа такой кусок пропускала. Теперь у каждой
# попытки меряется ещё самая длинная пауза внутри: длиннее GAP_MAX кусок генерируется заново (до MAX_TRIES
# попыток), берётся попытка без такой паузы и с темпом ближе к норме. У рассказчика паузы внутри
# предложения (запятые, тире) не длиннее 0,6 с. Главная причина у eugene (образец быстрее рассказчика)
# устранена в Lenin: образец такого голоса читается медленнее.
GAP_MAX = 0.9
GAP_STOP = 0.5  # в куске из нескольких коротких предложений («Где мы? Я… Я…») пауза на точке законно длиннее
MAX_TRIES = 3


def inner_gap(x: np.ndarray, sr: int) -> float:
    """Самая длинная тишина между первым и последним звуком куска (окна 10 мс тише 1,5% пика), с."""
    hop = int(sr * 0.01)
    m = len(x) // hop
    if m < 3:
        return 0.0
    en = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(axis=1))
    on = en > max(0.003, en.max() * 0.015)
    idx = np.nonzero(on)[0]
    if len(idx) < 2:
        return 0.0
    longest = cur = 0
    for v in on[idx[0]:idx[-1] + 1]:
        cur = 0 if v else cur + 1
        longest = max(longest, cur)
    return longest * 0.01


def _infer_chunk(v: dict, ch: str, floor_cfg: dict, tempo: dict):
    want = speech_seconds(ch, tempo, v.get("k", 1.0))
    best, best_key = None, None
    scale = 1.0
    gap_max = GAP_MAX + (GAP_STOP if _STOP_IN.search(ch.strip()) else 0.0)
    for attempt in range(MAX_TRIES):
        wav, sr, _ = infer_process(v["ref_audio"], v["ref_text"], ch, MODEL, VOCODER,
                                   show_info=lambda *a: None, progress=None, nfe_step=NFE_STEP, speed=1.0,
                                   fix_duration=target_duration(v, ch, floor_cfg, tempo, scale))
        wav = np.asarray(wav, dtype=np.float32)
        sp = speech_len(wav, sr)
        ratio = want / sp if sp > 0 else 1.0
        gap = inner_gap(wav, sr)
        # Совсем короткие («Нет!», «Брат?»): там правит нижняя граница, темп не мерим
        tempo_ok = want < 0.8 or abs(ratio - 1) <= TEMPO_TOL
        gap_ok = gap <= gap_max
        key = (not gap_ok, 0.0 if tempo_ok else abs(ratio - 1))
        if best is None or key < best_key:
            best, best_key = (wav, sr, ratio), key
        if tempo_ok and gap_ok:
            break
        if not gap_ok:
            log(f"  пауза {gap:.2f} с внутри куска (попытка {attempt + 1}): {ch[:60]}")
        elif attempt >= 1:  # темп правится одной повторной попыткой, как раньше
            break
        if not tempo_ok:
            scale = min(1.5, max(0.7, ratio * scale))
    return best


def _syl(s: str) -> int:
    return sum(ch in VOWELS for ch in s)


def sentences(markup: str) -> list:
    """Предложения реплики; слишком короткие приклеиваются к следующему (последнее к предыдущему)."""
    out = []
    for s in (p for p in _SENT_END.split(markup.strip()) if p):
        if out and _syl(out[-1]) < MIN_SENT_SYL:
            out[-1] += " " + s
        else:
            out.append(s)
    if len(out) > 1 and _syl(out[-1]) < MIN_SENT_SYL:
        last = out.pop()
        out[-1] += " " + last
    return out or [markup]


def sent_pause(s: str) -> float:
    t = s.rstrip(" »\"')")
    return SENT_PAUSE["…"] if t.endswith("…") else SENT_PAUSE.get(t[-1:], SENT_PAUSE["."])


def model_text(s: str) -> str:
    """Многоточие нужно только для длины паузы; модели, как и раньше, отдаём точку («мы…?» -> «мы?»)."""
    return re.sub(r"…+(?=[?!])", "", s).replace("…", ".")


def trim_edges(x: np.ndarray, sr: int, pre: float = 0.02, post: float = 0.08) -> np.ndarray:
    """Срезает тишину по краям куска (окна 10 мс тише 1,5% пика), оставляя запас, с плавными краями 10 мс."""
    hop = int(sr * 0.01)
    m = len(x) // hop
    if m < 3:
        return x
    en = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(axis=1))
    act = np.nonzero(en > max(0.003, en.max() * 0.015))[0]
    if not len(act):
        return x
    y = x[max(0, act[0] * hop - int(pre * sr)): min(len(x), (act[-1] + 1) * hop + int(post * sr))].copy()
    f = min(len(y) // 4, hop)
    if f > 0:
        y[:f] *= np.linspace(0, 1, f, dtype=np.float32)
        y[-f:] *= np.linspace(1, 0, f, dtype=np.float32)
    return y


def synth_markup(v: dict, markup: str, floor_cfg: dict = None, tempo: dict = None):
    """Синтез по предложениям: у каждого своя длительность по слогам и запятым, тишина по краям срезается,
    между предложениями явная пауза по знаку (точка 0,5 с, ?! 0,55, многоточие 0,7). Предложение длиннее
    ~30 с вместе с образцом режется по запятым, как в F5, куски через паузу 0,3 с."""
    max_chars = int(len(v["ref_text"].encode("utf-8")) / v["ref_s"] * (30 - v["ref_s"]))
    plan = []
    for s in sentences(markup):
        subs = (chunk_text(s, max_chars=max_chars) or [s]) if len(s.encode("utf-8")) > max_chars else [s]
        for k, ch in enumerate(subs):
            plan.append((model_text(ch), PIECE_PAUSE if k < len(subs) - 1 else sent_pause(s)))
    parts, sr, ratios = [], 24000, []
    for k, (ch, pause) in enumerate(plan):
        wav, sr, ratio = _infer_chunk(v, ch, floor_cfg, tempo)
        parts.append(trim_edges(wav, sr))
        if k < len(plan) - 1:
            parts.append(np.zeros(int(pause * v.get("pause", 1.0) * sr), dtype=np.float32))
        ratios.append(ratio)
        time.sleep(0.15)  # отдаём квант видеокарте Windows/браузеру между кусками
    parts.append(np.zeros(int(0.2 * sr), dtype=np.float32))  # хвост: конец реплики обрезает Lenin
    return np.concatenate(parts), sr, len(plan), max(ratios, key=lambda r: abs(r - 1))




for fn in sorted(os.listdir(VOICES)):
    if fn.endswith(".json"):
        try:
            _load_voice_meta(fn[:-5])
        except Exception as e:
            log(f"образец {fn}: {e}")
log(f"проиндексировано образцов голосов (лениво): {len(_voices)}")

# ─── Не засыпать, пока идёт озвучка ────────────────────────────────────

_nvml_state = {"inited": False, "lib": None, "handle": None}
_nvml_lock = threading.Lock()


def _gpu_temp_c() -> int:
    """Читает температуру GPU через системную nvml.dll за <1 мс."""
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


def _thermal_cooldown(crit_c: int = 80, resume_c: int = 74, max_wait_s: int = 60) -> None:
    """Если GPU прогрелась >= crit_c на F5/RVC, даёт короткую паузу остывания."""
    temp = _gpu_temp_c()
    if temp < crit_c:
        return
    log(f"термоконтроль ESpeech: GPU {temp} C >= {crit_c} C, пауза остывания до <= {resume_c} C...")
    t0 = time.time()
    while (time.time() - t0) < max_wait_s:
        time.sleep(3.0)
        temp = _gpu_temp_c()
        if temp == 0 or temp <= resume_c:
            break
    log(f"термоконтроль ESpeech: продолжение (GPU {temp} C)")


_last_request = 0.0
_active_requests = 0
_active_lock = threading.Lock()


def _keep_awake() -> None:
    """Пока запросы идут (и 10 минут после), Windows не уводит ноутбук в сон. Прав администратора не нужно."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    busy = False
    while True:
        want = (_active_requests > 0) or (time.time() - _last_request < 600)
        if want != busy:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0))
            busy = want
            log("озвучка идёт: сон отключён" if want else "простой 10 минут: сон снова разрешён")
        if _espeech_on_gpu and _last_espeech_gpu > 0 and (time.time() - _last_espeech_gpu) > IDLE_OFFLOAD_SEC:
            if GPU.acquire(blocking=False):
                try:
                    if _espeech_on_gpu and (time.time() - _last_espeech_gpu) > IDLE_OFFLOAD_SEC:
                        on_gpu(_offload_espeech_to_cpu)
                        log(f"простой {IDLE_OFFLOAD_SEC // 60} мин: модели ESpeech перенесены с VRAM на CPU")
                finally:
                    GPU.release()
        time.sleep(20)


threading.Thread(target=_keep_awake, daemon=True).start()

# ─── HTTP ──────────────────────────────────────────────────────────────

_stats = {"lines": 0, "audio_s": 0.0, "synth_s": 0.0}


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
            return self._json(200, {"ok": True, "model": REPO, "nfe_step": NFE_STEP, "sample_rate": OUT_SR,
                                    "gpu_temp_c": _gpu_temp_c(),
                                    "voices": {k: v["hash"] for k, v in _voices.items()}, "stats": _stats,
                                    "rvc": {k: v["rvc"]["model"] for k, v in _voices.items() if v.get("rvc")},
                                    "qwen": dict(qwen_health(), forwarded=_qwen_stats,
                                                 voices=sorted(k for k, v in _voices.items() if v.get("qwen"))),
                                    "tempo": dict(TEMPO, voice_k={k: round(v["k"], 2) for k, v in _voices.items()})})
        self._json(404, {"error": "нет такого адреса"})

    def do_POST(self):
        global _last_request, _active_requests
        _last_request = time.time()
        with _active_lock:
            _active_requests += 1
        try:
            req = self._body()
            if self.path.startswith("/unload"):
                with GPU:
                    on_gpu(_offload_espeech_to_cpu)
                rvc_unload()
                qwen_unload()
                log("выгрузка всех моделей из VRAM по запросу /unload")
                return self._json(200, {"ok": True})
            if self.path.startswith("/qwen_reset"):
                global _qwen_cooldown_until
                _qwen_cooldown_until = 0.0
                return self._json(200, {"ok": True})
            if self.path.startswith("/voice"):
                return self._voice(req)
            if self.path.startswith("/tts_batch"):
                return self._tts_batch(req)
            if self.path.startswith("/tts"):
                return self._tts(req)
            if self.path.startswith("/accent"):
                out = [accent_info(t) for t in req.get("texts", [])]
                return self._json(200, {"marked": [m for m, _ in out], "kinds": [k for _, k in out]})
            self._json(404, {"error": "нет такого адреса"})
        except Exception as e:
            log("ОШИБКА " + traceback.format_exc().replace("\n", " | ")[-800:])
            self._json(500, {"error": f"{type(e).__name__}: {e}"})
        finally:
            _last_request = time.time()
            with _active_lock:
                _active_requests = max(0, _active_requests - 1)

    def _voice(self, req: dict) -> None:
        name = _safe.sub("_", req["name"])[:60]
        wav = base64.b64decode(req["wav_b64"])
        extra = {k: req[k] for k in ("pause", "rvc", "qwen") if req.get(k)}
        h = voice_hash(wav, req["text"], extra)
        with open(os.path.join(VOICES, name + ".wav"), "wb") as f:
            f.write(wav)
        with open(os.path.join(VOICES, name + ".json"), "w", encoding="utf-8") as _jf:
            json.dump(dict({"text": req["text"], "stressed": req["stressed"], "hash": h}, **extra),
                      _jf, ensure_ascii=False)
        with GPU:
            on_gpu(_load_voice, name)  # ESpeech-клон нужен и голосу Qwen: это его запасной путь
        log(f"образец голоса {name}: {sf.info(io.BytesIO(wav)).duration:.1f} с, {_voices[name]['ref_text']!r}")
        if extra.get("qwen") and time.time() >= _qwen_cooldown_until:
            try:
                qwen_push(name)
            except (OSError, RuntimeError) as e:  # передастся при первой реплике (qwen_tts)
                log(f"сервер Qwen не принял образец {name} сейчас ({type(e).__name__}): передам при первой реплике")
        self._json(200, {"ok": True, "hash": h})

    def _tts_batch(self, req: dict) -> None:
        """Пакетный синтез 2-3 реплик Qwen одного голоса за один прогон GPU (ускорение x3.5-x4.0)."""
        global _qwen_cooldown_until
        raw_items = req.get("items") or []
        if not raw_items or len(raw_items) > 6:
            return self._json(400, {"error": "items должно содержать от 1 до 6 реплик"})
        if time.time() < _qwen_cooldown_until:
            return self._json(503, {"error": "Qwen на паузе охлаждения"})
        qitems = []
        names = []
        for it in raw_items:
            name = _safe.sub("_", str(it.get("voice") or ""))[:60]
            if name not in _voices:
                return self._json(404, {"error": f"нет образца голоса {name}", "missing": [name]})
            if not _voices[name].get("qwen"):
                return self._json(400, {"error": f"голос {name} не поддерживает Qwen-батчинг"})
            qmarkup = it.get("stressed") or it.get("text") or ""
            qit = {"voice": name, "stressed": qmarkup, "seed": int(it.get("seed") or 0)}
            if it.get("chunk") is not None:
                qit["chunk"] = int(it["chunk"])
            qitems.append(qit)
            names.append(name)
        t1 = time.time()
        try:
            if _espeech_on_gpu:
                with GPU:
                    on_gpu(_offload_espeech_to_cpu)
            rvc_unload()
            res = qwen_tts(qitems)
            out = []
            tot_sec = 0.0
            for r in res:
                if not r.get("wav_b64"):
                    raise RuntimeError("пустой звук в батче Qwen")
                sec = float(r.get("sec") or 0.0)
                tot_sec += sec
                _qwen_stats["lines"] += 1
                out.append({
                    "wav_b64": r["wav_b64"],
                    "engine": "qwen",
                    "sec": round(sec, 2),
                    "tries": int(r.get("tries") or 1),
                    "suspect": r.get("suspect") or [],
                })
            took = time.time() - t1
            rtf = took / max(tot_sec, 0.1)
            log(f"batch={len(out)} ({','.join(sorted(set(names)))}): Qwen {tot_sec:.1f} с звука за {took:.1f} с, x{rtf:.2f}")
            return self._json(200, {"ok": True, "items": out})
        except (OSError, RuntimeError, ValueError) as e:
            err_low = str(e).lower()
            if any(k in err_low for k in ("1455", "подкачк", "виртуальн", "memory", "allocation", "10054", "10061", "refused")):
                _qwen_cooldown_until = time.time() + QWEN_COOLDOWN_SEC
            log(f"Qwen /tts_batch сбой ({type(e).__name__}: {e})")
            return self._json(503, {"error": f"{type(e).__name__}: {e}"})

    def _tts(self, req: dict) -> None:
        global _qwen_cooldown_until
        name = _safe.sub("_", req["voice"])[:60]
        if name not in _voices:
            return self._json(404, {"error": f"нет образца голоса {name}"})
        v = _voices[name]
        t1 = time.time()
        engine = "espeech"
        if v.get("qwen"):
            if time.time() < _qwen_cooldown_until:
                engine = "espeech-fallback"
            else:
                try:
                    # Перед Qwen освобождаем VRAM от ESpeech и RVC (только если Qwen не в кулдауне)
                    if _espeech_on_gpu:
                        with GPU:
                            on_gpu(_offload_espeech_to_cpu)
                    rvc_unload()
                    # Разметка Silero как есть: правила только для Qwen (междометия, аббревиатуры, растянутые слова)
                    # уже применены в Lenin, src/qwen_text.py (ответы владельца проекта 14.12.2026)
                    qmarkup = req.get("stressed") or req["text"]
                    item = {"voice": name, "stressed": qmarkup, "seed": int(req.get("seed") or 0)}
                    if req.get("chunk") is not None:  # 0 = абзац целиком одним дублем (Lenin, 16.12.2026)
                        item["chunk"] = int(req["chunk"])
                    r = qwen_tts([item])[0]
                    if not r.get("wav_b64"):
                        raise RuntimeError("пустой звук")
                    body = base64.b64decode(r["wav_b64"])
                    _qwen_stats["lines"] += 1
                    log(f"{name}: Qwen {r['sec']:.1f} с звука за {time.time() - t1:.1f} с, попыток {r['tries']} | {qmarkup[:90]}")
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("X-Engine", "qwen")
                    self.send_header("X-Suspect", json.dumps(r.get("suspect") or []))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                except (OSError, RuntimeError, ValueError) as e:
                    _qwen_stats["fallback"] += 1
                    engine = "espeech-fallback"
                    err_low = str(e).lower()
                    if any(k in err_low for k in ("1455", "подкачк", "виртуальн", "memory", "allocation", "10054", "10061", "refused")):
                        _qwen_cooldown_until = time.time() + QWEN_COOLDOWN_SEC
                        log(f"Qwen недоступен ({type(e).__name__}: {e}) - пауза попыток на {QWEN_COOLDOWN_SEC} с, озвучка ровно идёт на ESpeech")
                    else:
                        log(f"Qwen не озвучил {name} ({type(e).__name__}: {e}): запасной ESpeech-клон")
        _thermal_cooldown()
        with GPU:
            v = on_gpu(_ensure_voice_ready, name)
            if not _espeech_on_gpu:
                qwen_unload()
                rvc_unload()
            markup = hybrid(req["text"], req.get("stressed") or req["text"])
            def _run_espeech():
                try:
                    _ensure_espeech_on_gpu()
                    res = synth_markup(v, markup, req.get("floor"), req.get("tempo"))
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                    return res
                except Exception:
                    _offload_espeech_to_cpu()
                    raise
            wav, sr, n_chunks, tempo_x = on_gpu(_run_espeech)
        if v.get("rvc"):
            # Перед RVC обязательно выгружаем ESpeech и Qwen с GPU, чтобы не ловить CUDA OOM
            with GPU:
                on_gpu(_offload_espeech_to_cpu)
            qwen_unload()
            try:
                wav, sr = rvc_convert(np.asarray(wav, dtype=np.float32), sr, v["rvc"])
            except RuntimeError as e:
                if "out of memory" in str(e).lower():
                    log(f"{name}: RVC словил CUDA OOM ({e}), выгружаю RVC и повторяю...")
                    rvc_unload()
                    try:
                        wav, sr = rvc_convert(np.asarray(wav, dtype=np.float32), sr, v["rvc"])
                    except RuntimeError as e2:
                        if "out of memory" in str(e2).lower():
                            log(f"{name}: RVC повторно не хватило VRAM ({e2}), отдаю чистый клон ESpeech")
                        else:
                            raise
                else:
                    raise
        x = on_gpu(lambda: torchaudio.functional.resample(torch.from_numpy(np.asarray(wav, dtype=np.float32)),
                                                          sr, OUT_SR).numpy())  # torch только в потоке GPU_EXEC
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
        self.send_header("X-Engine", engine)
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"сервер ESpeech слушает http://{HOST}:{PORT}")
    srv.serve_forever()

