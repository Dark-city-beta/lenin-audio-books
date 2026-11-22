#!/bin/bash
# Скрипт установки зависимостей для Ubuntu/WSL с поддержкой CUDA 12

echo "==> Установка базовых библиотек Pytorch..."
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu121

echo "==> Установка парсеров и утилит..."
pip install beautifulsoup4 lxml pydub pydantic ffmpeg-python

echo "==> Установка TTS (Coqui)..."
pip install TTS==0.22.0

echo "==> Установка llama-cpp-python с аппаратным ускорением CUDA..."
CMAKE_ARGS="-DGGML_CUDA=on" pip install llama-cpp-python --upgrade --force-reinstall --no-cache-dir

echo "==> Готово! Не забудьте установить системный ffmpeg, если его еще нет (sudo apt install ffmpeg)."
