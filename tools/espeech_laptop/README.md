# ESpeech на ноутбуке (копии)

Рабочие файлы лежат на ноутбуке DARK_CITY_beta в `D:\tts_lab`:

- `start_espeech.cmd` и `start_espeech.ps1`: запуск сервера и обратного ssh-туннеля на Freeman;
- `scripts\espeech_server.py`: сервер ESpeech-TTS-1 RL-V2 с гибридной разметкой ударений (RUAccent).
- `scripts\tempo_calibrate.py` и `tempo_cal.json`: калибровка темпа голосов по реальному выводу (поправка k для голосов быстрее рассказчика).

Окружение `D:\tts_lab\venv_f5` (Python 3.12 через uv, torch 2.11+cu128, f5-tts, ruaccent 1.6.0),
модели в `D:\tts_lab\hf`: ESpeech 2,7 ГБ, vocos, RUAccent turbo3.1 и словарь 501 МБ.
Здесь копии для истории; правка на ноутбуке, потом копия сюда.
