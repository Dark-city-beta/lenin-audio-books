"""Проверка сходства тембра (ECAPA-TDNN) для дублей Qwen (src/tts_engine.py).
Поддерживает проверку всего файла по refs (ref/base/book/prev) и скользящими окнами (дрейф внутри дубля).
v0.9.23: кэширование book-якоря (LRU 64), прямое чтение WAV через soundfile+resample_poly без ffmpeg,
torch.inference_mode() и пакетный прогон скользящих окон за 1 вызов encode_batch."""
import collections
import json
import os
import subprocess
import sys
import warnings

warnings.filterwarnings("ignore")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
import torch
from speechbrain.inference.speaker import EncoderClassifier

model_dir = sys.argv[1] if len(sys.argv) > 1 else "/mnt/city17/voice_lab/models/ecapa"
threads = int(sys.argv[2]) if len(sys.argv) > 2 else 4
torch.set_num_threads(threads)

enc = EncoderClassifier.from_hparams(
    source="speechbrain/spkrec-ecapa-voxceleb",
    savedir=model_dir,
    run_opts={"device": "cpu"},
)
ref_cache = collections.OrderedDict()
MAX_REF_CACHE = 64


def load_16k(path: str) -> np.ndarray:
    try:
        x, sr = sf.read(path, dtype="float32")
        if x.ndim > 1:
            x = x.mean(axis=1)
        if sr == 16000:
            return np.ascontiguousarray(x, dtype=np.float32)
        if sr == 48000:
            return np.ascontiguousarray(resample_poly(x, 1, 3), dtype=np.float32)
        if sr == 24000:
            return np.ascontiguousarray(resample_poly(x, 2, 3), dtype=np.float32)
        if sr > 0:
            from math import gcd
            g = gcd(16000, sr)
            return np.ascontiguousarray(resample_poly(x, 16000 // g, sr // g), dtype=np.float32)
    except Exception:
        pass
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def embed_arr(x: np.ndarray) -> np.ndarray:
    with torch.inference_mode():
        e = enc.encode_batch(torch.from_numpy(x)[None]).squeeze().detach().cpu().numpy()
    return e / (np.linalg.norm(e) + 1e-9)


def embed_batch(arrs: list) -> np.ndarray:
    with torch.inference_mode():
        t = torch.from_numpy(np.stack(arrs, axis=0))
        embs = enc.encode_batch(t).squeeze(1).detach().cpu().numpy()
    if embs.ndim == 1:
        embs = embs[None, :]
    norms = np.linalg.norm(embs, axis=1, keepdims=True) + 1e-9
    return embs / norms


def embed_path(path: str, cache: bool = False) -> np.ndarray:
    if cache:
        key = (path, os.path.getmtime(path))
        if key in ref_cache:
            ref_cache.move_to_end(key)
            return ref_cache[key]
    x = load_16k(path)
    if x.size < 1600:
        raise ValueError("audio too short")
    e = embed_arr(x)
    if cache:
        key = (path, os.path.getmtime(path))
        ref_cache[key] = e
        ref_cache.move_to_end(key)
        while len(ref_cache) > MAX_REF_CACHE:
            ref_cache.popitem(last=False)
    return e


print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    try:
        req = json.loads(line)
        wav = req["wav"]
        refs = req.get("refs") or {}
        window_sec = float(req.get("window_sec") or 0.0)
        step_sec = float(req.get("step_sec") or 3.0)

        x = load_16k(wav)
        if x.size < 1600:
            raise ValueError("audio too short")
        e_wav = embed_arr(x)

        ref_embs = {}
        sims = {}
        for k, rp in refs.items():
            if rp and os.path.exists(rp):
                re_emb = embed_path(rp, cache=(k in ("ref", "base", "book")))
                ref_embs[k] = re_emb
                sims[k] = round(float(np.dot(e_wav, re_emb)), 4)

        min_sims = {}
        if window_sec > 0 and x.size >= int(11.0 * 16000):
            win = int(window_sec * 16000)
            step = max(1600, int(step_sec * 16000))
            starts = list(range(0, x.size - win + 1, step))
            if starts[-1] != x.size - win:
                starts.append(x.size - win)
            segs = [x[s:s + win] for s in starts]
            embs = embed_batch(segs)
            e_head = embs[0]
            h_vals = [float(np.dot(embs[idx], e_head)) for idx in range(1, len(embs))]
            if h_vals:
                min_sims["head"] = round(min(h_vals), 4)
            if "ref" in ref_embs:
                min_sims["ref"] = round(float(np.min(embs @ ref_embs["ref"])), 4)
            if "base" in ref_embs:
                min_sims["base"] = round(float(np.min(embs @ ref_embs["base"])), 4)

        print(json.dumps({"sims": sims, "min_sims": min_sims}, ensure_ascii=False), flush=True)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False), flush=True)
