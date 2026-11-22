# Предварительно у тебя должны быть сгенерированы файлы от TTS (Этап 5)
from src.assembler import AudioAssembler
import os

# Создаём фейковый список файлов для теста на основе того, что есть в output/
audio_parts_dir = "output" # В Этапе 5 мы сохраняли в output, я перепроверю тесты из Этапа 5: "output/test_tts.wav", "output/test_{voice}.wav"
# Мы можем использовать их, либо просто сгенерировать фейковые файлы.
# На Этапе 5 мы так тестировали. Сейчас мы тестировали TTS на "test_tts.wav" и "test_{voice}.wav".
# Давайте создадим пару фейковых файлов в output/audio_parts для теста
import numpy as np
import soundfile as sf
import config

os.makedirs(config.AUDIO_PARTS_DIR, exist_ok=True)

# Генерируем тестовые wav файлы (1 секунда синусоиды)
sample_rate = config.SILERO_SAMPLE_RATE
t = np.linspace(0, 1, sample_rate, False)
note = np.sin(440 * 2 * np.pi * t) # 440 Hz
sf.write(os.path.join(config.AUDIO_PARTS_DIR, "part_0001.wav"), note * 0.5, sample_rate)
sf.write(os.path.join(config.AUDIO_PARTS_DIR, "part_0002.wav"), note * 0.2, sample_rate)

generated_files = [
    {"part_id": 1, "filepath": os.path.join(config.AUDIO_PARTS_DIR, "part_0001.wav"), "type": "narrator"},
    {"part_id": 2, "filepath": os.path.join(config.AUDIO_PARTS_DIR, "part_0002.wav"), "type": "dialogue"}
]

assembler = AudioAssembler()
assembler.assemble(generated_files, "output/book.mp3")

# Файл output/book.mp3 должен существовать и проигрываться
