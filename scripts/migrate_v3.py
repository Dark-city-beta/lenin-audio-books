"""Идемпотентный мигратор голосов Lenin Audio Books -> v3 (data/voices/*.json + синхрон custom_voices.json)."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import voices


def main():
    # 1. Обновляем теги и описания в data/custom_voices.json в v3-формат (не трогая WAV и ref_text!)
    if os.path.isfile(config.CUSTOM_VOICES_FILE):
        raw = json.load(open(config.CUSTOM_VOICES_FILE, "r", encoding="utf-8"))
        changed = False
        for vid, rec in raw.items():
            new_tags = config.convert_v2_tags_to_v3(rec.get("tags") or [])
            if rec.get("gender") == "child":
                rec["gender"] = "neutral"
                if "ребёнок" not in new_tags:
                    new_tags = config.enforce_tag_limits(new_tags + ["ребёнок"])
            new_desc = config.build_voice_desc(rec.get("gender", "male"), new_tags, f0=int(rec.get("f0") or 0))
            if rec.get("tags") != new_tags or rec.get("desc") != new_desc:
                rec["tags"] = new_tags
                rec["desc"] = new_desc
                changed = True
        if changed:
            tmp = config.CUSTOM_VOICES_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
            os.replace(tmp, config.CUSTOM_VOICES_FILE)
            config.load_custom_voices(force=True)
            print(f"Updated custom_voices.json ({len(raw)} custom voices)")

    # 2. Создаём/обновляем единый слой data/voices/<id>.json для всех голосов каталога
    res = voices.migrate_all_to_v3(overwrite=True)
    print(f"Migrated to data/voices/: {res}")
    cov = voices.coverage_matrix()
    print(f"Coverage total_voices={cov['total_voices']}, qwen_gaps(<3)={len(cov['gaps'])}")


if __name__ == "__main__":
    main()
