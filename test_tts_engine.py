from src.tts_engine import TTSEngine
import torch
import torchaudio

engine = TTSEngine()

# Тест 1: простая фраза
audio = engine._synthesize("Привет, это тестовая фраза.", "eugene")
torchaudio.save("output/test_tts.wav", audio.unsqueeze(0), 48000)
print(f"Тест 1 OK: файл test_tts.wav создан, длительность {len(audio)/48000:.1f} сек")

# Тест 2: разные голоса
for voice in ["aidar", "baya", "kseniya", "eugene"]:
    audio = engine._synthesize(f"Это голос {voice}.", voice)
    torchaudio.save(f"output/test_{voice}.wav", audio.unsqueeze(0), 48000)
    print(f"  {voice}: OK")

print("Послушай файлы в output/ — голоса должны быть разными!")
