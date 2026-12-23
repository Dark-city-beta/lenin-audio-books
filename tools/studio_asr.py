"""Сегментация и транскрибация аудио для Студии голосов (запускается через config.ASR_PYTHON).
CLI: studio_asr.py <wav_16k_path> <out_json_path> [model_name=small] [threads=4]
"""
import json
import sys


def main():
    if len(sys.argv) < 3:
        print("Usage: studio_asr.py <wav_16k> <out_json> [model=small] [threads=4]", file=sys.stderr)
        sys.exit(2)
    wav_path = sys.argv[1]
    out_path = sys.argv[2]
    model_name = sys.argv[3] if len(sys.argv) > 3 else "small"
    threads = int(sys.argv[4]) if len(sys.argv) > 4 else 4

    from faster_whisper import WhisperModel
    print(f"[ASR] Loading faster-whisper {model_name} (threads={threads})...", flush=True)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads)
    segs, info = model.transcribe(
        wav_path,
        language="ru",
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 350},
    )
    out = []
    for s in segs:
        txt = (s.text or "").strip()
        if txt:
            out.append({"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": txt})
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"[ASR] Done: {len(out)} segments, duration={getattr(info, 'duration', 0):.1f}s", flush=True)


if __name__ == "__main__":
    main()
