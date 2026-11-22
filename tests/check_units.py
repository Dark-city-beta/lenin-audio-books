"""Быстрые проверки модулей прогресса и нарезки (запуск: venv/bin/python3 check_units.py)."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from src.progress import ProgressTracker, format_eta
from src.delivery import plan_cuts

t = ProgressTracker()
for line in ["ЭТАП 1: Парсинг", "ЭТАП 2: Назначение", "ЭТАП 3: Синтез",
             "  [1/200] narrator (eugene) | x", "  [100/200] Волк (ru_marat) | y",
             "ЭТАП 4: Сборка", "  Собрано 50/200 частей...", "  [M4B ГОТОВ] ...", "ГОТОВО! Результаты"]:
    t.feed(line)
    s = t.snapshot()
    print(f"{line[:30]:30s} -> {s['percent']:3d}%  {s['title']}  {s['detail']}")
print([format_eta(x) for x in (30, 125, 4000)])
print("cuts:", [round(c) for c in plan_cuts(5000, 2000, [0, 900, 1800, 2500, 3900, 4600])])
print("cuts without chapters:", [round(c) for c in plan_cuts(5000, 2000, [])])
print("short file:", plan_cuts(1000, 2000, [300]))
