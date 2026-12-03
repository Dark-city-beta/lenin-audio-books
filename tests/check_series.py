"""Проверки разбора реплик, мыслей, телепатии, серий и раздачи голосов (запуск: venv/bin/python3 tests/check_series.py)."""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import config
config.DATA_DIR = tempfile.mkdtemp(prefix="lb_check_")  # серии пишем во временную папку, не в рабочую
import atexit, shutil
atexit.register(shutil.rmtree, config.DATA_DIR, True)
from src import series
series.SERIES_DIR = os.path.join(config.DATA_DIR, "series")
from src.parser_txt import segment_paragraph, is_thought_hint
from src.llm_dialog_tagger import Roster
from src.casting import cast_voices

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("OK  " if cond else "FAIL"), name)


def kinds(text, mind_open=False):
    segs, st = segment_paragraph(text, mind_open)
    return [(s["type"], s["text"], bool(s.get("mind"))) for s in segs], st


# Тире любого вида и деление на реплику и ремарку
k, _ = kinds("― Это я, брат, ― прорычал голос. Хаакон обернулся.")
check("тире ― делит реплику и ремарку", k[0][0] == "dialogue" and k[1] == ("narrator", "прорычал голос. Хаакон обернулся.", False))
# Телепатия: оба стиля, ударение не трогаем
k, _ = kinds("+Нет+, – сказал я. – +Ты не мой отец+.")
check("+слово+ это мысленная речь", [x[2] for x in k] == [True, False, True])
k, _ = kinds("+ Хелекфон? + послал я.")
check("+ слово + это мысленная речь", k[0] == ("dialogue", "«Хелекфон?»", True) and k[1][0] == "narrator")
k, st = kinds("Он поставил з+амок на дверь.")
check("знак ударения не телепатия", k == [("narrator", "Он поставил з+амок на дверь.", False)] and not st)
k, st = kinds("Обычный абзац без плюсов.", mind_open=True)
check("незакрытый плюс не тянется на абзац без плюсов", k[0][0] == "narrator" and not st)
check("ремарка мысли", is_thought_hint("— подумала она, глядя в окно.") and not is_thought_hint("сказал он. Мысль пугала его."))
check("«сказал, которому понравилась мысль» это речь", not is_thought_hint("сказал Манилов, которому очень понравилась такая мысль,"))
check("перед двоеточием важна последняя фраза", not is_thought_hint("Никто не знает, что думает слуга. Мальчишки тянули руки, приговаривая:"))

# Классика: цитаты в речи, слово в кавычках, пропущенное тире
k, _ = kinds("— Конечно, — продолжал Манилов, — другое дело. Вот только иногда почитаешь «Сын отечества».")
check("кавычки внутри реплики с тире", [x[0] for x in k] == ["dialogue", "narrator", "dialogue"])
k, _ = kinds("Тут Манилов рассказал дело кучеру и сказал ему даже один раз «вы».")
check("слово в кавычках не реплика", all(x[0] == "narrator" for x in k))
k, _ = kinds("«Нет», — прокричал голос у него в разуме.")
check("короткая реплика в начале фразы остаётся репликой", k[0][0] == "dialogue")
k, _ = kinds("— Что с ним? — спросил Ариман. Демон дрожал. «Он распадается», — прошептала она. — Скоро.")
check("кавычки после реплики с тире", [x[0] for x in k] == ["dialogue", "narrator", "dialogue", "narrator", "dialogue"]
      and k[2][1] == "«Он распадается»")
k, _ = kinds("— Решение за мной, — сказал Астреос. Кадин кивнул. — Клятва связывает нас. «Но чего ради, Ариман?»")
check("кавычки в конце реплики отдельной строкой", k[-1] == ("dialogue", "«Но чего ради, Ариман?»", False) and k[-2][1] == "- Клятва связывает нас.")
k, _ = kinds("— Что все сокровища тогда в мире! «Не имей денег, имей хороших людей», сказал один мудрец.")
check("цитата внутри фразы остаётся в реплике", len(k) == 1)
k, _ = kinds("- Гм!.. Хорошо... - говорит Очумелов строго, кашляя и шевеля бровями. Хорошо... Чья собака? "
             "Елдырин, - обращается надзиратель к городовому, - узнай, чья это собака!")
check("Чехов: дефисы и пропущенное тире после деепричастий",
      [x[0] for x in k] == ["dialogue", "narrator", "dialogue", "narrator", "dialogue"]
      and k[1][1] == "говорит Очумелов строго, кашляя и шевеля бровями." and k[2][1].startswith("- Хорошо... Чья"))
check("«думает вслух» это речь", not is_thought_hint("думает вслух городовой."))
k, _ = kinds("Фемистоклюс сказал: «Париж».")
check("ответ после двоеточия реплика", k[-1][0] == "dialogue")
k, _ = kinds("— О, вы еще не знаете его, — отвечал Манилов, у него много остроумия. Фемистоклюс, — продолжал он, снова обратясь к нему, — хочешь быть посланником?")
check("пропущенное тире после ремарки", [x[0] for x in k] == ["dialogue", "narrator", "dialogue", "narrator", "dialogue"]
      and k[1][1].startswith("отвечал Манилов") and k[3][1].startswith("продолжал он"))

# Продолжение реплики после «ворчал он,» остаётся за тем же говорящим
from src.llm_dialog_tagger import continue_speakers
sc = [{"type": "dialogue", "speaker": "Чертокуцкий", "gender": "male", "text": "- Мм..."},
      {"type": "narrator", "text": "ворчал он,"},
      {"type": "dialogue", "speaker": "Жена", "gender": "female", "text": "- протяни, моньмуня, свою шейку!"},
      {"type": "narrator", "text": "сказала она."},
      {"type": "dialogue", "speaker": "Жена", "gender": "female", "text": "- Вставай!"}]
continue_speakers(sc)
check("продолжение после ремарки с запятой", sc[2]["speaker"] == "Чертокуцкий" and sc[4]["speaker"] == "Жена")
sc = [{"type": "dialogue", "speaker": "Чичиков", "text": "- Прощайте, сударыня!", "pid": 7},
      {"type": "narrator", "text": "сказал он, подходя к ручке Маниловой.", "pid": 7},
      {"type": "dialogue", "speaker": "Манилова", "text": "- Прощайте, почтеннейший друг!", "pid": 7},
      {"type": "dialogue", "speaker": "Манилов", "text": "- Как вы хотите?", "pid": 8},
      {"type": "narrator", "text": "спросил он.", "pid": 8},
      {"type": "dialogue", "speaker": "Чичиков", "text": "- Да,", "pid": 8},
      {"type": "narrator", "text": "ответил Чичиков.", "pid": 8},
      {"type": "dialogue", "speaker": "Манилов", "text": "- Ну и ладно.", "pid": 9}]
continue_speakers(sc)
check("тот же абзац после ремарки в одну фразу", sc[2]["speaker"] == "Чичиков")
check("у реплики своя ремарка, новый абзац: не трогаем", sc[5]["speaker"] == "Чичиков" and sc[7]["speaker"] == "Манилов")
# Аверченко: ремарка без «сказал» и рассказчик «я»
from src.llm_dialog_tagger import explicit_speakers, unknown_genders
sc = [{"type": "dialogue", "speaker": "Правый", "text": "- Не хотелось бы,", "pid": 3},
      {"type": "narrator", "text": "поморщился художник.", "pid": 3},
      {"type": "dialogue", "speaker": "Я", "text": "- Это нарушает самоопределение артиста.", "pid": 3},
      {"type": "dialogue", "speaker": "Левый", "text": "- Очень просто,", "pid": 4},
      {"type": "narrator", "text": "согласился я.", "pid": 4},
      {"type": "dialogue", "speaker": "Левый", "text": "- Всякий живет как хочет.", "pid": 4},
      {"type": "dialogue", "speaker": "Левый", "text": "- Да нет! Мы не хотим…", "pid": 5},
      {"type": "dialogue", "speaker": "Я", "text": "- Как жаловаться?", "pid": 6},
      {"type": "narrator", "text": "яростно заревел я.", "pid": 6}]
r = Roster()
r.add("Я", "male", []); r.add("Правый", "male", []); r.add("Левый", "male", [])
explicit_speakers(sc, r); continue_speakers(sc)
check("«поморщился художник.» продолжение за тем же", sc[2]["speaker"] == "Правый")
check("«согласился я» отдаёт реплику рассказчику", sc[3]["speaker"] == "Я" and sc[5]["speaker"] == "Я")
check("новый абзац не трогаем", sc[6]["speaker"] == "Левый" and sc[7]["speaker"] == "Я")
sc = [{"type": "dialogue", "speaker": "Манилов", "gender": "male", "text": "- именно, очень многие умирали!", "pid": 9},
      {"type": "narrator", "text": "Тут он оборотился к Чичикову и прибавил еще:", "pid": 9},
      {"type": "dialogue", "speaker": "Приказчик", "gender": "male", "text": "- Точно, очень многие.", "pid": 9},
      {"type": "dialogue", "speaker": "Иван", "gender": "male", "text": "- Привет,", "pid": 10},
      {"type": "narrator", "text": "сказал Иван. Она посмотрела на него и ответила:", "pid": 10},
      {"type": "dialogue", "speaker": "Маша", "gender": "female", "text": "- Привет.", "pid": 10}]
sc += [{"type": "dialogue", "speaker": "Манилов", "gender": "male", "text": "«Да, именно недурно»", "pid": 11},
       {"type": "narrator", "text": "повторял он. Когда приходил к нему мужик и, почесавши затылок, говорил:", "pid": 11},
       {"type": "dialogue", "speaker": "Мужик", "gender": "male", "text": "«Барин, позволь отлучиться»", "pid": 11}]
continue_speakers(sc)
check("«Тут он ... прибавил еще:» тот же говорящий", sc[2]["speaker"] == "Манилов")
check("«...Когда приходил мужик и говорил:» не Манилов", sc[8]["speaker"] == "Мужик")
check("«Она ... ответила:» после Ивана не трогаем", sc[5]["speaker"] == "Маша")
sc = [{"type": "dialogue", "speaker": "Очумелов", "text": "- А может быть, и генеральская...", "pid": 20, "is_thought": True},
      {"type": "narrator", "text": "думает вслух городовой.", "pid": 20},
      {"type": "dialogue", "speaker": "Очумелов", "text": "- Нет, не генеральская...", "pid": 21},
      {"type": "narrator", "text": "глубокомысленно замечает городовой.", "pid": 21},
      {"type": "dialogue", "speaker": "Хрюкин", "text": "«Нет»", "pid": 22, "is_thought": True},
      {"type": "narrator", "text": "подумал Очумелов.", "pid": 22}]
r = Roster()
r.add("Очумелов", "male", []); r.add("Городовой", "male", []); r.add("Хрюкин", "male", [])
explicit_speakers(sc, r)
check("Чехов: «думает вслух городовой» это речь городового",
      sc[0]["speaker"] == "Городовой" and not sc[0]["is_thought"] and sc[2]["speaker"] == "Городовой")
check("«подумал Очумелов» остаётся мыслью", sc[4]["speaker"] == "Очумелов" and sc[4]["is_thought"])
sc = [{"type": "dialogue", "speaker": "Собеседник", "gender": "female", "text": "- Эта самая.", "pid": 1},
      {"type": "dialogue", "speaker": "Собеседник", "gender": "male", "text": "- Кто там?", "pid": 2},
      {"type": "narrator", "text": "отозвалась она.", "pid": 2}]
unknown_genders(sc)
check("пол неизвестного только по ремарке", sc[0]["gender"] == "male" and sc[1]["speaker"] == "Собеседница")
sc = [{"type": "narrator", "text": "В передней шептались:", "pid": 30}] + \
     [{"type": "dialogue", "speaker": "Собеседник", "text": t, "pid": 31 + i}
      for i, t in enumerate(["- Влетели в историю!", "- Нет, с мозгами парень.", "- Слава Богу, отделались."])]
unknown_genders(sc)
check("разговор двух неизвестных чередуется", [x["speaker"] for x in sc[1:]] == ["Собеседник", "Второй собеседник", "Собеседник"])
r = Roster()
r.add("Манилов", "male", ["Павел Иванович"])
r.drop_vocatives("Манилов", "- О! Павел Иванович, позвольте мне быть откровенным")
check("обращение в своей реплике не вариант имени", r.resolve("Павел Иванович") != "Манилов")

# Имена: «Азек Ариман» = «Ариман», нарицательные не склеиваются
r = Roster(series_chars={"Ариман": {"gender": "male", "aliases": ["Азек"], "voice": "eugene"}})
check("Азек Ариман -> Ариман", r.resolve("Азек Ариман") == "Ариман")
check("Брат не склеивается с Братом Ктесиасом", r.resolve("Брат") == "Брат")

# Реплики без ремарок: новый абзац это смена говорящего (fix_alternation)
from src.llm_dialog_tagger import fix_alternation
def D(spk, text, pid): return {"type": "dialogue", "speaker": spk, "text": text, "pid": pid}
def N(text, pid): return {"type": "narrator", "text": text, "pid": pid}
sc = [D("Я", "- Это выставка?", 1), N("спросил я.", 1), D("Левый", "- Эта самая.", 2),
      D("Левый", "- Хорошая.", 3), N("Услышав это слово, два молодых человека...", 4)]
fix_alternation(sc)
check("Аверченко: «Хорошая.» после «Эта самая.» говорит рассказчик", sc[3]["speaker"] == "Я")
sc = [N("Но Чичиков сказал просто...", 1), D("Чичиков", "- Так вы полагаете?..", 2),
      D("Манилов", "- Я полагаю, что это будет хорошо.", 3),
      D("Манилов", "- А, если хорошо, это другое дело,", 4), N("сказал Манилов.", 4),
      D("Чичиков", "- Теперь остается условиться в цене.", 5)]
fix_alternation(sc)
check("Гоголь: «Так вы полагаете?..» Манилов, «Я полагаю» Чичиков",
      sc[1]["speaker"] == "Манилов" and sc[2]["speaker"] == "Чичиков")
sc = [D("Кадин", "- Как?", 1), N("прорычал Кадин.", 1), D("Астреос", "- Всем оружием,", 2),
      N("ответил Астреос.", 2), D("Астреос", "- Кадар.", 3), N("Имя вырвалось у Астреоса...", 4)]
fix_alternation(sc)
check("одна реплика после своей ремарки и авторский текст: продолжение, не трогаем", sc[4]["speaker"] == "Астреос")
sc = [D("Кривой", "- Врет!", 1), D("Очумелов", "- Ты что?", 2), D("Очумелов", "- Глуп!", 3),
      D("Городовой", "- Не генеральская!", 4)]
fix_alternation(sc)
check("трое в разговоре: не угадываем", sc[2]["speaker"] == "Очумелов")

# Серия: определение и общие голоса
check("серия из названия", series.detect("Ариман: Все — прах", "Джон Френч") == "Ариман")
check("серия без автора", series.detect("Джон Френч Ариман: Гончие гнева", "Неизвестный автор") == "Ариман")
check("общая вселенная не серия", series.detect("Король Пепла", "Джон Френч", ["Warhammer 40000"]) == "")

book1 = [{"type": "dialogue", "speaker": "Ариман", "gender": "male"}, {"type": "dialogue", "speaker": "Кармента", "gender": "female"}]
m1 = cast_voices(book1, "ru_alexandr", [], verbose=False)
series.update("Тест", "книга1.fb2", book1, {"Ариман": {"aliases": ["Азек", "Брат"]}})
book2 = [{"type": "dialogue", "speaker": "Ктесиас", "gender": "male"} for _ in range(5)] + \
        [{"type": "dialogue", "speaker": "Ариман", "gender": "male"}]
m2 = cast_voices(book2, "ru_alexandr", [], verbose=False, fixed=series.fixed_voices("Тест"))
check("Ариман сохраняет голос во второй книге", m2["Ариман"] == m1["Ариман"])
check("новый персонаж не получает голос персонажа серии", m2["Ктесиас"] not in (m1["Ариман"], m1["Кармента"]))
check("в серию попало только имя собственное", series.known_characters("Тест")["Ариман"]["aliases"] == ["Азек"])
book3 = [{"type": "dialogue", "speaker": "Ариман", "gender": "male"} for _ in range(9)] + \
        [{"type": "dialogue", "speaker": "Оульф", "gender": "male"}]
m3 = cast_voices(book3, "ru_alexandr", [], verbose=False, fixed={"Ариман": "eugene", "Оульф": "eugene"})
check("эпизодический герой не делит голос с главным даже по серии", m3["Ариман"] == "eugene" and m3["Оульф"] != "eugene")
series.set_voice("Тест", "Ариман", "ru_marat")
check("ручная смена голоса запоминается", series.fixed_voices("Тест")["Ариман"] == "ru_marat")

print("\nВСЁ ХОРОШО" if ok else "\nЕСТЬ ОШИБКИ")
sys.exit(0 if ok else 1)
