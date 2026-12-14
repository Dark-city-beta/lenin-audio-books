@echo off
rem Qwen3-TTS ru-stress server for character voices (called by the ESpeech server); restarts 5 s after a crash.
set HF_HOME=D:\tts_lab\hf
set HF_HUB_OFFLINE=1
set PYTHONIOENCODING=utf-8
:loop
"D:\tts_lab\venv_qwen\Scripts\python.exe" -I -X utf8 "D:\tts_lab\scripts\qwen_server.py" >> "D:\tts_lab\logs\qwen_out.log" 2>> "D:\tts_lab\logs\qwen_err.log"
ping -n 6 127.0.0.1 >nul
goto loop
