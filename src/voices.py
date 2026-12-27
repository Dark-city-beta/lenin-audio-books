"""
Lenin Audio Books v3: единый слой метаданных голосов (Voice + Take).

Две сущности:
- Voice: стабильные характеристики актёра (gender, age, pitch, tempo, archetype, register,
  polarity, comedy, modes, narrator_ok, timbre, mass, brightness, speech, fx_baked, notes, legacy_roles).
- Take: конкретный эталонный клип (wav, ref_text, emotion, status, акустические метрики).

Хранение: data/voices/<voice_id>.json (атомарная запись).
"""
import json
import os
from typing import Dict, List, Optional, Tuple

import config

# Цепочки отката эмоций строго вниз к neutral (никогда от спокойного к более экспрессивному)
EMOTION_FALLBACK = {
    "neutral": ("neutral",),
    "quiet": ("quiet", "neutral"),
    "whisper": ("whisper", "quiet", "neutral"),
    "sad": ("sad", "quiet", "neutral"),
    "tense": ("tense", "neutral"),
    "angry": ("angry", "tense", "neutral"),
    "battle": ("battle", "angry", "tense", "neutral"),
    "joy": ("joy", "comic", "neutral"),
    "comic": ("comic", "joy", "neutral"),
}

# Маппинг имён старого MOOD_BANKS в канонические эмоции v3
_LEGACY_MOOD_MAP = {
    "calm": "neutral",
    "quiet": "quiet",
    "tense": "tense",
    "chase": "tense",
    "battle": "battle",
}

_VOICES_CACHE = {"dir": None, "sig": None, "data": {}}


def _voice_path(vid: str) -> str:
    return os.path.join(config.VOICES_V3_DIR, f"{vid}.json")


def _dir_sig(d: str) -> Tuple[int, float]:
    if not os.path.isdir(d):
        return (0, 0.0)
    cnt = 0
    mx = 0.0
    for fn in os.listdir(d):
        if fn.endswith(".json"):
            cnt += 1
            try:
                mt = os.path.getmtime(os.path.join(d, fn))
                if mt > mx:
                    mx = mt
            except OSError:
                pass
    return (cnt, mx)


def compute_legacy_roles(voice: Dict) -> List[str]:
    """Вычисляет старые 7 VOICE_ROLES из осей v3 (если legacy_roles не заморожены)."""
    frozen = voice.get("legacy_roles")
    if isinstance(frozen, list):
        return [r for r in config.VOICE_ROLES if r in frozen]
    roles = []
    modes = set(voice.get("modes") or [])
    gender = voice.get("gender") or "male"
    ages = set(voice.get("age") or [])
    pol = voice.get("polarity") or "нейтральный"
    mass = voice.get("mass") or "средняя масса"
    arch = voice.get("archetype") or {}
    arch_main = arch.get("main") if isinstance(arch, dict) else ""

    if "реализм" in modes or "сказка / гротеск" in modes:
        roles.append("human")
    if voice.get("narrator_ok"):
        roles.append("narrator")
    if arch_main in ("воин / силовик", "герой / лидер", "властитель") and mass != "лёгкий":
        roles.append("warrior")
    if "монстр / нелюдь" in modes and gender == "male" and mass == "тяжёлый":
        roles.append("ork")
    if "синтетика / эфир" in modes:
        roles.append("robot")
    if gender == "female" and ({"пожилой", "древний"} & ages) and (pol == "тёмный" or "сказка / гротеск" in modes):
        roles.append("elder_witch")
    if "монстр / нелюдь" in modes and pol == "тёмный":
        roles.append("demon")
    if "монстр / нелюдь" in modes and "ork" not in roles and "demon" not in roles:
        roles.append("ork")
    return [r for r in config.VOICE_ROLES if r in roles]


def v3_from_catalog(vid: str, info: Optional[Dict] = None, freeze_legacy: bool = True) -> Dict:
    """Строит полноценный v3-словарь Voice из текущей записи VOICE_CATALOG + тегов + MOOD_BANKS."""
    info = info or config.VOICE_CATALOG.get(vid) or {}
    raw_g = info.get("gender") or "male"
    gender = raw_g if raw_g in ("male", "female", "neutral") else "neutral"
    f0 = int(info.get("f0") or 0)
    tags = config.convert_v2_tags_to_v3(config.get_voice_tags(vid))

    pol_s = set(config.VOICE_POLARITY_TAGS)
    com_s = set(config.VOICE_COMEDY_TAGS)
    mode_s = set(config.VOICE_MODE_TAGS)
    reg_s = set(config.VOICE_REGISTER_TAGS)
    arch_s = set(config.VOICE_ARCHETYPE_TAGS)
    age_s = set(config.VOICE_AGE_TAGS)
    tim_s = set(config.VOICE_TIMBRE_TAGS)
    mass_s = set(config.VOICE_MASS_TAGS)
    br_s = set(config.VOICE_BRIGHTNESS_TAGS)
    sp_s = set(config.VOICE_SPEECH_TAGS)
    known = pol_s | com_s | mode_s | reg_s | arch_s | age_s | tim_s | mass_s | br_s | sp_s

    polarity = next((t for t in tags if t in pol_s), "нейтральный")
    comedy = next((t for t in tags if t in com_s), "без комедии")
    modes = [t for t in tags if t in mode_s] or ["реализм"]
    reg = next((t for t in tags if t in reg_s), None)
    archs = [t for t in tags if t in arch_s]
    arch_obj = {"main": archs[0] if archs else "обыватель", "alt": archs[1] if len(archs) > 1 else None}
    ages = [t for t in tags if t in age_s] or ["зрелый"]
    timbres = [t for t in tags if t in tim_s][:2]
    mass = next((t for t in tags if t in mass_s), "средняя масса")
    brightness = next((t for t in tags if t in br_s), "характерный")
    speech = next((t for t in tags if t in sp_s), None)
    notes = [t for t in tags if t not in known][:3]

    cur_roles = config.get_voice_roles(vid)
    narrator_ok = "narrator" in cur_roles or info.get("subgroup") == "narrators"
    fx_baked = info.get("fx") or None

    # Первичный take + перенос MOOD_BANKS
    ref_wav = os.path.basename(str(info.get("ref_wav") or ""))
    ref_text = str(info.get("ref_text") or info.get("sample_text") or "").strip()
    dur_s = 0.0
    if info.get("ref_wav") and os.path.isfile(str(info.get("ref_wav"))):
        try:
            import wave
            with wave.open(str(info["ref_wav"]), "rb") as wf:
                dur_s = round(wf.getnframes() / float(wf.getframerate() or 1), 2)
        except Exception:
            dur_s = 0.0
    tempo = config.tempo_band(ref_text, dur_s)
    pitch = config.pitch_band(gender, f0)

    takes = [{
        "id": "neutral",
        "emotion": "neutral",
        "wav": ref_wav,
        "ref_text": ref_text,
        "status": "ok",
        "metrics": {
            "dur_s": dur_s,
            "f0_hz": f0,
            "sim_to_primary": 1.0,
        },
    }]
    bank = getattr(config, "MOOD_BANKS", {}).get(vid) or {}
    for mkey, (mwav, mtxt) in bank.items():
        emo = _LEGACY_MOOD_MAP.get(mkey, mkey if mkey in config.TAKE_MOODS else "neutral")
        takes.append({
            "id": mkey,
            "emotion": emo,
            "wav": os.path.basename(str(mwav)),
            "ref_text": str(mtxt),
            "status": "ok",
            "metrics": {"sim_to_primary": 0.9},
        })

    return {
        "schema": 3,
        "id": vid,
        "name": str(info.get("name") or vid),
        "origin": "studio" if info.get("custom") else "builtin",
        "status": "active",
        "gender": gender,
        "age": ages[:2],
        "pitch": pitch,
        "tempo": tempo,
        "archetype": arch_obj,
        "register": reg,
        "polarity": polarity,
        "comedy": comedy,
        "modes": modes[:3],
        "narrator_ok": bool(narrator_ok),
        "timbre": timbres,
        "mass": mass,
        "brightness": brightness,
        "speech": speech,
        "fx_baked": fx_baked,
        "legacy_roles": list(cur_roles) if freeze_legacy else None,
        "human_fields": ["gender", "age", "archetype", "polarity"] if info.get("custom") else [],
        "notes": notes,
        "primary_take": "neutral",
        "takes": takes,
    }


def voice_to_flat_tags(voice: Dict) -> List[str]:
    """Преобразует структурированный v3-профиль в совместимый плоский список тегов."""
    out = []
    if voice.get("polarity"):
        out.append(voice["polarity"])
    if voice.get("comedy"):
        out.append(voice["comedy"])
    out.extend(voice.get("modes") or [])
    arch = voice.get("archetype") or {}
    if isinstance(arch, dict):
        if arch.get("main"):
            out.append(arch["main"])
        if arch.get("alt"):
            out.append(arch["alt"])
    out.extend(voice.get("age") or [])
    if voice.get("register"):
        out.append(voice["register"])
    out.extend(voice.get("timbre") or [])
    if voice.get("mass"):
        out.append(voice["mass"])
    if voice.get("brightness"):
        out.append(voice["brightness"])
    if voice.get("speech"):
        out.append(voice["speech"])
    out.extend(voice.get("notes") or [])
    return config.enforce_tag_limits(out)


def save_voice_v3(voice: Dict) -> Dict:
    """Атомарно сохраняет v3-профиль в data/voices/<id>.json и сбрасывает кэш."""
    vid = str(voice.get("id") or "").strip()
    if not vid:
        raise ValueError("Пустой id голоса")
    voice["schema"] = 3
    os.makedirs(config.VOICES_V3_DIR, exist_ok=True)
    p = _voice_path(vid)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(voice, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    _VOICES_CACHE.update(dir=None, sig=None, data={})
    config.sync_v3_takes_to_moods()
    return voice


def delete_voice_v3(vid: str) -> None:
    """Удаляет v3 JSON и .npy эмбеддинг (если были)."""
    for p in (_voice_path(vid), os.path.join(config.VOICE_EMB_DIR, f"{vid}.npy")):
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    _VOICES_CACHE.update(dir=None, sig=None, data={})


def load_all_voices_v3(force: bool = False) -> Dict[str, Dict]:
    """Читает единый слой data/voices/*.json (с кэшем по mtime) и дополняет недостающие из VOICE_CATALOG."""
    d = config.VOICES_V3_DIR
    sig = _dir_sig(d)
    if not force and _VOICES_CACHE["dir"] == d and _VOICES_CACHE["sig"] == sig and _VOICES_CACHE["data"]:
        return _VOICES_CACHE["data"]
    out: Dict[str, Dict] = {}
    if os.path.isdir(d):
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(d, fn), "r", encoding="utf-8") as _vf:
                    rec = json.load(_vf)
                vid = str(rec.get("id") or "").strip()
                if vid:
                    out[vid] = rec
            except Exception:
                continue
    for vid, info in config.VOICE_CATALOG.items():
        if vid not in out:
            out[vid] = v3_from_catalog(vid, info, freeze_legacy=True)
    _VOICES_CACHE.update(dir=d, sig=sig, data=out)
    return out


def get_voice_v3(vid: str) -> Optional[Dict]:
    return load_all_voices_v3().get(vid)


def resolve_take(voice: Dict, mood: str) -> Optional[Dict]:
    """Выбирает лучший Take актёра под настроение с откатом строго вниз к neutral."""
    takes = [t for t in (voice.get("takes") or []) if isinstance(t, dict) and t.get("status") != "rejected"]
    if not takes:
        return None
    m = str(mood or "neutral").strip().lower()
    # 1. Точное совпадение по take.id (совместимость со старыми calm/chase/battle/quiet)
    for t in takes:
        if str(t.get("id") or "").lower() == m:
            return t
    # 2. Откат по цепочке эмоций (никогда вверх)
    emo = _LEGACY_MOOD_MAP.get(m, m)
    for cand in EMOTION_FALLBACK.get(emo, (emo, "neutral")):
        for t in takes:
            if str(t.get("emotion") or "").lower() == cand:
                return t
    # 3. Основной take
    prim = str(voice.get("primary_take") or "neutral")
    for t in takes:
        if str(t.get("id") or "") == prim:
            return t
    return takes[0]


def build_voice_card(voice: Dict, alias: str = "V01", include_id: bool = True) -> str:
    """Компактная однострочная русская карточка голоса для 7B-14B LLM (без имени актёра и без отрицаний)."""
    g_map = {"male": "мужчина", "female": "женщина", "neutral": "нейтральный голос"}
    g_txt = g_map.get(voice.get("gender") or "male", "мужчина")
    age_txt = "/".join(voice.get("age") or ["зрелый"])
    head = f"{alias}: {g_txt}, {age_txt}" if include_id else f"{g_txt}, {age_txt}"

    sound_bits = []
    if voice.get("pitch"):
        sound_bits.append(voice["pitch"])
    sound_bits.extend(voice.get("timbre") or [])
    if voice.get("mass") and voice["mass"] != "средняя масса":
        sound_bits.append(voice["mass"])
    if voice.get("tempo") and voice["tempo"] != "средний":
        sound_bits.append(f"темп {voice['tempo']}")
    if voice.get("speech"):
        sound_bits.append(voice["speech"])

    parts = [head]
    if sound_bits:
        parts.append("голос " + ", ".join(sound_bits))
    arch = voice.get("archetype") or {}
    a_bits = [x for x in (arch.get("main"), arch.get("alt")) if x]
    if a_bits:
        parts.append("амплуа: " + ", ".join(a_bits))
    if voice.get("register"):
        parts.append("регистр: " + voice["register"])
    tone_bits = [f"тон {voice.get('polarity') or 'нейтральный'}"]
    com = voice.get("comedy") or "без комедии"
    if com == "комизм допустим":
        tone_bits.append("комизм допустим")
    elif com == "только комедия":
        tone_bits.append("комедийный")
    parts.append(", ".join(tone_bits))
    modes = voice.get("modes") or ["реализм"]
    parts.append("режимы: " + ", ".join(modes))
    if voice.get("narrator_ok"):
        parts.append("диктор 3-го лица")
    emos = []
    for t in (voice.get("takes") or []):
        if t.get("status") != "rejected":
            em = config.TAKE_MOOD_RU.get(t.get("emotion") or "neutral", t.get("emotion") or "neutral")
            if em not in emos:
                emos.append(em)
    if emos:
        parts.append("эмоции: " + ", ".join(emos))
    if voice.get("notes"):
        parts.append("метки: " + ", ".join(voice["notes"]))
    return "; ".join(parts) + "."


def coverage_matrix(voices: Optional[Dict[str, Dict]] = None, min_target: int = 3) -> Dict:
    """Матрица покрытия базы gender x age x polarity: показывает, в каких ячейках < min_target голосов."""
    vmap = voices if voices is not None else load_all_voices_v3()
    genders = ("male", "female", "neutral")
    ages = ("ребёнок", "молодой", "зрелый", "пожилой")
    pols = ("светлый", "нейтральный", "тёмный")
    cells = {}
    for g in genders:
        for a in ages:
            for p in pols:
                cells[f"{g}|{a}|{p}"] = {"gender": g, "age": a, "polarity": p, "total": 0, "qwen": 0}
    for v in vmap.values():
        if v.get("status") == "disabled":
            continue
        g = v.get("gender") or "male"
        p = v.get("polarity") or "нейтральный"
        is_qwen = bool(config.VOICE_CATALOG.get(v.get("id", ""), {}).get("qwen"))
        v_ages = v.get("age") or ["зрелый"]
        mapped_ages = set()
        for a in v_ages:
            if a in ("ребёнок", "подросток"):
                mapped_ages.add("ребёнок")
            elif a in ("пожилой", "древний"):
                mapped_ages.add("пожилой")
            elif a in ("молодой", "зрелый"):
                mapped_ages.add(a)
        for a in mapped_ages:
            key = f"{g}|{a}|{p}"
            if key in cells:
                cells[key]["total"] += 1
                if is_qwen:
                    cells[key]["qwen"] += 1
    gaps = [c for c in cells.values() if c["qwen"] < min_target]
    gaps.sort(key=lambda c: (c["qwen"], c["total"]))
    total_qwen = sum(1 for vid in vmap if config.VOICE_CATALOG.get(vid, {}).get("qwen"))
    return {"total_voices": len(vmap), "total_qwen": total_qwen, "min_target": min_target, "cells": list(cells.values()), "gaps": gaps}


def migrate_all_to_v3(overwrite: bool = False) -> Dict:
    """Однократная/идемпотентная миграция всех голосов каталога в data/voices/*.json."""
    os.makedirs(config.VOICES_V3_DIR, exist_ok=True)
    created, updated, skipped = 0, 0, 0
    for vid, info in config.VOICE_CATALOG.items():
        p = _voice_path(vid)
        if os.path.isfile(p) and not overwrite:
            skipped += 1
            continue
        v3 = v3_from_catalog(vid, info, freeze_legacy=True)
        existed = os.path.isfile(p)
        save_voice_v3(v3)
        if existed:
            updated += 1
        else:
            created += 1
    config.sync_v3_takes_to_moods()
    return {"created": created, "updated": updated, "skipped": skipped, "total": len(config.VOICE_CATALOG)}
