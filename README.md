# Lenin Books

Личная студия многоголосых аудиокниг на сервере Freeman. Книга превращается
в MP3 и M4B с главами и обложкой; персонажи говорят разными голосами.

Принимаются FB2, EPUB, TXT, RTF, DOC, DOCX, HTML и ZIP-архив с книгой (так отдаёт royallib).
Кодировка определяется сама (UTF-8, UTF-16, windows-1251, KOI8-R, CP866), «кракозябры» после
неправильной перекодировки чинятся. Файл, в котором текст уже испорчен (знаки «�» вместо букв,
например после calibre), отклоняется с объяснением, а не озвучивается.

## Как устроено

```
загрузка -> подготовка (src/book_import.py): распаковка ZIP, кодировка, EPUB/DOC/RTF/HTML -> FB2,
            рекламные строки библиотек убираются; присланный файл как есть лежит в input/_originals/
книга -> парсер (src/parser_txt.py, src/parser_fb2.py)
      -> роли: эвристика (src/role_assigner.py) + Qwen на этом сервере (src/llm_dialog_tagger.py)
      -> голоса: автокастинг (src/casting.py), каталог в config.py
      -> озвучка: Silero v5_6 + Silero СНГ + Edge (src/tts_engine.py), ударения (src/stress.py)
      -> сборка MP3/M4B (src/assembler.py), нарезка для Telegram (src/delivery.py)
```

`main.py` выполняет весь конвейер для одной книги. Задания ставят бот и веб в очередь
(`src/jobs.py`, база `data/lenin.db`), выполняет их отдельный сервис `worker.py`.

## Сервисы (systemd)

| Сервис | Что делает |
|---|---|
| `lenin-books-worker` | Выполняет разметку и озвучку из очереди. Перезапуск: прерванное задание встаёт в очередь заново |
| `lenin-books-bot` | Telegram-бот (доступ только по списку `data/allowed_users.json`) |
| `lenin-books-web` | Веб-интерфейс в домашней сети, http://192.168.31.200:5000 (waitress) |

Логи: `journalctl -u lenin-books-worker -f`, логи заданий в `data/logs/`.

## Файлы книги (в `input/`, рядом с книгой)

- `<книга>.aliases.json`: варианты имён персонажей, `{"Павлушка": "Павка"}`
- `<книга>.stress.txt`: ударения, `Павка = П+авка` (строки с `#` не применяются).
  После разметки туда дописываются имена так, как их прочитает Silero; спорные помечены «проверьте».

## Полезные команды

```bash
venv/bin/python3 main.py "input/Книга.txt" --format both          # озвучить вручную
venv/bin/python3 main.py "input/Книга.txt" --review               # только разметка
venv/bin/python3 generate_voice_samples.py                         # сэмплы голосов в assets/voice_samples
venv/bin/python3 tests/check_units.py                              # быстрые проверки модулей
venv/bin/python3 tests/check_import.py                             # приём книг: форматы и кодировки
venv/bin/python3 -m src.book_import "книга.epub"                   # проверить, как подготовится файл
```

В веб-интерфейсе кнопка «Новая книга» сбрасывает текущую книгу и результат прошлой озвучки
(готовые файлы в `output/` остаются). Загрузка новой книги делает то же самое автоматически.

## Установка зависимостей

См. `requirements.txt` (torch ставится отдельно, CPU-сборка). Модели Silero лежат в `models/silero/`
(`v5_6_ru.pt`, `v5_cis_base.pt`, источник https://models.silero.ai/models/tts/ru/).
Разметка говорящих использует llama-server на `127.0.0.1:8080` (`config.LLM_API_URL`).

Модели Silero `v5_6_ru` распространяются по лицензии CC BY-NC (некоммерческое использование),
`v5_cis_base` по лицензии MIT. Проект личный, некоммерческий.
