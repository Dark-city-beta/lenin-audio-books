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

# Авто-строки с обычными словами (персонаж «Голос», «Старик»): ударение только в этой форме,
# у таких слов оно в падежах переходит (голос+а, старик+а); имена и незнакомые слова во всех формах
book2 = os.path.join(_tmp, "Тест2.txt")
open(book2, "w").close()
stress.write_text(book2, "Голос = Г+олос    # авто, 2 раз\nСтарик = Стар+ик    # авто, 3 раз\nАстреос = Астр+еос    # авто, 5 раз\nангар = анг+ар\n")
f2 = stress.load_forms(book2)
ok = True
for w, want in [("голоса", None), ("старика", None), ("голос", "Г+олос"), ("астреоса", "астр+еоса"), ("ангара", "анг+ара")]:
    got = f2.get(w) or f2.get(w.capitalize())
    good = (got is None) if want is None else (got is not None and got.lower() == want.lower())
    ok &= good
    print("ok  " if good else "BAD ", w, "->", got)
print("auto ordinary:", "ВСЁ ХОРОШО" if ok else "ЕСТЬ ОШИБКИ")

# «все/всё» по соседним словам
vse_ok = True
for src, want in [
    ("Все засмеялись.", "Вс+е засмеялись."),
    ("Вы все, мои сыны.", "Вы вс+е, мои сыны."),
    ("Все мы видим и слышим их.", "Вс+е мы видим и слышим их."),
    ("Вот и все вопросы.", "Вот и вс+е вопросы."),
    ("Ребята все чаще выходят.", "Ребята всё чаще выходят."),
    ("Все кончено.", "Всё кончено."),
    ("Все было тихо.", "Всё было тихо."),
    ("Он вставлял все новые и новые диски.", "Он вставлял всё новые и новые диски."),
    ("Это все.", "Это всё."),
    ("Все равно.", "Всё равно."),
    ("У нас все забрали.", "У нас все забрали."),  # неоднозначно: решает Silero
    ("Всё хорошо, все ушли.", "Всё хорошо, вс+е ушли."),
]:
    got = stress.mark_vse(src)
    vse_ok &= got == want
    print("ok  " if got == want else "BAD ", src, "->", got)
print("все/всё:", "ВСЁ ХОРОШО" if vse_ok else "ЕСТЬ ОШИБКИ")
