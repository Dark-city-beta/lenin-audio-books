"""Видно ли идущую озвучку: venv/bin/python3 tests/check_progress_view.py
Без ноутбука. Шаг омографов пишет прогресс и сохраняет кэш по ходу; проценты и подпись его понимают;
страница не берётся из кэша браузера, всегда спрашивает /progress и показывает полосу «Идёт озвучка»."""
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from src import homographs, espeech_link
from src.progress import ProgressTracker

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


# 1. Омографы: прогресс после каждой пачки, кэш каждые save_every пачек
script = [{"text": f"Реплика номер {i}."} for i in range(500)]
espeech_link.find = lambda: ("http://laptop", 8792)
sent = []


def fake_batch(base, texts, **kw):
    sent.append(len(texts))
    if len(sent) == 7:
        raise RuntimeError("ноутбук пропал")
    return texts, [[] for _ in texts]


homographs._accent_batch = fake_batch
seen = []
cache_path = os.path.join(tempfile.mkdtemp(), "homographs", "book.json")
try:
    homographs.resolve(script, lambda t, stress_single_vowel=False: t, cache_path=cache_path, batch=48,
                       progress=lambda d, t: seen.append((d, t)), save_every=3)
    check(False, "обрыв на 7-й пачке дошёл до вызывающего")
except RuntimeError:
    check(True, "обрыв на 7-й пачке дошёл до вызывающего (main.py пишет «шаг пропущен»)")
check(seen == [(48 * k, 500) for k in range(1, 7)], f"прогресс после каждой пачки: {seen}")
saved = json.load(open(cache_path, encoding="utf-8"))
check(len(saved) == 48 * 6, f"сделанное до обрыва сохранено: {len(saved)} реплик из {48 * 6}")

sent.clear()
seen.clear()
homographs._accent_batch = lambda base, texts, **kw: (sent.append(len(texts)) or texts, [[] for _ in texts])
out, stats = homographs.resolve(script, lambda t, stress_single_vowel=False: t, cache_path=cache_path,
                                progress=lambda d, t: seen.append((d, t)))
check(sum(sent) == 500 - 48 * 6, f"повторный запуск шлёт на ноутбук только несделанное: {sum(sent)}")
check(seen[-1] == (212, 212) and stats["lines"] == 500, f"последняя строка прогресса {seen[-1]}, реплик {stats['lines']}")
check(len(json.load(open(cache_path, encoding="utf-8"))) == 500, "в конце кэш полный")

# 2. Проценты и подпись
t = ProgressTracker()
for line in ["ЭТАП 3: Синтез речи (ESpeech)", "  Омографы: сверяю ударения с RUAccent на ноутбуке"]:
    t.feed(line)
t.stage_started[3] -= 1200  # прошло 20 минут
changed = t.feed("  Омографы: 480 из 3815 реплик сверено с RUAccent на ноутбуке (2 мин), потом начнётся синтез")
s = t.snapshot()
check(changed and s["percent"] == 10 and s["detail"] == "омографы 480/3815", f"подпись во время омографов: {s['detail']}")
check(time.time() - t.stage_started[3] < 5, "время синтеза считается после омографов, а не с начала этапа")
t.feed("  Омографы: спорных 583, по правилу взято у RUAccent 446, у Silero 137 (1057 с)")
t.feed("  [10/3815] Рассказчик (eugene) | \"...\"")
s = t.snapshot()
check(s["detail"] == "10/3815" and s["percent"] == 10, f"после омографов обычный счёт реплик: {s['detail']}")

# 3. Страница
import web

client = web.app.test_client()
r = client.get("/")
html = r.get_data(as_text=True)
check(r.headers.get("Cache-Control") == "no-store", f"страница не кэшируется браузером: {r.headers.get('Cache-Control')}")
check(client.get("/progress").headers.get("Cache-Control") != "no-store", "JSON ответы заголовок не трогает")
check('id="runBanner"' in html and 'href="#progressCard"' in html, "полоса «Идёт озвучка» со ссылкой на прогресс")
js_tail = html[html.rfind("function escapeHtml"):]
check("\n        pollProgress();" in js_tail and "pageshow" in js_tail and "visibilitychange" in js_tail,
      "прогресс спрашивается при каждом открытии и возврате на вкладку, а не только если страница так сказала")
check("Начать озвучку (CPU Mode)" not in html and "btn.disabled = !HAS_BOOK" in html,
      "без книги кнопка старта не включается после опроса")

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
sys.exit(1 if fails else 0)
