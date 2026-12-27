"""
Lenin Audio Books 0.4: подготовка готовой книги к отправке в Telegram.

Bot API принимает файлы до 50 МБ. Книгу больше config.TELEGRAM_MAX_FILE_MB режем на части:
по границам глав (самая поздняя граница, при которой часть ещё влезает), а если одна глава
длиннее лимита, режем её по времени. Нарезка без перекодирования (ffmpeg -c copy).
"""
import json
import os
import subprocess
from typing import Dict, List, Optional

import config


def _duration_sec(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
    ).stdout.strip()
    return float(out or 0)


def book_files(base_name: str, result: Optional[Dict] = None) -> Dict[str, str]:
    """Пути готовой книги {"mp3", "m4b", "chapters"}: из результата задания (там настоящие имена файлов),
    иначе по имени книги в output/. Имя файла книги может отличаться от имени исходника, поэтому сначала
    результат."""
    result = result or {}
    mp3 = result.get("mp3") or os.path.join(config.OUTPUT_DIR, f"{base_name}.mp3")
    m4b = result.get("m4b") or os.path.join(config.OUTPUT_DIR, f"{base_name}.m4b")
    audio = result.get("mp3") or result.get("m4b")
    chapters = result.get("chapters") or (f"{os.path.splitext(audio)[0]}_chapters.json" if audio else
                                          os.path.join(config.OUTPUT_DIR, f"{base_name}_chapters.json"))
    return {"mp3": mp3, "m4b": m4b, "chapters": chapters}


def _load_chapters(chapters_json: Optional[str]) -> List[Dict]:
    if chapters_json and os.path.exists(chapters_json):
        try:
            with open(chapters_json, "r", encoding="utf-8") as f:
                return json.load(f).get("chapters", [])
        except Exception:
            pass
    return []


def plan_cuts(duration: float, max_sec: float, chapter_starts: List[float]) -> List[float]:
    """Точки разреза [0, t1, ..., duration]: по возможности на границах глав."""
    cuts = [0.0]
    start = 0.0
    bounds = sorted(b for b in chapter_starts if 0 < b < duration)
    while duration - start > max_sec:
        # граница главы годится, если часть получается не короче половины лимита (иначе лишние мелкие части)
        cands = [b for b in bounds if start + max_sec * 0.5 <= b <= start + max_sec]
        cut = max(cands) if cands else start + max_sec
        cuts.append(cut)
        start = cut
    cuts.append(duration)
    return cuts


def split_for_telegram(path: str, chapters_json: Optional[str] = None,
                       max_mb: Optional[float] = None, out_dir: Optional[str] = None) -> List[Dict]:
    """
    Возвращает список частей [{"path", "index", "total", "label"}].
    Если файл и так влезает, возвращает его самого одной частью.
    """
    max_bytes = (max_mb or getattr(config, "TELEGRAM_MAX_FILE_MB", 48)) * 1024 * 1024
    size = os.path.getsize(path)
    if size <= max_bytes:
        return [{"path": path, "index": 1, "total": 1, "label": ""}]

    duration = _duration_sec(path)
    max_sec = max_bytes / (size / duration) * 0.95  # запас на неравномерный битрейт и теги
    chapters = _load_chapters(chapters_json)
    cuts = plan_cuts(duration, max_sec, [c["start_ms"] / 1000 for c in chapters])
    total = len(cuts) - 1

    base, ext = os.path.splitext(os.path.basename(path))
    out_dir = out_dir or os.path.join(os.path.dirname(path), "telegram_parts", base)
    os.makedirs(out_dir, exist_ok=True)

    parts = []
    for i in range(total):
        t0, t1 = cuts[i], cuts[i + 1]
        part_path = os.path.join(out_dir, f"{base} - часть {i + 1:02d} из {total:02d}{ext}")
        titles = [c["title"] for c in chapters if t0 - 1 <= c["start_ms"] / 1000 < t1 - 1]
        label = titles[0] if len(titles) == 1 else (f"{titles[0]} ... {titles[-1]}" if titles else "")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t0:.3f}", "-to", f"{t1:.3f}", "-i", path,
               "-map", "0:a", "-c", "copy", "-map_chapters", "-1", "-map_metadata", "0",
               "-metadata", f"title={base} (часть {i + 1} из {total})", "-metadata", f"track={i + 1}/{total}"]
        if ext.lower() in (".m4b", ".m4a", ".mp4"):
            cmd += ["-f", "mp4"]
        cmd.append(part_path)
        subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        parts.append({"path": part_path, "index": i + 1, "total": total, "label": label})
    return parts
