# Lenin Books

Личная студия многоголосых аудиокниг на сервере Freeman. Книга (`.txt` или `.fb2`) превращается
в MP3 и M4B с главами и обложкой; персонажи говорят разными голосами.

## Как устроено

```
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
```

## Установка зависимостей

См. `requirements.txt` (torch ставится отдельно, CPU-сборка). Модели Silero лежат в `models/silero/`
(`v5_6_ru.pt`, `v5_cis_base.pt`, источник https://models.silero.ai/models/tts/ru/).
Разметка говорящих использует llama-server на `127.0.0.1:8080` (`config.LLM_API_URL`).

Модели Silero `v5_6_ru` распространяются по лицензии CC BY-NC (некоммерческое использование),
`v5_cis_base` по лицензии MIT. Проект личный, некоммерческий.
