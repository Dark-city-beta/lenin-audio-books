"""Сегментация и транскрибация аудио для Студии голосов (запускается через config.ASR_PYTHON).
CLI: studio_asr.py <wav_16k_path> <out_json_path> [model_name=small] [threads=4]
Печатает строки прогресса в stdout:
  PROGRESS <pos_sec> <total_sec> <segments_count>
"""
import json
import os
import signal
import sys
import time


def _handle_term(signum, _frame):
    print(f"[ASR] Interrupted by signal {signum}", flush=True)
    sys.exit(143)


def main():
    signal.signal(signal.SIGTERM, _handle_term)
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
        beam_size=1,
        best_of=1,
        temperature=0.0,
        condition_on_previous_text=False,
        no_speech_threshold=0.6,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 350, "speech_pad_ms": 200},
    )
    total_dur = float(getattr(info, "duration", 0.0) or 0.0)
    print(f"PROGRESS 0.0 {total_dur:.2f} 0", flush=True)
    out = []
    last_emit = time.monotonic()
    last_pos = 0.0
    for s in segs:
        txt = (s.text or "").strip()
        pos = float(s.end or s.start or 0.0)
        if pos > last_pos:
            last_pos = pos
        if txt:
            out.append({"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": txt})
        now = time.monotonic()
        if now - last_emit >= 2.5:
            print(f"PROGRESS {last_pos:.2f} {total_dur:.2f} {len(out)}", flush=True)
            last_emit = now
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, out_path)
    print(f"PROGRESS {total_dur:.2f} {total_dur:.2f} {len(out)}", flush=True)
    print(f"[ASR] Done: {len(out)} segments, duration={total_dur:.1f}s", flush=True)


if __name__ == "__main__":
    main()
