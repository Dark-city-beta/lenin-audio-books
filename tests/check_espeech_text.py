"""Проверки текста для ESpeech: многоточие и поиск пропущенных слов (src/asr_guard.py).
Запуск из корня: venv/bin/python3 tests/check_espeech_text.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.asr_guard import find_drops  # noqa: E402
from src.text_utils import clean_for_tts  # noqa: E402

ok = True


def check(name, got, want):
    global ok
    if got != want:
        ok = False
        print(f"ОШИБКА {name}: {got!r}, ждали {want!r}")


# Многоточие: для ESpeech остаётся (пауза длиннее), «мы…?» без точки перед вопросом; Silero как раньше
E = "…"
check("многоточие ESpeech", clean_for_tts("- Где мы" + E + "? Я" + E + " Я" + E, keep_ellipsis=True), "Где мы? Я" + E + " Я" + E)
check("три точки ESpeech", clean_for_tts("Он ждал... Ничего.", keep_ellipsis=True), "Он ждал" + E + " Ничего.")
check("вопрос с точками", clean_for_tts("Что?.. Нет.", keep_ellipsis=True), "Что? Нет.")
check("многоточие в начале", clean_for_tts(E + "и тогда", keep_ellipsis=True), "и тогда")
check("многоточие Silero", clean_for_tts("Он ждал" + E + " Ничего."), "Он ждал. Ничего.")

# Пропуски: настоящие (прослушка 08.12.2026) находятся, слитное написание, имена и числа цифрами нет
d = find_drops("Ариман ощутил касание недовольства из-за путешествия, которое она собой воплощала.",
               "а Риман ощутил касание недовольства из-за путя собой воплощала")
check("путешествие", [x[0] for x in d], ["путешествия которое она"])
d = find_drops("эту горем отравленную девушку, нежно по руке погладил.", "эту горем отравленно погладил")
check("девушку нежно по руке", [x[0] for x in d], ["отравленную девушку нежно по руке"])
check("слитно", find_drops("и за пустяки не спрашивал, пот со лба", "и запустяки не спрашивал, под солба"), [])
check("имена", find_drops("Игнис моргнул. Поведала Мэхэкта.", "Игне сморгнул. Поведал им эхэкто."), [])
check("числа", find_drops("понадобилось сорок семь часов, осталось пятьдесят процентов",
                          "понадобилось 47 часов, осталось 50%"), [])

print("пропуски и многоточие: ВСЁ ХОРОШО" if ok else "пропуски и многоточие: ЕСТЬ ОШИБКИ")
sys.exit(0 if ok else 1)
