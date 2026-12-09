# Проверки Lenin Audio Books

Запускать из корня проекта (`/home/dark/lenin_audio_books`):

| Скрипт | Что проверяет | Время |
|---|---|---|
| `venv/bin/python3 tests/check_units.py` | прогресс (проценты, этапы) и план нарезки под Telegram | секунды |
| `venv/bin/python3 tests/check_stress.py` | словарь ударений, «все/всё», омографы, правила по грамматике | секунды |
| `venv/bin/python3 tests/check_import.py` | приём книг: кодировки, форматы, испорченные файлы | секунды |
| `venv/bin/python3 tests/check_normalizer.py` | числа, даты и сокращения словами (цифр не остаётся) | секунды |
| `venv/bin/python3 tests/check_series.py` | реплики и ремарки, мысли, телепатия `+…+`, серии и общие голоса | секунды |
| `venv/bin/python3 tests/check_scenes.py` | разрывы сцен, заголовки FB2 и номера глав, названия в кавычках, ограничитель пиков | секунды |
| `venv/bin/python3 tests/check_fantasy_voices.py` | голоса существ по записям: каталог, образцы, только вручную, запасной голос Silero, раздел в вебе | секунды |
| `venv/bin/python3 tests/check_espeech_text.py` | текст для ESpeech: многоточие, поиск пропущенных слов | секунды |
| `venv/bin/python3 tests/check_llm.py "input/Книга.txt" 40` | сравнение говорящих: эвристика против Qwen | ~1 мин на 20 тыс. символов |
| `venv/bin/python3 tests/bench_assembly.py 1 new` | скорость сборки книги на N часов из кэша | ~80 с на час |

`legacy/` : старые разовые скрипты отладки версии 0.3, сохранены для истории и могут не работать.
