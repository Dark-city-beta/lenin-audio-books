"""Кластеризация клипов по тембру ECAPA-TDNN для Студии голосов (config.TIMBRE_PYTHON).
CLI: studio_ecapa.py <manifest_json> <out_json> [model_dir] [threads=4] [threshold=0.68]
"""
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


def load_16k(path: str) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def main():
    if len(sys.argv) < 3:
        print("Usage: studio_ecapa.py <manifest_json> <out_json> [model_dir] [threads=4] [threshold=0.68]", file=sys.stderr)
        sys.exit(2)
    manifest_path = sys.argv[1]
    out_path = sys.argv[2]
    model_dir = sys.argv[3] if len(sys.argv) > 3 else "/mnt/city17/voice_lab/models/ecapa"
    threads = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    threshold = float(sys.argv[5]) if len(sys.argv) > 5 else 0.68

    torch.set_num_threads(threads)
    with open(manifest_path, "r", encoding="utf-8") as _mf:
        items = json.load(_mf)
    if not items:
        with open(out_path, "w", encoding="utf-8") as _of:
            json.dump({"clusters": []}, _of)
        return

    enc = EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=model_dir,
        run_opts={"device": "cpu"},
    )
    embs = []
    ids = []
    for it in items:
        try:
            x = load_16k(it["wav"])
            if x.size < 8000:
                continue
            e = enc.encode_batch(torch.from_numpy(x)[None]).squeeze().detach().numpy()
            e = e / (np.linalg.norm(e) + 1e-9)
            embs.append(e.astype(np.float32))
            ids.append(it["id"])
        except Exception:
            continue

    if not embs:
        with open(out_path, "w", encoding="utf-8") as _of:
            json.dump({"clusters": []}, _of)
        return

    # Простая жадная + мердж кластеризация по косинусному сходству
    clusters = []  # [{"embs": [...], "ids": [...]}]
    for cid, e in zip(ids, embs):
        best_i = -1
        best_sim = -1.0
        for i, cl in enumerate(clusters):
            centroid = np.mean(cl["embs"], axis=0)
            centroid = centroid / (np.linalg.norm(centroid) + 1e-9)
            sim = float(np.dot(e, centroid))
            if sim > best_sim:
                best_sim = sim
                best_i = i
        if best_i >= 0 and best_sim >= threshold:
            clusters[best_i]["embs"].append(e)
            clusters[best_i]["ids"].append(cid)
        else:
            clusters.append({"embs": [e], "ids": [cid]})

    # Второй проход: склейка близких кластеров
    merged = True
    while merged and len(clusters) > 1:
        merged = False
        centroids = []
        for cl in clusters:
            c = np.mean(cl["embs"], axis=0)
            centroids.append(c / (np.linalg.norm(c) + 1e-9))
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                if float(np.dot(centroids[i], centroids[j])) >= threshold + 0.04:
                    clusters[i]["embs"].extend(clusters[j]["embs"])
                    clusters[i]["ids"].extend(clusters[j]["ids"])
                    clusters.pop(j)
                    merged = True
                    break
            if merged:
                break

    out_clusters = []
    for idx, cl in enumerate(sorted(clusters, key=lambda c: -len(c["ids"])), 1):
        centroid = np.mean(cl["embs"], axis=0)
        centroid = centroid / (np.linalg.norm(centroid) + 1e-9)
        members = [
            {"id": cid, "sim": round(float(np.dot(e, centroid)), 3)}
            for cid, e in zip(cl["ids"], cl["embs"])
        ]
        members.sort(key=lambda m: -m["sim"])
        out_clusters.append({"id": idx, "members": members})

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"clusters": out_clusters}, f, ensure_ascii=False, indent=1)
    print(f"[ECAPA] Done: {len(ids)} clips -> {len(out_clusters)} clusters", flush=True)


if __name__ == "__main__":
    main()
