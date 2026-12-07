@echo off
rem Сервер ESpeech в цикле: если упал или его перезапустили, через 5 с поднимается снова.
set HF_HOME=D:\tts_lab\hf
set HF_HUB_OFFLINE=1
set PYTHONIOENCODING=utf-8
:loop
"D:\tts_lab\venv_f5\Scripts\python.exe" "D:\tts_lab\scripts\espeech_server.py" >> "D:\tts_lab\logs\server_out.log" 2>> "D:\tts_lab\logs\server_err.log"
ping -n 6 127.0.0.1 >nul
goto loop
