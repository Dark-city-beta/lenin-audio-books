@echo off
rem RVC server for ESpeech voices with a voice model (e.g. the friend's orc); restarts 5 s after a crash.
set PYTHONIOENCODING=utf-8
:loop
"D:\tts_lab\venv_rvc\Scripts\python.exe" -I "D:\tts_lab\scripts\rvc_server.py" >> "D:\tts_lab\logs\rvc_out.log" 2>> "D:\tts_lab\logs\rvc_err.log"
ping -n 6 127.0.0.1 >nul
goto loop
