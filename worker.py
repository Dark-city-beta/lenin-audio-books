"""
Lenin Audio Books 0.6: исполнитель заданий (systemd: lenin-audio-books-worker.service).

Берёт задания из очереди (src/jobs.py) и запускает main.py. Две независимые полосы:
  analyze  разметка книги (нагружает Qwen на видеокартах), по одному заданию за раз
  synth    озвучка (нагружает процессор), по одному заданию за раз
Прогресс, оставшееся время и результат пишутся в базу; бот и веб только читают их.
Если worker остановить посреди задания, при следующем запуске оно встанет в очередь заново.
"""
import os
import re
import signal
import subprocess
import sys
import threading
import time

import config
from src import cleanup, jobs
from src.progress import ProgressTracker

STOP = threading.Event()
CHILDREN = {}


def log(msg: str) -> None:
    print(f"[worker] {msg}", flush=True)


def python_exec() -> str:
    p = os.path.join(config.PROJECT_ROOT, "venv", "bin", "python3")
    return p if os.path.exists(p) else sys.executable


def build_cmd(job: dict) -> list:
    p = job["params"]
    cmd = [python_exec(), "main.py", job["book"],
           "--narrator", p.get("narrator") or config.DEFAULT_NARRATOR_VOICE,
           "--mode", p.get("analysis_mode") or getattr(config, "DEFAULT_ANALYSIS_MODE", "hybrid")]
    if p.get("excluded"):
        cmd += ["--exclude", ",".join(p["excluded"])]
    if p.get("disabled_subgroups"):
        cmd += ["--exclude-subgroups", ",".join(p["disabled_subgroups"])]
    if p.get("series"):
        cmd += ["--series", str(p["series"])[:100]]
    if p.get("universe"):  # вселенная, выбранная в вебе («warhammer40k» или «none»)
        cmd += ["--universe", str(p["universe"])[:40]]
    if p.get("moods"):  # живое чтение: настроение сцены уже при разметке, чтобы его было видно в редакторе
        cmd += ["--moods"]
    if p.get("synth") == "espeech":
        cmd += ["--synth", "espeech"]
    if job["kind"] == "analyze":
        return cmd + ["--review"]
    cmd += ["--format", p.get("format") or "both", "--jingle", p.get("jingle") or "none",
            "--speed", f"{config.normalize_speed(p.get('speed', config.DEFAULT_SPEED)):g}"]
    if p.get("script_path") and os.path.exists(p["script_path"]):
        cmd += ["--from-script", p["script_path"]]
    return ["nice", "-n", "10", "ionice", "-c", "3"] + cmd


_SILENT_PART_RE = re.compile(r"ОШИБКА при генерации part_(\d+)")
_SILENT_TOTAL_RE = re.compile(r"ВНИМАНИЕ: (\d+) реплик не удалось озвучить")


def scan_line(line: str, results: dict) -> None:
    """Что из строки вывода main.py идёт в результат задания: пути книги и реплики, озвученные тишиной."""
    if "MP3:" in line and "ГОТОВ" not in line:
        results["mp3"] = line.split("MP3:", 1)[1].strip()
    elif "M4B:" in line and "ГОТОВ" not in line:
        results["m4b"] = line.split("M4B:", 1)[1].strip()
    elif m := _SILENT_PART_RE.search(line):
        results.setdefault("silent_parts", []).append(int(m.group(1)))
    elif m := _SILENT_TOTAL_RE.search(line):
        results["silent_lines"] = int(m.group(1))


def watch_cancel(jid: int, proc, cancelled: threading.Event, done: threading.Event, every: float = 3.0,
                 grace: float = 60.0) -> None:
    """Отдельный поток: отмена задания доходит до main.py, даже когда тот ничего не пишет (ждёт ноутбук до
    10 мин, долгий шаг). Раньше отмену проверяли только на новой строке вывода (исправлено 12.12.2026)."""
    while not done.wait(every):
        if proc.poll() is not None:
            return
        try:
            status = (jobs.get(jid) or {}).get("status")
        except Exception:
            continue  # база занята: проверим в следующий раз
        if status == "cancelled":
            cancelled.set()
            proc.terminate()  # main.py по SIGTERM убирает за собой папку частей
            if done.wait(grace) or proc.poll() is not None:
                return
            log(f"#{jid} не завершился за {grace:.0f} с после отмены, убиваю")
            proc.kill()
            return


def run_job(job: dict) -> None:
    jid, kind = job["id"], job["kind"]
    base = os.path.splitext(os.path.basename(job["book"]))[0]
    log_path = os.path.join(config.DATA_DIR, "logs", f"job_{jid:05d}_{kind}.log")
    jobs.update(jid, log_path=log_path, stage="Запуск", percent=0, detail="", eta="", error="")
    cmd = build_cmd(job)
    log(f"#{jid} {kind} «{base}» (попытка {job['attempts']}): {' '.join(cmd[-12:])}")

    tracker = ProgressTracker()
    results, tail = {}, []
    last_update = 0.0
    cancelled, finished = threading.Event(), threading.Event()
    # buffering=1: строки сразу попадают в файл, бот и веб показывают живой лог, а не пустое окно до конца задания
    with open(log_path, "a", encoding="utf-8", buffering=1) as logf:
        logf.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} попытка {job['attempts']}\n")
        proc = subprocess.Popen(cmd, cwd=config.PROJECT_ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, bufsize=1)
        CHILDREN[kind] = proc
        watcher = threading.Thread(target=watch_cancel, args=(jid, proc, cancelled, finished), daemon=True)
        watcher.start()
        for raw in proc.stdout:
            line = raw.strip()
            if not line or "NNPACK" in line:
                continue
            logf.write(raw)
            tail = (tail + [line])[-40:]
            tracker.feed(line)
            scan_line(line, results)
            now = time.time()
            if now - last_update > 2 and not cancelled.is_set():
                last_update = now
                snap = tracker.snapshot()
                jobs.update(jid, percent=snap["percent"], stage=snap["title"] or "Запуск",
                            detail=snap["detail"], eta=snap["eta_text"])
        proc.wait()
        finished.set()
        watcher.join(timeout=5)
        CHILDREN.pop(kind, None)

    if cancelled.is_set() or (jobs.get(jid) or {}).get("status") == "cancelled":
        log(f"#{jid} отменено")
        return
    if STOP.is_set():
        log(f"#{jid} прервано остановкой worker, встанет в очередь при следующем запуске")
        return

    if kind == "analyze":
        script_path = os.path.join(config.OUTPUT_DIR, f"{base}_script.json")
        if os.path.exists(script_path):
            results["script"] = script_path
        ok = proc.returncode == 0 and "script" in results
    else:
        # Файл глав лежит рядом с книгой: имя книги берём из её пути, а не из имени исходника
        audio = results.get("mp3") or results.get("m4b")
        chapters = f"{os.path.splitext(audio)[0]}_chapters.json" if audio else ""
        if chapters and os.path.exists(chapters):
            results["chapters"] = chapters
        ok = proc.returncode == 0 and any(results.get(k) and os.path.exists(results[k]) for k in ("mp3", "m4b"))
        if results.get("silent_parts") and not results.get("silent_lines"):
            results["silent_lines"] = len(results["silent_parts"])

    if ok:
        silent = results.get("silent_lines")
        detail = f"{silent} реплик не озвучено (тишина 1 с), см. журнал" if silent else ""
        jobs.update(jid, status="done", finished=time.time(), percent=100, stage="Готово", detail=detail, eta="",
                    result=results)
        log(f"#{jid} готово: {results}")
    else:
        errs = [l for l in tail if any(k in l for k in ("ОШИБКА", "Traceback", "Error", "ошибка"))]
        msg = " | ".join(errs[-3:]) or f"код выхода {proc.returncode}"
        jobs.update(jid, status="error", finished=time.time(), error=msg[:900], result=results)
        log(f"#{jid} ошибка: {msg[:300]}")


def lane(kind: str) -> None:
    log(f"полоса {kind} запущена")
    while not STOP.is_set():
        try:
            job = jobs.claim_next(kind)
        except Exception as e:
            log(f"база недоступна: {e}")
            STOP.wait(5)
            continue
        if not job:
            STOP.wait(2)
            continue
        try:
            run_job(job)
            try:
                active = jobs.active()
                cleanup.run_housekeeping(
                    has_running_jobs=bool(active),
                    protected_logs=[j.get("log_path", "") for j in active],
                )
            except Exception:
                pass
        except Exception as e:
            log(f"#{job['id']} сбой worker: {e}")
            jobs.update(job["id"], status="error", finished=time.time(), error=f"Сбой worker: {e}"[:900])


def stop(signum, _frame) -> None:
    log(f"получен сигнал {signum}, останавливаюсь")
    STOP.set()
    for proc in list(CHILDREN.values()):
        try:
            proc.terminate()
        except Exception:
            pass


def main() -> None:
    os.chdir(config.PROJECT_ROOT)
    jobs.init()
    again = jobs.requeue_interrupted()
    cleanup.run_housekeeping(has_running_jobs=False)
    if again:
        log(f"после перезапуска снова в очереди: {again}")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threads = [threading.Thread(target=lane, args=(k,), daemon=True) for k in ("analyze", "synth")]
    for t in threads:
        t.start()
    log(f"{config.PROJECT_NAME} worker запущен")
    while not STOP.is_set():
        STOP.wait(1)
    for t in threads:
        t.join(timeout=20)


if __name__ == "__main__":
    main()
