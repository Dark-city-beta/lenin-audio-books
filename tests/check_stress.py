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

# Словарь вселенной: книги Warhammer узнаются по серии fb2, по серии Lenin, по признакам в тексте; другие нет
uni_ok = True
wh_text = ("Варп бурлил. Псайкер поднял болтер, сервитор замер, Империум молчал. В варпе выли демоны, "
           "псайкеры Империума держали болтеры, сервиторы стояли у стен.")
for name, raw, series_name, want in [
    ("признаки в тексте", wh_text, "", "warhammer40k"),
    ("серия fb2", '<sequence name="Warhammer 40.000" number="3"/> текст без терминов', "", "warhammer40k"),
    ("серия Lenin", "короткий рассказ", "Ариман", "warhammer40k"),
    ("обычная книга", "Павка шёл к Фросеньке. Хаос и демоны в голове, император Наполеон, Терра инкогнита.", "", ""),
]:
    got = stress.book_universe(None, series_name, text=raw)
    uni_ok &= got == want
    print("ok  " if got == want else "BAD ", name, "->", repr(got))
uf = stress.load_forms(None, "", universe="warhammer40k")
got = stress.apply("Болтерный огонь ударил в керамитовую броню, терранские псайкеры смотрели в варп.", uf)
want = "Б+олтерный огонь ударил в керам+итовую броню, терр+анские пс+айкеры смотрели в в+арп."
uni_ok &= got == want
print("ok  " if got == want else "BAD ", "формы прилагательных:", got)
print("вселенная:", "ВСЁ ХОРОШО" if uni_ok else "ЕСТЬ ОШИБКИ")

# Омографы: правило выбора между Silero и RUAccent, составные цвета, разбор реплики
from src import homographs as hg
homo_ok = True
for word, s, r, want in [
    ("поняла", "понял+а", "п+оняла", "S"),    # прошедшее время: Silero
    ("собрались", "собрал+ись", "собр+ались", "S"),
    ("задал", "з+адал", "зад+ал", "R"),        # мужской род без -ся: RUAccent
    ("стены", "ст+ены", "стен+ы", "R"),        # падежи существительных: RUAccent
    ("руки", "р+уки", "рук+и", "S"),           # исключение: в прозе чаще множественное
    ("тащите", "т+ащите", "тащ+ите", "R"),     # настоящее время: RUAccent
]:
    got = hg.choose(word, s, r)
    homo_ok &= got == want
    print("ok  " if got == want else "BAD ", word, "->", got)
for src, want in [("Тёмно-синий и черно-белый", "Т+ёмно-синий и ч+ёрно-белый"),
                  ("светло-серый, но темно и светло", "св+етло-серый, но темно и светло")]:
    got = hg.mark_compounds(src)
    homo_ok &= got == want
    print("ok  " if got == want else "BAD ", src, "->", got)
new, disp = hg.resolve_line("У стены стояли руки П+авки.", "У ст+ены сто+яли р+уки П+авки.",
                            "У стен+ы сто+яли рук+и П+авки.", ["nn", "omo", "dict", "omo", "dict"])
want = "У стен+ы стояли руки П+авки."
homo_ok &= new == want and len(disp) == 2
print("ok  " if new == want else "BAD ", "реплика:", new, disp)
print("омографы:", "ВСЁ ХОРОШО" if homo_ok else "ЕСТЬ ОШИБКИ")
