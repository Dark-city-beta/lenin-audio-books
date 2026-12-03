"""Проверка словаря ударений: venv/bin/python3 check_stress.py"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import os, tempfile
from src import stress

_tmp = tempfile.mkdtemp(prefix="lb_check_")
import atexit, shutil
atexit.register(shutil.rmtree, _tmp, True)
book = os.path.join(_tmp, "Тест.txt")
open(book, "w").close()
stress.write_text(book, "# комментарий\nПавка = П+авка\nФросенька = Фр+осенька\nплохая строка\nСерёжа = Серёжа\nОтец Василий = От+ец Вас+илий\n")
entries = stress.parse(stress.read_text(book))
print("entries:", entries)
forms = stress.load_forms(book)
print("forms of Павка:", sorted(k for k in forms if k.lower().startswith("павк")))
txt = "Павка шёл к Фросеньке. У Павки не было карманов, а с Павкой спорил Отец Василий. Распавка и уже П+авка не трогаем."
print("applied:", stress.apply(txt, forms))
n = stress.review_names(book, ["Павка", "Фросенька", "Зина", "Корчагин"], "Тест", {"Фросенька": "Фрос+енька", "Зина": "З+ина"})
print("disputed:", n)
print(stress.read_text(book))
