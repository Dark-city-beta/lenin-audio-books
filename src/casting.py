"""
Lenin Books 0.4: автокастинг голосов персонажей.

Правила:
1. Персонажи сортируются по числу реплик: главным героям голоса раздаются первыми.
2. Сначала идут голоса основной модели Silero v5_6 (лучшие интонации), затем Silero СНГ;
   голоса с нетипичной для пола высотой идут в самом конце.
3. Внутри этого порядка каждый следующий голос выбирается максимально непохожим по высоте
   тона (f0) на рассказчика и на уже розданные голоса того же пола.
4. Голоса Edge и отключённые пользователем голоса автоматически не раздаются.
5. Голос рассказчика персонажам не достаётся. Если рассказчик из Edge, не достаётся и его
   запасной голос Silero (иначе при сбое Edge рассказчик и персонаж зазвучат одинаково).
"""
from collections import Counter
from typing import Dict, List, Optional

import config

# Чем меньше число, тем раньше голос раздаётся (главным героям)
ENGINE_PRIORITY = {"silero": 0, "silero_cis": 1, "edge": 2}

# Голоса с нетипичной для пола высотой (высокий мужской, низкий женский) раздаются последними,
# чтобы, например, волк не заговорил почти женским голосом
ATYPICAL_MALE_F0 = 145
ATYPICAL_FEMALE_F0 = 175


def _tier(vid: str):
    info = config.VOICE_CATALOG[vid]
    f0 = info.get("f0", 0)
    atypical = (info["gender"] == "male" and f0 > ATYPICAL_MALE_F0) or \
               (info["gender"] == "female" and f0 < ATYPICAL_FEMALE_F0)
    return (int(atypical), ENGINE_PRIORITY.get(info["engine"], 9))


def _distinct_order(candidates: List[str], reference_f0: List[int]) -> List[str]:
    """Порядок раздачи: типичные голоса раньше, затем по приоритету движка, внутри «самый непохожий на уже выбранные»."""
    catalog = config.VOICE_CATALOG
    ordered: List[str] = []
    refs = list(reference_f0)
    for tier in sorted({_tier(v) for v in candidates}):
        left = [v for v in candidates if _tier(v) == tier]
        while left:
            if refs:
                best = max(left, key=lambda v: (min(abs(catalog[v]["f0"] - r) for r in refs), -catalog[v]["f0"]))
            else:
                best = min(left, key=lambda v: catalog[v]["f0"])  # без ориентира начинаем с самого низкого
            ordered.append(best)
            refs.append(catalog[best]["f0"])
            left.remove(best)
    return ordered


def voice_pool(gender: str, narrator_voice: str, excluded_voices: Optional[List[str]] = None) -> List[str]:
    """Голоса для автокастинга заданного пола в порядке раздачи."""
    catalog = config.VOICE_CATALOG
    excluded = set(excluded_voices or [])
    narrator = catalog.get(narrator_voice, {})
    # Голоса рассказчика: сам голос и (для Edge) его запасной голос Silero, которым он заговорит при сбое Edge
    reserved = {narrator_voice}
    if narrator.get("engine") == "edge" and narrator.get("fallback"):
        reserved.add(narrator["fallback"])

    cands = [v for v, i in catalog.items()
             if i["gender"] == gender and i.get("auto_cast", True) and v not in excluded and v not in reserved]
    if not cands:  # всё отключено: берём любые включённые голоса этого пола, кроме голосов рассказчика
        cands = [v for v, i in catalog.items() if i["gender"] == gender and v not in excluded and v not in reserved]
    if not cands:  # совсем ничего: любые включённые голоса
        cands = [v for v in catalog if v not in excluded and v not in reserved] or [narrator_voice]

    refs = [narrator["f0"]] if narrator.get("gender") == gender and "f0" in narrator else []
    return _distinct_order(cands, refs)


def cast_voices(script: List[Dict], narrator_voice: str,
                excluded_voices: Optional[List[str]] = None, verbose: bool = True) -> Dict[str, str]:
    """Назначает голоса всем персонажам сценария (меняет script на месте). Возвращает {персонаж: голос}."""
    counts: Counter = Counter()
    genders: Dict[str, Counter] = {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or "Персонаж"
            counts[spk] += 1
            genders.setdefault(spk, Counter())[e.get("gender") or "male"] += 1

    pools = {g: voice_pool(g, narrator_voice, excluded_voices) for g in ("male", "female")}
    used = {"male": 0, "female": 0}
    mapping: Dict[str, str] = {}
    for spk, _n in counts.most_common():
        g = genders[spk].most_common(1)[0][0]
        g = g if g in pools else "male"
        pool = pools[g]
        mapping[spk] = pool[used[g] % len(pool)]
        used[g] += 1

    for e in script:
        if e.get("type") == "dialogue":
            e["voice"] = mapping.get(e.get("speaker") or "Персонаж", e.get("voice"))
        else:
            e["voice"] = narrator_voice

    if verbose and mapping:
        narr = config.VOICE_CATALOG.get(narrator_voice, {})
        print(f"  Автокастинг: рассказчик {narr.get('name', narrator_voice)} ({narrator_voice})", flush=True)
        for spk, vid in mapping.items():
            info = config.VOICE_CATALOG.get(vid, {})
            print(f"    {spk} ({counts[spk]} репл.) -> {info.get('name', vid)} [{vid}, {info.get('pitch', '')}]", flush=True)
        for g, n in used.items():
            if n > len(pools[g]):
                print(f"  ВНИМАНИЕ: {g}-персонажей {n}, а голосов {len(pools[g])}: часть голосов повторяется", flush=True)
    return mapping
