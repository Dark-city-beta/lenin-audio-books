"""Очередь и выдача книги: venv/bin/python3 tests/check_queue_logic.py
Без ноутбука и Telegram. Имя книги с точками («13.Автор.Книга-2024») не обрезается ни при сборке, ни при
выдаче; отмена доходит до main.py, даже когда он молчит; реплики, озвученные тишиной, видны в статусе."""
import os
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import config
import worker
from src import jobs
from src.assembler import AudioAssembler
from src.delivery import book_files

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


# 1. Имя книги: отрезается только расширение звука
print("1. Имя файла книги")
for src, want in [("/out/13.Джон Френч-Ариман.Неумирающий-2024", "/out/13.Джон Френч-Ариман.Неумирающий-2024"),
                  ("/out/Фрэнч Джон. Ариман_ Изгнанник - royallib.com", "/out/Фрэнч Джон. Ариман_ Изгнанник - royallib.com"),
                  ("/out/Ariman_15", "/out/Ariman_15"), ("/out/Книга.mp3", "/out/Книга"), ("/out/Книга.M4B", "/out/Книга"),
                  ("/out/Книга.wav", "/out/Книга")]:
    got = AudioAssembler.output_base(src)
    check(got == want, f"{os.path.basename(src)!r} -> {os.path.basename(got)!r}")

# 2. Настоящая сборка в имя с точками: файлы книги и глав под полным именем
print("2. Сборка книги с точками в имени")
with tempfile.TemporaryDirectory() as tmp:
    parts = []
    for i, (kind, text) in enumerate([("chapter_title", "Глава первая"), ("narrator", "Текст"), ("narrator", "Ещё")]):
        p = os.path.join(tmp, f"part_{i:05d}.wav")
        sf.write(p, (0.1 * np.sin(np.arange(12000) / 10)).astype(np.float32), 24000)
        parts.append({"part_id": i + 1, "filepath": p, "voice": "ru_alexandr", "type": kind, "is_thought": False,
                      "text": text, "pid": i, "scene_start": False})
    base = os.path.join(tmp, "13.Автор-Книга.Подзаголовок-2024")
    res = AudioAssembler().assemble(parts, base_output_path=base, export_format="mp3", book_title="Проба")
    check(res.get("mp3") == base + ".mp3" and os.path.exists(base + ".mp3"), f"mp3 {os.path.basename(res.get('mp3') or '')}")
    check(os.path.exists(base + "_chapters.json"), "файл глав под полным именем")
    check(not os.path.exists(os.path.join(tmp, "13.Автор-Книга.mp3")), "обрезанного имени нет")

# 3. Выдача: пути из результата задания, файл глав рядом с книгой
print("3. Пути для выдачи")
r = {"mp3": "/out/13.Джон Френч-Ариман.mp3"}
f = book_files("13.Джон Френч-Ариман.Неумирающий-2024", r)
check(f["mp3"] == r["mp3"] and f["chapters"] == "/out/13.Джон Френч-Ариман_chapters.json",
      "старая книга с обрезанным именем находится по результату")
f = book_files("Ariman_15", {})
check(f["mp3"] == os.path.join(config.OUTPUT_DIR, "Ariman_15.mp3")
      and f["chapters"] == os.path.join(config.OUTPUT_DIR, "Ariman_15_chapters.json"), "без результата: по имени книги")
f = book_files("X", {"mp3": "/o/a.mp3", "chapters": "/o/свои.json"})
check(f["chapters"] == "/o/свои.json", "файл глав из результата важнее")
bot_src = open("bot.py", encoding="utf-8").read()
check('send_book_files(j["chat_id"], base, j["params"].get("format", "both"), j["result"])' in bot_src
      and "files = book_files(base_name, result)" in bot_src, "бот отправляет книгу по путям из результата")

# 4. Строки вывода: пути и реплики, озвученные тишиной
print("4. Разбор вывода main.py")
res = {}
for line in ["🎵 MP3: /out/Книга.mp3", "[MP3 ГОТОВ] 12 МБ", "📚 M4B: /out/Книга.m4b",
             "ОШИБКА при генерации part_1901: ESpeech: 500 MemoryError", "ОШИБКА при генерации part_7: x",
             "[TTS 0.4] ВНИМАНИЕ: 2 реплик не удалось озвучить (вставлена тишина 1 с)."]:
    worker.scan_line(line, res)
check(res == {"mp3": "/out/Книга.mp3", "m4b": "/out/Книга.m4b", "silent_parts": [1901, 7], "silent_lines": 2},
      f"результат {res}")
check(jobs.status_text({"status": "done", "result": {"silent_lines": 2}}).startswith("Готово, но 2 реплик"),
      "статус «Готово, но 2 реплик не озвучено»")
check(jobs.status_text({"status": "done", "result": {}}) == "Готово", "обычный статус «Готово»")

# 5. Отмена доходит до молчащего процесса, а упрямый убивается
print("5. Отмена без новой строки вывода")
real_get = jobs.get
state = {"status": "running"}
jobs.get = lambda jid: dict(state)
try:
    for name, cmd, grace in [("молчит", ["sleep", "60"], 60.0),
                             ("игнорирует SIGTERM", ["bash", "-c", "trap '' TERM; sleep 60"], 2.0)]:
        state["status"] = "running"
        proc = subprocess.Popen(cmd)
        cancelled, done = threading.Event(), threading.Event()
        t = threading.Thread(target=worker.watch_cancel, args=(1, proc, cancelled, done, 0.3, grace), daemon=True)
        t.start()
        time.sleep(1.0)
        check(proc.poll() is None, f"{name}: пока не отменено, процесс работает")
        state["status"] = "cancelled"
        t0 = time.time()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        done.set()
        t.join(timeout=5)
        check(cancelled.is_set() and time.time() - t0 < 6, f"{name}: остановлен за {time.time() - t0:.1f} с")
finally:
    jobs.get = real_get

print("\nИтог:", "ВСЁ ХОРОШО" if not fails else f"{len(fails)} ошибок")
sys.exit(1 if fails else 0)
