#!/usr/bin/env python3
"""Безопасная точечная инвалидация устаревших WAV в кэше книги после правки словаря ударений.

Не трогает валидный кэш: сравнивает старый и новый текст сегментов (например, «+Агхору» -> «Агх+ору»)
и по умолчанию работает в режиме --dry-run (только отчёт). Для удаления передайте --apply.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import homographs, stress, tts_engine, yoficator


def _prep(raw: str, forms: dict, say: list, universe: str, u_flags: dict) -> str:
    t = yoficator.yoficate(raw, mark_vse_pl=True)
    t = stress.apply_sayings(t, say)
    t = stress.apply_universe_contextual(t, universe, u_flags)
    t = stress.apply(t, forms)
    t = stress.mark_vse(t)
    t = homographs.mark_context(homographs.mark_compounds(t))
    return tts_engine.clean_for_tts(t, keep_ellipsis=True)


def find_stale_entries(script_path: str, old_word: str, old_stress: str,
                       series: str = "", universe: str = "warhammer40k", limit: int = 0) -> list:
    with open(script_path, encoding="utf-8") as f:
        script = json.load(f)
    if limit > 0:
        script = script[:limit]
    forms_new = stress.load_forms(None, series, universe=universe)
    forms_old = dict(forms_new)
    forms_old[old_word] = old_stress
    forms_old[old_word.lower()] = old_stress.lower()
    say = stress.load_sayings(None, series, universe=universe)
    u_flags = stress.detect_universe_book_flags(" ".join(e.get("text", "") for e in script[:1000]), universe)

    eng = tts_engine.TTSEngine.__new__(tts_engine.TTSEngine)
    eng.cache_dir = config.CACHE_DIR
    eng.synth = "espeech"
    eng._ref_tags = {}
    eng._espeech_ver = None
    eng._qwen_rev = None
    try:
        from src import espeech_link
        _, h = espeech_link.find(timeout=2.0)
        if h:
            eng._espeech_ver = h.get("model") or ""
            qh = h.get("qwen") or {}
            eng._qwen_rev = qh.get("revision") or ""
    except Exception:
        pass

    stale = []
    needle = old_word.lower()
    for idx, e in enumerate(script):
        raw = e.get("text") or ""
        if needle not in raw.lower():
            continue
        voice = e.get("voice") or "wtc_narrator"
        old_t = _prep(raw, forms_old, say, universe, u_flags)
        new_t = _prep(raw, forms_new, say, universe, u_flags)
        if old_t != new_t:
            old_wav = eng._cache_path(voice, old_t)
            new_wav = eng._cache_path(voice, new_t)
            if os.path.exists(old_wav):
                stale.append({
                    "part_id": e.get("part_id", idx + 1),
                    "voice": voice,
                    "old_wav": old_wav,
                    "new_cached": os.path.exists(new_wav),
                    "preview": raw[:80],
                })
    return stale


def main() -> int:
    ap = argparse.ArgumentParser(description="Точечная очистка устаревших WAV в кэше по изменившемуся слову")
    ap.add_argument("script_json", help="Путь к *_script.json")
    ap.add_argument("--word", required=True, help="Слово (например, Агхору)")
    ap.add_argument("--old-stress", required=True, help="Старое неверное ударение (например, +Агхору)")
    ap.add_argument("--series", default="", help="Имя серии (например, Ареман)")
    ap.add_argument("--universe", default="warhammer40k", help="Вселенная")
    ap.add_argument("--limit", type=int, default=0, help="Ограничить первыми N сегментами (0 = вся книга)")
    ap.add_argument("--apply", action="store_true", help="Реально удалить устаревшие WAV (без флага - dry-run)")
    args = ap.parse_args()

    stale = find_stale_entries(args.script_json, args.word, args.old_stress, args.series, args.universe, args.limit)
    print(f"Найдено устаревших WAV в кэше: {len(stale)}")
    removed = 0
    for item in stale:
        print(f"  part={item['part_id']:4d} ({item['voice']}) {os.path.basename(item['old_wav'])} | {item['preview']}")
        if args.apply:
            for p in (item["old_wav"], item["old_wav"] + ".asr"):
                if os.path.exists(p):
                    os.remove(p)
            removed += 1
    if args.apply:
        print(f"Удалено устаревших записей кэша: {removed}")
    else:
        print("Режим dry-run: файлы не удалены. Для удаления добавьте --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
