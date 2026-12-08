"""Распознавание речи для проверки озвучки (src/asr_guard.py). Запускается интерпретатором, где стоит
faster-whisper (config.ASR_PYTHON), а не окружением Lenin. Протокол: строка JSON {"wav": путь} на входе,
строка {"text": ...} или {"error": ...} на выходе; первая строка {"ready": true}.
Аргументы: модель (small) и число потоков CPU."""
import json
import sys

from faster_whisper import WhisperModel

model = WhisperModel(sys.argv[1] if len(sys.argv) > 1 else "small", device="cpu", compute_type="int8",
                     cpu_threads=int(sys.argv[2]) if len(sys.argv) > 2 else 4)
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    try:
        req = json.loads(line)
        segs, _ = model.transcribe(req["wav"], language="ru", beam_size=1, vad_filter=False,
                                   condition_on_previous_text=False)
        print(json.dumps({"text": " ".join(s.text.strip() for s in segs)}, ensure_ascii=False), flush=True)
    except Exception as e:  # noqa: BLE001 - любая ошибка уходит Lenin, процесс живёт дальше
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False), flush=True)
