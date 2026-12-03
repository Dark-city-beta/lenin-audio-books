"""
Lenin Audio Books 0.4: генерация mp3-сэмплов всех голосов каталога в assets/voice_samples/.

    python generate_voice_samples.py            # только отсутствующие
    python generate_voice_samples.py --force    # пересоздать все
    python generate_voice_samples.py eugene ru_roman   # только указанные
"""
import os
import sys
import time

import config
from src.tts_engine import TTSEngine, save_voice_sample


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    voices = args or list(config.VOICE_CATALOG.keys())
    engine = TTSEngine()
    ok, failed = 0, []
    for vid in voices:
        if vid not in config.VOICE_CATALOG:
            print(f"  ? {vid}: нет в каталоге", flush=True)
            continue
        path = os.path.join(config.VOICE_SAMPLES_DIR, f"{vid}.mp3")
        if os.path.exists(path) and os.path.getsize(path) > 1000 and not force:
            print(f"  = {vid}: уже есть", flush=True)
            ok += 1
            continue
        t = time.time()
        try:
            save_voice_sample(engine, vid, path)
            print(f"  + {vid}: {time.time() - t:.1f} с", flush=True)
            ok += 1
        except Exception as e:
            print(f"  ! {vid}: {e}", flush=True)
            failed.append(vid)
    print(f"Готово: {ok}/{len(voices)}" + (f", не получилось: {', '.join(failed)}" if failed else ""), flush=True)


if __name__ == "__main__":
    main()
