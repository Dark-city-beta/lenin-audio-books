"""Проверка сходства тембра (ECAPA-TDNN) для дублей Qwen (src/tts_engine.py).
Поддерживает проверку всего файла по refs (ref/base/prev) и скользящими окнами (дрейф внутри дубля).
Запускается интерпретатором, где стоит speechbrain (config.TIMBRE_PYTHON).
Протокол:
  вход:  {"wav": путь, "refs": {"ref": путь, "base": путь, "prev": путь}, "window_sec": 5.0, "step_sec": 3.0}
  выход: {"sims": {...}, "min_sims": {"head": ..., "ref": ..., "base": ...}} или {"error": ...}
Первая строка при старте: {"ready": true}."""
import json
import os
import subprocess
import sys
import warnings

warnings.filterwarnings("ignore")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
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
ref_cache = {}


def load_16k(path: str) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def embed_arr(x: np.ndarray) -> np.ndarray:
    e = enc.encode_batch(torch.from_numpy(x)[None]).squeeze().detach().numpy()
    return e / (np.linalg.norm(e) + 1e-9)


def embed_path(path: str, cache: bool = False) -> np.ndarray:
    if cache:
        key = (path, os.path.getmtime(path))
        if key in ref_cache:
            return ref_cache[key]
    x = load_16k(path)
    if x.size < 1600:
        raise ValueError("audio too short")
    e = embed_arr(x)
    if cache:
        ref_cache[(path, os.path.getmtime(path))] = e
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
                re_emb = embed_path(rp, cache=(k in ("ref", "base")))
                ref_embs[k] = re_emb
                sims[k] = round(float(np.dot(e_wav, re_emb)), 4)

        min_sims = {}
        if window_sec > 0 and x.size >= int(11.0 * 16000):
            win = int(window_sec * 16000)
            step = max(1600, int(step_sec * 16000))
            e_head = embed_arr(x[:win])
            starts = list(range(0, x.size - win + 1, step))
            if starts[-1] != x.size - win:
                starts.append(x.size - win)
            h_vals, r_vals, b_vals = [], [], []
            for s in starts:
                seg = x[s:s + win]
                if seg.size < 1600:
                    continue
                es = embed_arr(seg)
                if s >= step:
                    h_vals.append(float(np.dot(es, e_head)))
                if "ref" in ref_embs:
                    r_vals.append(float(np.dot(es, ref_embs["ref"])))
                if "base" in ref_embs:
                    b_vals.append(float(np.dot(es, ref_embs["base"])))
            if h_vals:
                min_sims["head"] = round(min(h_vals), 4)
            if r_vals:
                min_sims["ref"] = round(min(r_vals), 4)
            if b_vals:
                min_sims["base"] = round(min(b_vals), 4)

        print(json.dumps({"sims": sims, "min_sims": min_sims}, ensure_ascii=False), flush=True)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False), flush=True)
