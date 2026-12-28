"""
Автоматическая гигиена диска для Lenin Audio Books:
удаление старых логов заданий, осиротевших временных папок run_*,
временных файлов /tmp/lenin_*, недописанных *.tmp в кэше и
завершённых временных сессий Студии голосов (сохранённые голоса и книги не трогаются).
"""
import os
import shutil
import tempfile
import time
from typing import Dict, Iterable

import config


def cleanup_job_logs(
    logs_dir: str,
    max_keep: int = 30,
    max_days: int = 14,
    protected_paths: Iterable[str] = (),
) -> Dict[str, int]:
    """Удаляет старые job_*.log сверх max_keep или старше max_days, не трогая активные."""
    res = {"removed": 0, "freed_bytes": 0}
    if not logs_dir or not os.path.isdir(logs_dir):
        return res
    protected = {os.path.abspath(p) for p in protected_paths if p}
    now = time.time()
    max_age = max(1, int(max_days)) * 86400
    items = []
    for entry in os.scandir(logs_dir):
        if not entry.is_file() or not entry.name.endswith(".log"):
            continue
        if os.path.abspath(entry.path) in protected:
            continue
        try:
            st = entry.stat()
            items.append((st.st_mtime, st.st_size, entry.path))
        except OSError:
            continue
    items.sort(key=lambda x: x[0], reverse=True)  # от самых новых к старым
    for idx, (mtime, size, path) in enumerate(items):
        if idx >= max_keep or (now - mtime) > max_age:
            try:
                os.remove(path)
                res["removed"] += 1
                res["freed_bytes"] += size
            except OSError:
                pass
    return res


def cleanup_temp_artifacts(
    audio_parts_dir: str,
    cache_dir: str,
    studio_dir: str,
    tmp_dir: str = "",
    has_running_jobs: bool = False,
    studio_max_days: int = 7,
) -> Dict[str, int]:
    """Удаляет осиротевшие временные папки и файлы, когда они больше не нужны."""
    res = {"removed_parts": 0, "removed_tmp": 0, "removed_cache_tmp": 0, "removed_studio": 0, "freed_bytes": 0}
    now = time.time()

    def _dir_size(p: str) -> int:
        tot = 0
        for root, _, files in os.walk(p):
            for fn in files:
                try:
                    tot += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
        return tot

    # 1. Осиротевшие output/audio_parts/run_* (только когда нет активных задач и старше 2 ч)
    if not has_running_jobs and audio_parts_dir and os.path.isdir(audio_parts_dir):
        for entry in os.scandir(audio_parts_dir):
            if not entry.is_dir() or not entry.name.startswith("run_"):
                continue
            try:
                if (now - entry.stat().st_mtime) > 7200:
                    sz = _dir_size(entry.path)
                    shutil.rmtree(entry.path, ignore_errors=True)
                    res["removed_parts"] += 1
                    res["freed_bytes"] += sz
            except OSError:
                pass

    # 2. Недописанные *.tmp / *.tmp.wav / *.try*.wav в кэше старше 2 ч
    if cache_dir and os.path.isdir(cache_dir):
        for entry in os.scandir(cache_dir):
            if not entry.is_file():
                continue
            n = entry.name
            is_junk = n.endswith(".tmp") or n.endswith(".tmp.wav") or (".try" in n and n.endswith(".wav"))
            if not is_junk:
                continue
            try:
                st = entry.stat()
                if (now - st.st_mtime) > 7200:
                    os.remove(entry.path)
                    res["removed_cache_tmp"] += 1
                    res["freed_bytes"] += st.st_size
            except OSError:
                pass

    # 3. Забытые /tmp/lenin_book_anchor_*.wav и /tmp/lenin_* старше 6 ч (от аварийно снятых процессов)
    tdir = tmp_dir or tempfile.gettempdir()
    if tdir and os.path.isdir(tdir):
        for entry in os.scandir(tdir):
            n = entry.name
            if not (n.startswith("lenin_book_anchor_") or n.startswith("lenin_v0") or n.startswith("lb_jingle_")):
                continue
            try:
                st = entry.stat()
                if (now - st.st_mtime) > 21600:
                    if entry.is_dir():
                        sz = _dir_size(entry.path)
                        shutil.rmtree(entry.path, ignore_errors=True)
                    else:
                        sz = st.st_size
                        os.remove(entry.path)
                    res["removed_tmp"] += 1
                    res["freed_bytes"] += sz
            except OSError:
                pass

    # 4. Заброшенные временные сессии Студии голосов старше studio_max_days (сохранённые голоса не трогаем)
    if studio_dir and os.path.isdir(studio_dir) and studio_max_days > 0:
        max_age = int(studio_max_days) * 86400
        for entry in os.scandir(studio_dir):
            if not entry.is_dir():
                continue
            status_path = os.path.join(entry.path, "status.json")
            try:
                st = entry.stat()
                if (now - st.st_mtime) <= max_age:
                    continue
                if os.path.exists(status_path):
                    import json
                    with open(status_path, "r", encoding="utf-8") as sf:
                        sd = json.load(sf)
                    if sd.get("status") == "running":
                        continue
                sz = _dir_size(entry.path)
                shutil.rmtree(entry.path, ignore_errors=True)
                res["removed_studio"] += 1
                res["freed_bytes"] += sz
            except Exception:
                pass

    return res


def rotate_text_log(path: str, max_bytes: int = 5 * 1024 * 1024, keep_bytes: int = 1024 * 1024) -> bool:
    """Обрезает текстовый лог (например web.log), если он вырос сверх max_bytes."""
    try:
        if path and os.path.exists(path) and os.path.getsize(path) > max_bytes:
            with open(path, "rb") as f:
                f.seek(-keep_bytes, os.SEEK_END)
                tail = f.read()
            nl = tail.find(b"\n")
            if 0 <= nl < 2048:
                tail = tail[nl + 1:]
            with open(path, "wb") as f:
                f.write(tail)
            return True
    except OSError:
        pass
    return False


def run_housekeeping(has_running_jobs: bool = False, protected_logs: Iterable[str] = ()) -> Dict[str, object]:
    """Единая безопасная уборка мусора и логов на Freeman (никогда не бросает исключений)."""
    out: Dict[str, object] = {}
    try:
        logs_dir = os.path.join(config.DATA_DIR, "logs")
        out["logs"] = cleanup_job_logs(
            logs_dir,
            max_keep=getattr(config, "JOB_LOGS_MAX_KEEP", 30),
            max_days=getattr(config, "JOB_LOGS_MAX_DAYS", 14),
            protected_paths=protected_logs,
        )
    except Exception:
        out["logs"] = {}
    try:
        out["temp"] = cleanup_temp_artifacts(
            audio_parts_dir=getattr(config, "AUDIO_PARTS_DIR", ""),
            cache_dir=getattr(config, "CACHE_DIR", ""),
            studio_dir=getattr(config, "VOICE_STUDIO_DIR", os.path.join(config.DATA_DIR, "voice_studio")),
            has_running_jobs=has_running_jobs,
            studio_max_days=getattr(config, "STUDIO_TEMP_MAX_DAYS", 7),
        )
    except Exception:
        out["temp"] = {}
    return out

