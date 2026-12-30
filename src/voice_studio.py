"""
Студия голосов из аудиокниг (Lenin Audio Books, Этап 3).
Парсит аудиокнигу: извлечение окна -> Whisper (сегменты + текст) -> оценка чистоты (пол шума/музыки, F0)
-> нарезка 5-11.5 с (48 kHz mono) -> ECAPA-кластеризация -> тест клонирования ESpeech/Qwen ->
добавление в комплекс (assets/voices_ref + data/custom_voices.json + assets/voice_samples).
"""
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional

import numpy as np

import config

ALLOWED_ROOTS = ("/mnt/city17", "/home/dark")
AUDIO_EXTS = (".mp3", ".m4b", ".m4a", ".wav", ".ogg", ".flac", ".opus")
_SESSION_LOCK = threading.Lock()
_ACTIVE_SESSIONS = set()
_ACTIVE_PROCS: Dict[str, subprocess.Popen] = {}
_CANCEL_EVENTS: Dict[str, threading.Event] = {}


class _SessionCancelled(Exception):
    pass


def _is_cancelled(sid: str) -> bool:
    with _SESSION_LOCK:
        ev = _CANCEL_EVENTS.get(sid)
    return bool(ev and ev.is_set())


def _kill_proc(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
    except Exception:
        pass


def get_active_session_id() -> Optional[str]:
    with _SESSION_LOCK:
        for sid in _ACTIVE_SESSIONS:
            return sid
    return None


def cancel_session(sid: str) -> Dict:
    sdir = _session_dir(sid)
    with _SESSION_LOCK:
        ev = _CANCEL_EVENTS.get(sid)
        if ev is not None:
            ev.set()
        proc = _ACTIVE_PROCS.get(sid)
        active = sid in _ACTIVE_SESSIONS
    if proc is not None:
        _kill_proc(proc)
    if os.path.isdir(sdir):
        _update_status(sid, 0, "Отменено", "Разбор остановлен пользователем", status="cancelled", error="")
    return {"ok": True, "session_id": sid, "was_active": active}


def _run_cancellable(sid: str, cmd: List[str], timeout: float = 300.0,
                     stall_timeout: Optional[float] = None, on_line=None) -> str:
    if _is_cancelled(sid):
        raise _SessionCancelled()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    with _SESSION_LOCK:
        _ACTIVE_PROCS[sid] = proc
    last_activity = [time.monotonic()]
    out_tail: List[str] = []
    err_tail: List[str] = []

    def _drain_stdout():
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                last_activity[0] = time.monotonic()
                out_tail.append(line)
                if len(out_tail) > 40:
                    del out_tail[:20]
                if on_line is not None:
                    try:
                        on_line(line)
                    except Exception:
                        pass
        except Exception:
            pass

    def _drain_stderr():
        try:
            for raw in proc.stderr:
                line = raw.rstrip("\r\n")
                err_tail.append(line)
                if len(err_tail) > 40:
                    del err_tail[:20]
        except Exception:
            pass

    t_out = threading.Thread(target=_drain_stdout, daemon=True)
    t_err = threading.Thread(target=_drain_stderr, daemon=True)
    t_out.start()
    t_err.start()
    start_ts = time.monotonic()
    try:
        while proc.poll() is None:
            if _is_cancelled(sid):
                _kill_proc(proc)
                raise _SessionCancelled()
            now = time.monotonic()
            if stall_timeout and (now - last_activity[0] > stall_timeout):
                _kill_proc(proc)
                raise RuntimeError(f"Процесс завис (нет прогресса более {int(stall_timeout)} с)")
            if timeout and (now - start_ts > timeout):
                _kill_proc(proc)
                raise RuntimeError(f"Превышен лимит времени ({int(timeout)} с)")
            time.sleep(0.35)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        if _is_cancelled(sid):
            raise _SessionCancelled()
        rc = proc.returncode
        if rc != 0:
            msg = "\n".join(err_tail[-12:] or out_tail[-12:])[-400:]
            raise RuntimeError(f"Код возврата {rc}: {msg}")
        return "\n".join(out_tail)
    finally:
        with _SESSION_LOCK:
            if _ACTIVE_PROCS.get(sid) is proc:
                _ACTIVE_PROCS.pop(sid, None)
        try:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        except Exception:
            pass
_ACCENTOR = None
_ACCENTOR_LOCK = threading.Lock()
_SID_RE = re.compile(r"^st_[0-9_]+_[0-9a-f]{4}$")


def create_session_dir():
    """Создаёт папку новой сессии (включая подпапку source) и возвращает (sid, sdir)."""
    sid = time.strftime("st_%Y%m%d_%H%M%S_") + secrets.token_hex(2)
    sdir = _session_dir(sid)
    os.makedirs(os.path.join(sdir, "source"), exist_ok=True)
    return sid, sdir


def _session_dir(sid: str) -> str:
    if not sid or not _SID_RE.match(sid):
        raise ValueError("Некорректный ID сессии")
    base = os.path.abspath(config.VOICE_STUDIO_DIR)
    p = os.path.abspath(os.path.join(base, sid))
    if os.path.dirname(p) != base:
        raise ValueError("Недопустимый путь сессии")
    return p


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _read_json(path: str, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def browse_server_dir(path: str = "/mnt/city17") -> Dict:
    """Безопасный просмотр папок и аудиофайлов внутри ALLOWED_ROOTS."""
    target = os.path.abspath(path or "/mnt/city17")
    if not any(target == r or target.startswith(r + os.sep) for r in ALLOWED_ROOTS):
        return {"ok": False, "error": "Доступ разрешён только внутри /mnt/city17 и /home/dark"}
    if not os.path.isdir(target):
        return {"ok": False, "error": "Папка не найдена"}
    dirs = []
    files = []
    try:
        for name in sorted(os.listdir(target), key=lambda x: x.lower()):
            if name.startswith("."):
                continue
            full = os.path.join(target, name)
            try:
                if os.path.isdir(full):
                    dirs.append({"name": name, "path": full})
                elif name.lower().endswith(AUDIO_EXTS):
                    sz_mb = round(os.path.getsize(full) / 1048576.0, 2)
                    files.append({"name": name, "path": full, "size_mb": sz_mb})
            except OSError:
                continue
    except OSError as e:
        return {"ok": False, "error": f"Не удалось прочитать папку: {e}"}
    parent = os.path.dirname(target)
    if not any(parent == r or parent.startswith(r + os.sep) for r in ALLOWED_ROOTS):
        parent = ""
    return {
        "ok": True,
        "path": target,
        "parent": parent,
        "roots": list(ALLOWED_ROOTS),
        "dirs": dirs[:200],
        "files": files[:200],
    }


def _estimate_f0_autocorr(x: np.ndarray, sr: int = 16000) -> float:
    """Быстрая оценка медианного F0 (65-320 Гц) без обязательного parselmouth."""
    win = int(sr * 0.04)
    hop = int(sr * 0.02)
    min_lag = int(sr / 320.0)
    max_lag = int(sr / 65.0)
    vals = []
    if len(x) < win + max_lag:
        return 120.0
    rms_all = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
    for start in range(0, len(x) - win, hop):
        fr = x[start:start + win]
        if float(np.sqrt(np.mean(fr ** 2))) < rms_all * 0.55:
            continue
        fr = fr - np.mean(fr)
        ac = np.correlate(fr, fr, mode="full")[win - 1:]
        if ac[0] <= 1e-9:
            continue
        seg = ac[min_lag:max_lag]
        if seg.size == 0:
            continue
        idx = int(np.argmax(seg))
        if seg[idx] / ac[0] > 0.32:
            vals.append(sr / float(min_lag + idx))
    return float(np.median(vals)) if vals else 120.0


def analyze_clip_metrics(x_16k: np.ndarray, sr: int = 16000) -> Dict:
    """Оценка качества клипа: пол шума/музыки (как в music_check.py), тональность тишины, F0, пол."""
    if x_16k.size < sr // 2:
        return {
            "noise_floor_db": -10.0,
            "tonal_ratio": 1.0,
            "f0_hz": 120,
            "gender": "male",
            "quality_score": 0,
            "quality_label": "Шум/музыка",
        }
    hop = max(1, int(sr * 0.02))
    n = len(x_16k) // hop
    fr = x_16k[:n * hop].reshape(n, hop)
    db = 20.0 * np.log10(np.sqrt(np.mean(fr ** 2, axis=1)) + 1e-9)
    p95 = float(np.percentile(db, 95))
    p10 = float(np.percentile(db, 10))
    floor_db = round(p10 - p95, 1)
    quiet = fr[db <= np.percentile(db, 20)]
    ton = 0
    hann = np.hanning(hop)
    for f in quiet:
        s = np.abs(np.fft.rfft(f * hann)) + 1e-9
        flat = float(np.exp(np.mean(np.log(s))) / np.mean(s))
        if flat < 0.15:
            ton += 1
    tonal_ratio = round(ton / float(max(1, len(quiet))), 2)

    f0 = _estimate_f0_autocorr(x_16k, sr)
    try:
        import parselmouth
        snd = parselmouth.Sound(x_16k.astype(np.float64), sampling_frequency=sr)
        pitch = snd.to_pitch(pitch_floor=60, pitch_ceiling=380)
        v = pitch.selected_array["frequency"]
        v = v[v > 0]
        if v.size >= 10:
            f0 = float(np.median(v))
    except Exception:
        pass

    gender = "male" if f0 < 165.0 else "female"
    # Балл чистоты 0..100
    score_floor = max(0.0, min(60.0, (-floor_db - 10.0) * 2.0))
    score_ton = max(0.0, min(40.0, (1.0 - tonal_ratio) * 40.0))
    score = int(round(score_floor + score_ton))
    if floor_db <= -30.0 and tonal_ratio < 0.35:
        label = "Чистый"
    elif floor_db <= -22.0 and tonal_ratio < 0.55:
        label = "Средний"
    else:
        label = "Шум/музыка"
    return {
        "noise_floor_db": floor_db,
        "tonal_ratio": tonal_ratio,
        "f0_hz": int(round(f0)),
        "gender": gender,
        "quality_score": score,
        "quality_label": label,
    }


def build_candidates(segments: List[Dict], min_dur: float = 5.0, max_dur: float = 11.5) -> List[Dict]:
    """Склеивает соседние сегменты Whisper в кандидаты длиной min_dur..max_dur секунд."""
    cands = []
    cur = None
    for seg in segments or []:
        t0 = float(seg.get("start", 0.0))
        t1 = float(seg.get("end", t0))
        txt = (seg.get("text") or "").strip()
        if not txt or t1 <= t0:
            continue
        if cur is None:
            cur = {"start": t0, "end": t1, "text": txt}
            continue
        gap = t0 - cur["end"]
        new_dur = t1 - cur["start"]
        if gap <= 0.85 and new_dur <= max_dur:
            cur["end"] = t1
            cur["text"] = (cur["text"] + " " + txt).strip()
            if new_dur >= min_dur and txt.endswith((".", "!", "?", "…")):
                cands.append(cur)
                cur = None
        else:
            dur = cur["end"] - cur["start"]
            if min_dur <= dur <= max_dur:
                cands.append(cur)
            cur = {"start": t0, "end": t1, "text": txt} if (t1 - t0) <= max_dur else None
    if cur is not None:
        dur = cur["end"] - cur["start"]
        if min_dur <= dur <= max_dur:
            cands.append(cur)
    # Отсеиваем слишком короткие по словам
    out = []
    for c in cands:
        if len(c["text"].split()) >= 5:
            c["dur"] = round(c["end"] - c["start"], 2)
            out.append(c)
    return out


def _update_status(sid: str, pct: int, stage: str, msg: str = "", status: str = "running", error: str = "") -> None:
    sdir = _session_dir(sid)
    st_path = os.path.join(sdir, "status.json")
    cur = _read_json(st_path, {"id": sid, "log": []})
    log = list(cur.get("log") or [])
    if msg:
        ts = time.strftime("%H:%M:%S")
        log.append(f"[{ts}] {msg}")
        log = log[-80:]
    cur.update({
        "id": sid,
        "status": status,
        "progress": pct,
        "stage": stage,
        "error": error,
        "log": log,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    _write_json(st_path, cur)


def _run_parse_session(sid: str, source_path: str, start_min: float, max_min: float, max_clusters: int) -> None:
    sdir = _session_dir(sid)
    clips_dir = os.path.join(sdir, "clips")
    os.makedirs(clips_dir, exist_ok=True)
    os.makedirs(os.path.join(sdir, "clones"), exist_ok=True)
    wav_16k = os.path.join(sdir, "window_16k.wav")
    asr_json = os.path.join(sdir, "asr.json")
    try:
        # 1. Извлечение окна 16 kHz mono
        _update_status(sid, 8, "Извлечение аудио", f"Читаю {os.path.basename(source_path)}...")
        cmd = ["ffmpeg", "-y", "-v", "error"]
        if start_min and start_min > 0:
            cmd += ["-ss", str(start_min * 60.0)]
        cmd += ["-i", source_path]
        if max_min and max_min > 0:
            cmd += ["-t", str(max_min * 60.0)]
        cmd += ["-ac", "1", "-ar", "16000", wav_16k]
        _run_cancellable(sid, cmd, timeout=600)

        import soundfile as sf
        audio_dur = 0.0
        try:
            audio_dur = float(sf.info(wav_16k).duration or 0.0)
        except Exception:
            audio_dur = 0.0
        dur_min = audio_dur / 60.0
        _update_status(
            sid, 18, "Распознавание речи (Whisper)",
            f"Извлечено {dur_min:.1f} мин аудио. Запускаю faster-whisper на CPU (быстрый режим)...",
        )

        # 2. Whisper сегментация и текст с живым прогрессом и защитой от зависания
        asr_script = os.path.join(config.PROJECT_ROOT, "tools", "studio_asr.py")
        asr_start = [None]
        last_ui_ts = [0.0]
        last_log_ts = [0.0]

        def _on_asr_line(line: str):
            if not line.startswith("PROGRESS "):
                return
            parts = line.split()
            if len(parts) < 4:
                return
            try:
                pos_s = float(parts[1])
                tot_s = float(parts[2]) or audio_dur or 1.0
                seg_n = int(parts[3])
            except ValueError:
                return
            now = time.monotonic()
            if asr_start[0] is None:
                asr_start[0] = now
            if now - last_ui_ts[0] < 2.0 and pos_s < tot_s:
                return
            last_ui_ts[0] = now
            frac = max(0.0, min(1.0, pos_s / max(tot_s, 1.0)))
            pct = 18 + int(frac * 44)
            elapsed = max(0.5, now - asr_start[0])
            spd = pos_s / elapsed if pos_s >= 10.0 else 0.0
            eta_txt = ""
            if spd > 0.1 and tot_s > pos_s:
                eta_min = (tot_s - pos_s) / spd / 60.0
                eta_txt = f" · осталось ~{eta_min:.1f} мин" if eta_min >= 1.0 else f" · осталось ~{int((tot_s - pos_s) / spd)} с"
            stage_txt = f"Whisper: {pos_s / 60.0:.1f}/{tot_s / 60.0:.1f} мин ({seg_n} сегм.){eta_txt}"
            log_msg = ""
            if now - last_log_ts[0] >= 20.0 and pos_s > 0:
                last_log_ts[0] = now
                spd_txt = f"{spd:.1f}x" if spd > 0 else "..."
                log_msg = f"Whisper: {pos_s / 60.0:.1f} / {tot_s / 60.0:.1f} мин · сегментов: {seg_n} · скорость {spd_txt}{eta_txt}"
            _update_status(sid, pct, stage_txt, log_msg)

        asr_timeout = max(3600.0, audio_dur * 2.5)
        try:
            _run_cancellable(
                sid,
                [config.ASR_PYTHON, asr_script, wav_16k, asr_json, config.ASR_MODEL, str(config.ASR_THREADS)],
                timeout=asr_timeout,
                stall_timeout=360.0,
                on_line=_on_asr_line,
            )
        except _SessionCancelled:
            raise
        except Exception as exc:
            raise RuntimeError(f"Whisper error: {exc}") from exc

        segments = _read_json(asr_json, [])
        _update_status(sid, 64, "Оценка чистоты и нарезка", f"Whisper завершён: найдено сегментов: {len(segments)}")

        # 3. Сборка кандидатов и метрики качества (читаем кусками из WAV без загрузки гигабайтов в RAM)
        cands = build_candidates(segments, min_dur=5.0, max_dur=11.5)
        if not cands:
            raise RuntimeError("Не найдено подходящих фраз длиной 5-11.5 с (попробуй увеличить окно анализа)")

        scored = []
        with sf.SoundFile(wav_16k, "r") as wf:
            sr_w = int(wf.samplerate)
            total_frames = len(wf)
            for c in cands:
                if _is_cancelled(sid):
                    raise _SessionCancelled()
                i0 = max(0, int(c["start"] * sr_w))
                i1 = min(total_frames, int(c["end"] * sr_w))
                if i1 <= i0:
                    continue
                wf.seek(i0)
                chunk = wf.read(i1 - i0, dtype="float32")
                if chunk.ndim > 1:
                    chunk = chunk.mean(axis=1)
                m = analyze_clip_metrics(chunk, sr_w)
                rec = dict(c, **m)
                scored.append(rec)

        # Равномерный отбор клипов по всей длине записи: 150 для длинных книг, 80 для коротких окон
        scored.sort(key=lambda r: (r["quality_score"], 1 if r["text"].endswith((".", "!", "?", "…")) else 0), reverse=True)
        clip_limit = 150 if (not max_min or max_min >= 30) else 80
        if len(scored) > clip_limit:
            max_end = max((r.get("end", 0.0) for r in scored), default=0.0) or 1.0
            n_bins = 10
            bins = [[] for _ in range(n_bins)]
            for r in scored:
                bi = min(n_bins - 1, int(max(0.0, r.get("start", 0.0)) / max_end * n_bins))
                bins[bi].append(r)
            picked = []
            picked_ids = set()
            per_bin = max(1, clip_limit // n_bins)
            for b in bins:
                for r in b[:per_bin]:
                    picked.append(r)
                    picked_ids.add(id(r))
            if len(picked) < clip_limit:
                for r in scored:
                    if id(r) not in picked_ids:
                        picked.append(r)
                        if len(picked) >= clip_limit:
                            break
            scored = picked[:clip_limit]
        else:
            scored = scored[:clip_limit]

        manifest = []
        clip_map = {}
        total_cut = len(scored)
        for idx, rec in enumerate(scored, 1):
            if _is_cancelled(sid):
                raise _SessionCancelled()
            cid = f"cand_{idx:03d}"
            out_wav = os.path.join(clips_dir, f"{cid}.wav")
            t0 = max(0.0, start_min * 60.0 + rec["start"])
            dur = rec["end"] - rec["start"]
            _run_cancellable(
                sid,
                ["ffmpeg", "-y", "-v", "error", "-ss", f"{t0:.3f}", "-t", f"{dur:.3f}",
                 "-i", source_path, "-ac", "1", "-ar", "48000", out_wav],
                timeout=60,
            )
            rec["id"] = cid
            rec["wav_name"] = f"{cid}.wav"
            rec["audio_url"] = f"/voice_studio/audio/{sid}/clips/{cid}.wav"
            rec["abs_start_s"] = round(t0, 2)
            manifest.append({"id": cid, "wav": out_wav})
            clip_map[cid] = rec
            if idx % 20 == 0 or idx == total_cut:
                cut_pct = 66 + int(idx / max(total_cut, 1) * 14)
                _update_status(sid, cut_pct, f"Нарезка клипов: {idx}/{total_cut}")

        # 4. ECAPA-кластеризация (с мягким откатом по F0)
        _update_status(sid, 82, "Кластеризация голосов", f"Нарезано клипов: {len(manifest)}. Группирую по тембру...")
        clusters = []
        ecapa_script = os.path.join(config.PROJECT_ROOT, "tools", "studio_ecapa.py")
        man_path = os.path.join(sdir, "manifest.json")
        ec_out = os.path.join(sdir, "clusters.json")
        _write_json(man_path, manifest)
        try:
            _run_cancellable(
                sid,
                [config.TIMBRE_PYTHON, ecapa_script, man_path, ec_out, config.TIMBRE_MODEL_DIR, str(config.TIMBRE_THREADS)],
                timeout=600,
            )
            if os.path.exists(ec_out):
                ec_data = _read_json(ec_out, {})
                ec_list = ec_data.get("clusters") or []
                if max_clusters and max_clusters > 0:
                    ec_list = ec_list[:max_clusters]
                for cl in ec_list:
                    members = []
                    for mem in cl.get("members") or []:
                        if mem["id"] in clip_map:
                            cobj = dict(clip_map[mem["id"]])
                            cobj["cluster_sim"] = mem.get("sim", 1.0)
                            members.append(cobj)
                    if members:
                        members.sort(key=lambda m: (m["quality_score"], m.get("cluster_sim", 0)), reverse=True)
                        clusters.append(members[:5])
        except _SessionCancelled:
            raise
        except Exception as e:
            _update_status(sid, 88, "Кластеризация голосов", f"ECAPA недоступна, группирую по F0: {e}")

        if not clusters:
            # Откат: простые корзины по F0
            buckets = {}
            for rec in clip_map.values():
                b = int(rec["f0_hz"] // 25) * 25
                buckets.setdefault(b, []).append(rec)
            b_keys = sorted(buckets.keys())
            if max_clusters and max_clusters > 0:
                b_keys = b_keys[:max_clusters]
            for b in b_keys:
                ms = sorted(buckets[b], key=lambda m: m["quality_score"], reverse=True)[:5]
                clusters.append(ms)

        out_clusters = []
        for idx, members in enumerate(clusters, 1):
            f0_med = int(round(np.median([m["f0_hz"] for m in members])))
            g = "male" if f0_med < 165 else "female"
            best_q = members[0]["quality_label"]
            out_clusters.append({
                "id": idx,
                "label": f"Голос #{idx}",
                "f0_hz": f0_med,
                "gender": g,
                "quality_label": best_q,
                "count": len(members),
                "clips": members,
            })

        session_data = {
            "id": sid,
            "source_name": os.path.basename(source_path),
            "source_path": source_path,
            "start_min": start_min,
            "max_min": max_min,
            "total_clips": len(manifest),
            "clusters": out_clusters,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _write_json(os.path.join(sdir, "session.json"), session_data)
        _update_status(
            sid, 100, "Готово",
            f"Найдено голосов: {len(out_clusters)} (клипов: {len(manifest)})",
            status="done",
        )
    except _SessionCancelled:
        _update_status(sid, 0, "Отменено", "Разбор остановлен пользователем", status="cancelled", error="")
    except Exception as e:
        _update_status(sid, 0, "Ошибка", str(e), status="error", error=str(e))
    finally:
        # Всегда удаляем большой промежуточный window_16k.wav (даже при ошибке или отмене)
        try:
            if os.path.exists(wav_16k):
                os.remove(wav_16k)
        except OSError:
            pass
        with _SESSION_LOCK:
            _ACTIVE_SESSIONS.discard(sid)
            _CANCEL_EVENTS.pop(sid, None)
            _ACTIVE_PROCS.pop(sid, None)

def start_parse_job(
    source_path: str,
    start_min: float = 0.0,
    max_min: float = 15.0,
    max_clusters: int = 0,
    precreated_sid: Optional[str] = None,
) -> str:
    if not os.path.exists(source_path):
        raise FileNotFoundError(f"Файл не найден: {source_path}")
    if precreated_sid:
        sid = precreated_sid
        sdir = _session_dir(sid)
        os.makedirs(sdir, exist_ok=True)
    else:
        sid = time.strftime("st_%Y%m%d_%H%M%S_") + secrets.token_hex(2)
        sdir = _session_dir(sid)
        os.makedirs(sdir, exist_ok=True)
    with _SESSION_LOCK:
        others = [x for x in _ACTIVE_SESSIONS if x != sid]
        if others:
            raise RuntimeError(f"Уже идёт разбор сессии {others[0]}: дождись окончания или нажми «Отменить разбор»")
        _ACTIVE_SESSIONS.add(sid)
        _CANCEL_EVENTS[sid] = threading.Event()
    _write_json(os.path.join(sdir, "status.json"), {
        "id": sid,
        "status": "running",
        "progress": 2,
        "stage": "Запуск",
        "source_name": os.path.basename(source_path),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "log": [f"[{time.strftime('%H:%M:%S')}] Старт анализа: {os.path.basename(source_path)}"],
        "error": "",
    })
    t = threading.Thread(
        target=_run_parse_session,
        args=(sid, source_path, float(start_min or 0), float(max_min or 0), int(max_clusters or 0)),
        daemon=True,
    )
    t.start()
    return sid


def _mark_if_interrupted(sid: str, sdir: str, st: dict) -> dict:
    if st and st.get("status") == "running":
        with _SESSION_LOCK:
            alive = sid in _ACTIVE_SESSIONS
        if not alive:
            st = dict(st)
            st["status"] = "interrupted"
            st["stage"] = "Прервано"
            st["error"] = "Разбор был прерван перезапуском сервера"
            _write_json(os.path.join(sdir, "status.json"), st)
    return st


def _norm_ref_text(s: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", " ", str(s or "").lower()).strip()


def _guess_clip_mood(text: str, noise_floor_db: float = -40.0, dur: float = 8.0) -> str:
    """Грубая эвристика эмоции клипа для подсказки оператору (человек всегда подтверждает)."""
    t = str(text or "").strip()
    tl = t.lower()
    if t.count("!") >= 2 or re.search(r"\b(убью|прочь|молчать|пошёл|сдохни|чёрт|гад|предател|атака|вперёд|огонь)\b", tl):
        return "angry"
    if re.search(r"\b(шёпот|тише|тсс|шепн|неслышно)\b", tl):
        return "whisper"
    if re.search(r"\b(ха-ха|хе-хе|смешн|шутк|хи-хи|дурак|нелеп)\b", tl):
        return "comic"
    if re.search(r"\b(боюсь|страшн|ужас|тревог|беда|гибель|помоги)\b", tl):
        return "tense"
    if re.search(r"\b(груст|печал|плач|слёз|тоск|жаль|прости)\b", tl):
        return "sad"
    if re.search(r"\b(ура|рад|счаст|прекрасн|чудесн|улыб)\b", tl):
        return "joy"
    return "neutral"


def _annotate_added_voices(sess: Optional[Dict]) -> Optional[Dict]:
    """Помечает клипы и кластеры, уже добавленные в комплекс (по added_voice_id или тексту ref_text)."""
    if not isinstance(sess, dict):
        return sess
    config.load_custom_voices()
    existing_custom = {vid: info for vid, info in config.VOICE_CATALOG.items() if info.get("custom")}
    by_ref = {}
    for vid, info in existing_custom.items():
        nt = _norm_ref_text(info.get("ref_text") or "")
        if len(nt) >= 15 and nt not in by_ref:
            by_ref[nt] = {"id": vid, "name": info.get("name") or vid}

    added_clusters = 0
    added_clips = 0
    for cl in sess.get("clusters") or []:
        cl_added = []
        seen_ids = set()
        for c in cl.get("clips") or []:
            info = None
            explicit = c.get("added_voice_id")
            if explicit and explicit in existing_custom:
                info = {"id": explicit, "name": existing_custom[explicit].get("name") or explicit}
            else:
                nt = _norm_ref_text(c.get("text") or "")
                if len(nt) >= 15 and nt in by_ref:
                    info = dict(by_ref[nt])
            c["added_voice"] = info
            if not c.get("mood_hint"):
                c["mood_hint"] = _guess_clip_mood(c.get("text", ""), float(c.get("noise_floor_db") or -40.0), float(c.get("dur") or 8.0))
            if not c.get("tempo_band"):
                c["tempo_band"] = config.tempo_band(c.get("text", ""), float(c.get("dur") or 0.0))
            if info:
                added_clips += 1
                if info["id"] not in seen_ids:
                    seen_ids.add(info["id"])
                    cl_added.append(info)
        cl["added_voices"] = cl_added
        if cl_added:
            added_clusters += 1
    sess["added_clusters_count"] = added_clusters
    sess["added_clips_count"] = added_clips
    return sess


def get_session(sid: str) -> Dict:
    sdir = _session_dir(sid)
    if not os.path.isdir(sdir):
        return {"ok": False, "error": "Сессия не найдена"}
    st = _read_json(os.path.join(sdir, "status.json"), {})
    st = _mark_if_interrupted(sid, sdir, st)
    sess = _read_json(os.path.join(sdir, "session.json"), None)
    sess = _annotate_added_voices(sess)
    return {"ok": True, "status": st, "session": sess}


def list_sessions() -> List[Dict]:
    out = []
    if not os.path.isdir(config.VOICE_STUDIO_DIR):
        return out
    for name in sorted(os.listdir(config.VOICE_STUDIO_DIR), reverse=True):
        if not _SID_RE.match(name):
            continue
        sdir = os.path.join(config.VOICE_STUDIO_DIR, name)
        st = _read_json(os.path.join(sdir, "status.json"), {})
        st = _mark_if_interrupted(name, sdir, st)
        sess = _read_json(os.path.join(sdir, "session.json"), {}) or {}
        out.append({
            "id": name,
            "source_name": st.get("source_name") or sess.get("source_name") or name,
            "status": st.get("status", "unknown"),
            "progress": st.get("progress", 0),
            "clusters": len(sess.get("clusters") or []),
            "created": st.get("created") or sess.get("created") or "",
        })
    return out[:30]


def _workbench_state_path() -> str:
    return os.path.join(config.VOICE_STUDIO_DIR, "workbench_state.json")


def get_archived_workbench_ids() -> set:
    """ID пользовательских голосов, которые уже приняты и убраны с рабочего стола Студии (остаются в комплексе)."""
    st = _read_json(_workbench_state_path(), {})
    raw = st.get("archived_voice_ids") if isinstance(st, dict) else []
    return {str(x).strip() for x in (raw or []) if str(x).strip()}


def _save_archived_workbench_ids(ids: set) -> None:
    os.makedirs(config.VOICE_STUDIO_DIR, exist_ok=True)
    _write_json(_workbench_state_path(), {"archived_voice_ids": sorted(ids)})


def _unarchive_workbench_voice(vid: str) -> None:
    ids = get_archived_workbench_ids()
    if vid in ids:
        ids.discard(vid)
        _save_archived_workbench_ids(ids)


def _dir_size_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def finish_and_clear_workbench() -> Dict:
    """Завершает текущий разбор аудиокниги:
    - Все добавленные голоса ОСТАЮТСЯ в комплексе, но убираются с активного рабочего стола в свёрнутый архив.
    - Все завершённые/прерванные временные сессии (клипы, клоны, исходники в data/voice_studio/st_*) удаляются с диска.
    """
    config.load_custom_voices()
    custom_ids = {vid for vid, info in config.VOICE_CATALOG.items() if info.get("custom")}
    archived = get_archived_workbench_ids() | custom_ids
    # Убираем из архива ID голосов, которых уже нет в каталоге
    archived = archived & custom_ids
    _save_archived_workbench_ids(archived)

    removed_sessions = 0
    skipped_running = 0
    freed_bytes = 0
    if os.path.isdir(config.VOICE_STUDIO_DIR):
        with _SESSION_LOCK:
            active_now = set(_ACTIVE_SESSIONS)
        for name in sorted(os.listdir(config.VOICE_STUDIO_DIR)):
            if not _SID_RE.match(name):
                continue
            if name in active_now:
                skipped_running += 1
                continue
            sdir = os.path.join(config.VOICE_STUDIO_DIR, name)
            if os.path.isdir(sdir):
                freed_bytes += _dir_size_bytes(sdir)
                shutil.rmtree(sdir, ignore_errors=True)
                removed_sessions += 1

    return {
        "ok": True,
        "archived_voices": len(archived),
        "sessions_removed": removed_sessions,
        "skipped_running": skipped_running,
        "freed_mb": round(freed_bytes / (1024.0 * 1024.0), 1),
    }


def delete_session(sid: str) -> Dict:
    sdir = _session_dir(sid)
    with _SESSION_LOCK:
        is_running = sid in _ACTIVE_SESSIONS
    if is_running:
        cancel_session(sid)
        for _ in range(30):
            with _SESSION_LOCK:
                if sid not in _ACTIVE_SESSIONS:
                    break
            time.sleep(0.1)
    if not os.path.isdir(sdir):
        return {"ok": False, "error": "Сессия не найдена"}
    shutil.rmtree(sdir, ignore_errors=True)
    return {"ok": True, "id": sid}


def _espeech_post(base: str, path: str, body: dict, timeout: float = 180.0):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + path, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers.items())
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers.items())


def _safe_stress(text: str) -> str:
    global _ACCENTOR
    try:
        with _ACCENTOR_LOCK:
            if _ACCENTOR is None:
                from silero_stress import load_accentor
                _ACCENTOR = load_accentor()
        return _ACCENTOR(text, stress_single_vowel=False)
    except Exception:
        return text


def test_clone_clip(sid: str, clip_id: str, ref_text: str, test_text: str, engine_mode: str = "espeech") -> Dict:
    """Тестовое клонирование выбранного клипа на ноутбуке (ESpeech или Qwen)."""
    sdir = _session_dir(sid)
    clip_safe = os.path.basename(str(clip_id or ""))
    if not re.match(r"^cand_[0-9]{3}$", clip_safe):
        return {"ok": False, "error": "Некорректный ID клипа"}
    clip_path = os.path.join(sdir, "clips", f"{clip_safe}.wav")
    if not os.path.exists(clip_path):
        return {"ok": False, "error": "Файл клипа не найден"}
    ref_text = (ref_text or "").strip()
    test_text = (test_text or "").strip() or "Привет! Это тестовая фраза для проверки нового голоса."
    if not ref_text:
        return {"ok": False, "error": "Заполни текст образца"}

    from src import espeech_link
    base, _ = espeech_link.find(timeout=4.0)
    if not base:
        return {
            "ok": False,
            "error": "Ноутбук ESpeech сейчас не подключён. Подключи его на главной странице, чтобы послушать тестовый клон.",
        }

    engine_mode = "qwen" if engine_mode == "qwen" else "espeech"
    with open(clip_path, "rb") as _cf:
        wav_bytes = _cf.read()
    vname = f"studio_{sid}_{clip_safe}_{engine_mode}"
    payload = {
        "name": vname,
        "text": ref_text,
        "stressed": _safe_stress(ref_text),
        "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
    }
    if engine_mode == "qwen":
        payload["qwen"] = "ru-stress"
    code, body, _ = _espeech_post(base, "/voice", payload, timeout=180.0)
    if code != 200:
        return {"ok": False, "error": f"Ноутбук не принял образец: {code} {body[:200]!r}"}

    t_body = {"voice": vname, "text": test_text, "stressed": _safe_stress(test_text)}
    code2, audio_bytes, hdrs = _espeech_post(base, "/tts", t_body, timeout=180.0)
    if code2 != 200:
        return {"ok": False, "error": f"Ошибка синтеза клона: {code2} {audio_bytes[:200]!r}"}

    h8 = hashlib.sha256((ref_text + "|" + test_text).encode("utf-8")).hexdigest()[:8]
    clone_name = f"{clip_safe}_{engine_mode}_{h8}.wav"
    clone_path = os.path.join(sdir, "clones", clone_name)
    os.makedirs(os.path.dirname(clone_path), exist_ok=True)
    with open(clone_path, "wb") as f:
        f.write(audio_bytes)
    return {
        "ok": True,
        "audio_url": f"/voice_studio/audio/{sid}/clones/{clone_name}",
        "clone_file": clone_name,
        "engine": hdrs.get("X-Engine", engine_mode),
    }


def rename_cluster(sid: str, cluster_id: int, label: str) -> Dict:
    """Сохраняет пользовательскую подпись кластера (например: Граф Девиль, весёлый алкаш) в session.json."""
    sdir = _session_dir(sid)
    sess_path = os.path.join(sdir, "session.json")
    if not os.path.exists(sess_path):
        return {"ok": False, "error": "Сессия не найдена"}
    sess = _read_json(sess_path, {})
    clean = str(label or "").strip()[:80]
    found = False
    for cl in sess.get("clusters") or []:
        if int(cl.get("id", -1)) == int(cluster_id):
            cl["custom_label"] = clean
            found = True
            break
    if not found:
        return {"ok": False, "error": "Кластер не найден"}
    _write_json(sess_path, sess)
    return {"ok": True, "session_id": sid, "cluster_id": int(cluster_id), "custom_label": clean}


def add_voice_from_clip(sid: str, clip_id: str, payload: dict) -> Dict:
    """Сохраняет клип в assets/voices_ref/custom_<id>.wav, регистрирует в custom_voices.json и делает сэмпл."""
    sdir = _session_dir(sid)
    clip_safe = os.path.basename(str(clip_id or ""))
    if not re.match(r"^cand_[0-9]{3}$", clip_safe):
        return {"ok": False, "error": "Некорректный ID клипа"}
    clip_path = os.path.join(sdir, "clips", f"{clip_safe}.wav")
    if not os.path.exists(clip_path):
        return {"ok": False, "error": "Файл клипа не найден"}

    vid = str(payload.get("id") or "").strip().lower()
    if not re.match(r"^[a-z][a-z0-9_]{2,31}$", vid):
        return {"ok": False, "error": "ID голоса: только латиница, цифры и _, длина 3-32 символа"}
    if vid in config._BUILTIN_VOICE_IDS:
        return {"ok": False, "error": f"ID '{vid}' уже занят встроенным голосом"}
    config.load_custom_voices()
    if vid in config.VOICE_CATALOG and not payload.get("overwrite"):
        return {"ok": False, "error": f"Голос с ID «{vid}» уже существует. Задай другой ID."}

    os.makedirs(config.VOICES_REF_DIR, exist_ok=True)
    os.makedirs(config.VOICE_SAMPLES_DIR, exist_ok=True)
    dest_name = f"custom_{vid}.wav"
    dest_wav = os.path.join(config.VOICES_REF_DIR, dest_name)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", clip_path, "-ac", "1", "-ar", "48000", dest_wav],
        check=True, timeout=60,
    )

    spec = {
        "id": vid,
        "name": payload.get("name"),
        "gender": payload.get("gender", "male"),
        "f0": payload.get("f0", 120),
        "subgroup": payload.get("subgroup", "custom"),
        "engine_mode": payload.get("engine_mode") or "qwen",
        "ref_wav": dest_name,
        "ref_text": payload.get("ref_text"),
        "fallback": payload.get("fallback"),
        "desc": payload.get("desc") or "Пользовательский голос из аудиокниги",
        "sample_text": payload.get("sample_text") or payload.get("ref_text") or "",
        "roles": payload.get("roles") or [],
        "tags": config.normalize_tags(payload.get("tags")),
        "emotion": str(payload.get("emotion") or "neutral").strip().lower(),
        "narrator_ok": bool(payload.get("narrator_ok", True)),
    }
    try:
        reg = config.register_custom_voice(spec)
    except Exception as e:
        if os.path.exists(dest_wav):
            os.remove(dest_wav)
        return {"ok": False, "error": str(e)}

    # Генерация сэмпла для каталога: приоритет - одиночный клон, затем нейтральная проба (q3_neutral), иначе оригинал клипа
    sample_src = clip_path
    clones_dir = os.path.join(sdir, "clones")
    if os.path.isdir(clones_dir):
        all_clones = [
            os.path.join(clones_dir, fn)
            for fn in os.listdir(clones_dir)
            if fn.startswith(clip_safe + "_") and fn.endswith(".wav")
        ]
        single_clones = sorted(
            [p for p in all_clones if not os.path.basename(p).startswith(clip_safe + "_q3_")],
            key=lambda p: os.path.getmtime(p),
            reverse=True,
        )
        neutral_q3 = sorted(
            [p for p in all_clones if os.path.basename(p).startswith(clip_safe + "_q3_neutral_")],
            key=lambda p: os.path.getmtime(p),
            reverse=True,
        )
        if single_clones:
            sample_src = single_clones[0]
        elif neutral_q3:
            sample_src = neutral_q3[0]
    sample_mp3 = os.path.join(config.VOICE_SAMPLES_DIR, f"{vid}.mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", sample_src, "-ac", "1", "-b:a", "96k", sample_mp3],
        check=True, timeout=60,
    )
    # Сохраняем отметку added_voice_id прямо в session.json, чтобы клип подсвечивался всегда
    sess_path = os.path.join(sdir, "session.json")
    if os.path.exists(sess_path):
        try:
            sess = _read_json(sess_path, {})
            changed = False
            for cl in sess.get("clusters") or []:
                for c in cl.get("clips") or []:
                    if c.get("id") == clip_safe:
                        c["added_voice_id"] = vid
                        c["added_voice_name"] = reg["entry"].get("name") or vid
                        changed = True
            if changed:
                _write_json(sess_path, sess)
        except Exception:
            pass

    entry = reg["entry"]
    sg_id = entry.get("subgroup") or "custom"
    voice_card = {
        "id": vid,
        "name": entry.get("name") or vid,
        "gender": entry.get("gender") or "male",
        "f0": entry.get("f0") or 120,
        "subgroup": sg_id,
        "subgroup_short": config.VOICE_SUBGROUPS.get(sg_id, {}).get("short", sg_id),
        "qwen": bool(entry.get("qwen")),
        "desc": entry.get("desc") or "",
        "tags": config.get_voice_tags(vid),
    }
    _unarchive_workbench_voice(vid)
    return {"ok": True, "voice_id": vid, "entry": entry, "voice_card": voice_card}


_TEST_3_EMOTIONS = [
    ("neutral", "Спокойно", "Дорога уходила в тёмный лес, и ветер тихо шелестел в листве."),
    ("angry", "Злость / напор", "Да как ты смеешь?! Немедленно отойди от двери, пока я не позвал стражу!"),
    ("quiet", "Тихо / напряжённо", "Тише... Слышишь шаги за стеной? Ни звука, иначе нас найдут."),
]


def test_clone_3_emotions(sid: str, clip_id: str, ref_text: str) -> Dict:
    """Генерирует 3 короткие пробы клона на ноутбуке Qwen (спокойно, злость, тихо) за один запрос."""
    sdir = _session_dir(sid)
    clip_safe = os.path.basename(str(clip_id or ""))
    if not re.match(r"^cand_[0-9]{3}$", clip_safe):
        return {"ok": False, "error": "Некорректный ID клипа"}
    clip_path = os.path.join(sdir, "clips", f"{clip_safe}.wav")
    if not os.path.exists(clip_path):
        return {"ok": False, "error": "Файл клипа не найден"}
    ref_text = (ref_text or "").strip()
    if not ref_text:
        return {"ok": False, "error": "Заполни текст образца"}

    from src import espeech_link
    base, _ = espeech_link.find(timeout=4.0)
    if not base:
        return {
            "ok": False,
            "error": "Ноутбук Qwen/ESpeech сейчас не подключён. Подключи его на главной странице.",
        }

    with open(clip_path, "rb") as _cf:
        wav_bytes = _cf.read()
    vname = f"studio_{sid}_{clip_safe}_qwen"
    payload = {
        "name": vname,
        "text": ref_text,
        "stressed": _safe_stress(ref_text),
        "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
        "qwen": "ru-stress",
    }
    code, body, _ = _espeech_post(base, "/voice", payload, timeout=180.0)
    if code != 200:
        return {"ok": False, "error": f"Ноутбук не принял образец: {code} {body[:200]!r}"}

    samples = []
    for mood_key, mood_label, phrase in _TEST_3_EMOTIONS:
        t_body = {"voice": vname, "text": phrase, "stressed": _safe_stress(phrase)}
        code2, audio_bytes, _hdrs = _espeech_post(base, "/tts", t_body, timeout=180.0)
        if code2 != 200:
            return {"ok": False, "error": f"Ошибка синтеза пробы ({mood_label}): {code2}"}
        h8 = hashlib.sha256((ref_text + "|" + mood_key + "|" + phrase).encode("utf-8")).hexdigest()[:8]
        clone_name = f"{clip_safe}_q3_{mood_key}_{h8}.wav"
        clone_path = os.path.join(sdir, "clones", clone_name)
        os.makedirs(os.path.dirname(clone_path), exist_ok=True)
        with open(clone_path, "wb") as f:
            f.write(audio_bytes)
        samples.append({
            "mood": mood_key,
            "label": mood_label,
            "text": phrase,
            "audio_url": f"/voice_studio/audio/{sid}/clones/{clone_name}",
        })
    return {"ok": True, "samples": samples}


def add_take_to_voice(sid: str, clip_id: str, voice_id: str, emotion: str, ref_text: str) -> Dict:
    """Привязывает клип из сессии как эмоциональный дубль (Take) к существующему голосу в data/voices/<vid>.json."""
    sdir = _session_dir(sid)
    clip_safe = os.path.basename(str(clip_id or ""))
    if not re.match(r"^cand_[0-9]{3}$", clip_safe):
        return {"ok": False, "error": "Некорректный ID клипа"}
    clip_path = os.path.join(sdir, "clips", f"{clip_safe}.wav")
    if not os.path.exists(clip_path):
        return {"ok": False, "error": "Файл клипа не найден"}

    vid = str(voice_id or "").strip()
    config.load_custom_voices()
    if vid not in config.VOICE_CATALOG:
        return {"ok": False, "error": f"Голос «{vid}» не найден в комплексе"}
    emo = str(emotion or "neutral").strip().lower()
    if emo not in config.TAKE_MOODS:
        return {"ok": False, "error": f"Неизвестная эмоция дубля: {emo}"}
    ref_text = str(ref_text or "").strip()
    if not ref_text:
        return {"ok": False, "error": "Нужен текст образца для дубля"}

    os.makedirs(config.VOICES_REF_DIR, exist_ok=True)
    dest_name = f"custom_{vid}_{emo}.wav"
    dest_wav = os.path.join(config.VOICES_REF_DIR, dest_name)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", clip_path, "-ac", "1", "-ar", "48000", dest_wav],
        check=True, timeout=60,
    )

    from src import voices as _v3
    rec = _v3.get_voice_v3(vid) or _v3.v3_from_catalog(vid, freeze_legacy=True)
    takes = list(rec.get("takes") or [])
    new_take = {
        "id": emo,
        "emotion": emo,
        "wav": dest_name,
        "ref_text": ref_text,
        "status": "approved",
        "source_session": sid,
        "source_clip": clip_safe,
    }
    replaced = False
    for idx, tk in enumerate(takes):
        if tk.get("emotion") == emo:
            takes[idx] = new_take
            replaced = True
            break
    if not replaced:
        takes.append(new_take)
    rec["takes"] = takes
    if not rec.get("primary_take"):
        rec["primary_take"] = "neutral" if any(t.get("emotion") == "neutral" for t in takes) else takes[0]["id"]
    _v3.save_voice_v3(rec)
    config.sync_v3_takes_to_moods()

    # Отмечаем в session.json
    sess_path = os.path.join(sdir, "session.json")
    if os.path.exists(sess_path):
        try:
            sess = _read_json(sess_path, {})
            changed = False
            for cl in sess.get("clusters") or []:
                for c in cl.get("clips") or []:
                    if c.get("id") == clip_safe:
                        c["added_take"] = {"voice_id": vid, "voice_name": rec.get("name") or vid, "emotion": emo}
                        changed = True
            if changed:
                _write_json(sess_path, sess)
        except Exception:
            pass

    return {
        "ok": True,
        "voice_id": vid,
        "voice_name": rec.get("name") or vid,
        "emotion": emo,
        "emotion_ru": config.TAKE_MOOD_RU.get(emo, emo),
        "takes_count": len(takes),
    }


def fix_whisper_text(text: str) -> dict:
    """Исправляет явные опечатки распознавания Whisper с помощью локальной LLM."""
    src = str(text or "").strip()
    if not src:
        return {"ok": False, "error": "Пустой текст"}
    try:
        from src.llm_dialog_tagger import LLMClient
        client = LLMClient()
        if not client.available():
            return {"ok": False, "error": "Локальная LLM недоступна"}
    except Exception as e:
        return {"ok": False, "error": f"LLM недоступна: {e}"}

    system = (
        "Ты корректор расшифровки русской речи (Whisper). "
        "Исправь ТОЛЬКО явные ошибки распознавания, слипшиеся или искажённые слова "
        "(например: 'древнему стреку Справдой' -> 'Древнему старику с правдой') и пунктуацию. "
        "НЕ меняй смысл, порядок слов и НЕ добавляй новых фраз. "
        'Верни строго JSON: {"text": "исправленный текст"}.'
    )
    try:
        data = client.chat_json(system, src, max_tokens=300, thinking=False)
        fixed = str((data or {}).get("text") or "").strip() if isinstance(data, dict) else ""
    except Exception as e:
        return {"ok": False, "error": f"Ошибка LLM: {e}"}
    if not fixed:
        return {"ok": False, "error": "LLM вернула пустой ответ"}
    if len(fixed) > max(40, int(len(src) * 1.6)):
        return {"ok": False, "error": "LLM слишком сильно изменила текст, оставь исходный"}
    return {"ok": True, "text": fixed}
