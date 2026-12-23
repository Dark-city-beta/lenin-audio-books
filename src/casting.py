"""
Lenin Audio Books 0.4: автокастинг голосов персонажей.

Правила:
1. Персонажи сортируются по числу реплик: главным героям голоса раздаются первыми.
2. Сначала идут голоса основной модели Silero v5_6 (лучшие интонации), затем Silero СНГ;
   голоса с нетипичной для пола высотой идут в самом конце.
3. Внутри этого порядка каждый следующий голос выбирается максимально непохожим по высоте
   тона (f0) на рассказчика и на уже розданные голоса того же пола.
4. Отключённые пользователем голоса автоматически не раздаются.
5. Голос рассказчика персонажам не достаётся.
6. (декабрь 2026) Когда персонажей больше, чем голосов, голос делят только те, кто не говорит
   друг с другом: собеседники (соседние реплики в одной сцене) всегда звучат по-разному.
   Голос из серии тоже уступается, если в этой книге его носитель говорит с более важным
   персонажем с тем же голосом. Раньше все «лишние» персонажи получали один и тот же голос,
   и двое таких в одной сцене («Демон» и «Марот») звучали одинаково.
"""
from collections import Counter
from typing import Dict, List, Optional

import config

# Чем меньше число, тем раньше голос раздаётся (главным героям)
ENGINE_PRIORITY = {"silero": 0, "silero_cis": 1}

# Голоса с нетипичной для пола высотой (высокий мужской, низкий женский) раздаются последними,
# чтобы, например, волк не заговорил почти женским голосом
ATYPICAL_MALE_F0 = 145
ATYPICAL_FEMALE_F0 = 175


def _tier(vid: str, prefer_qwen: bool = False):
    info = config.VOICE_CATALOG[vid]
    f0 = info.get("f0", 0)
    atypical = (info["gender"] == "male" and f0 > ATYPICAL_MALE_F0) or \
               (info["gender"] == "female" and f0 < ATYPICAL_FEMALE_F0)
    if prefer_qwen:
        if info.get("qwen"):
            prio = 0
        elif info["engine"] == "silero":
            prio = 1
        elif info["engine"] == "silero_cis":
            prio = 2
        else:
            prio = 3
        return (int(atypical), prio)
    return (int(atypical), ENGINE_PRIORITY.get(info["engine"], 9))


def _distinct_order(candidates: List[str], reference_f0: List[int], prefer_qwen: bool = False) -> List[str]:
    """Порядок раздачи: типичные голоса раньше, затем по приоритету движка, внутри «самый непохожий на уже выбранные»."""
    catalog = config.VOICE_CATALOG
    ordered: List[str] = []
    refs = list(reference_f0)
    for tier in sorted({_tier(v, prefer_qwen=prefer_qwen) for v in candidates}):
        left = [v for v in candidates if _tier(v, prefer_qwen=prefer_qwen) == tier]
        while left:
            if refs:
                best = max(left, key=lambda v: (min(abs(catalog[v]["f0"] - r) for r in refs), -catalog[v]["f0"]))
            else:
                best = min(left, key=lambda v: catalog[v]["f0"])  # без ориентира начинаем с самого низкого
            ordered.append(best)
            refs.append(catalog[best]["f0"])
            left.remove(best)
    return ordered


def _auto(info: Dict) -> bool:
    """Голос раздаётся автоматически? Голоса существ (фэнтези, auto_cast=False) назначаются только вручную."""
    return info.get("auto_cast", True)


def voice_pool(gender: str, narrator_voice: str, excluded_voices: Optional[List[str]] = None) -> List[str]:
    """Голоса для автокастинга заданного пола в порядке раздачи."""
    catalog = config.VOICE_CATALOG
    excluded = set(excluded_voices or [])
    narrator = catalog.get(narrator_voice, {})
    reserved = {narrator_voice}
    cands = [v for v, i in catalog.items()
             if i["gender"] == gender and i.get("auto_cast", True) and v not in excluded and v not in reserved]
    if not cands:  # всё отключено: берём любые включённые голоса этого пола, кроме голосов рассказчика
        cands = [v for v, i in catalog.items()
                 if i["gender"] == gender and v not in excluded and v not in reserved and _auto(i)]
    if not cands:  # совсем ничего: любые включённые голоса
        cands = [v for v, i in catalog.items() if v not in excluded and v not in reserved and _auto(i)] or [narrator_voice]

    refs = [narrator["f0"]] if narrator.get("gender") == gender and "f0" in narrator else []
    return _distinct_order(cands, refs)


def _talks_with(script: List[Dict]) -> Dict[str, Counter]:
    """Кто с кем разговаривает: соседние реплики разных персонажей (не дальше 4 частей, в одной сцене)."""
    co: Dict[str, Counter] = {}
    last_i, last_spk = None, None
    for i, e in enumerate(script):
        if e.get("type") == "chapter_title" or e.get("scene_start"):
            last_i, last_spk = None, None
        if e.get("type") != "dialogue":
            continue
        spk = e.get("speaker") or "Персонаж"
        if last_spk and last_spk != spk and i - last_i <= 4:
            co.setdefault(spk, Counter())[last_spk] += 1
            co.setdefault(last_spk, Counter())[spk] += 1
        last_i, last_spk = i, spk
    return co


def _role_voice_pool(
    role: str,
    gender: str,
    narrator_voice: str,
    excluded: set,
    disabled_subgroups: set,
    voice_roles_map: Dict[str, List[str]],
    prefer_qwen: bool = False,
) -> List[str]:
    """Голоса, допущенные на роль и пол, с приоритетом профильных голосов для спецролей."""
    catalog = config.VOICE_CATALOG
    narrator = catalog.get(narrator_voice, {})
    refs = [narrator["f0"]] if narrator.get("gender") == gender and "f0" in narrator else []
    cands = [
        v for v, i in catalog.items()
        if i["gender"] == gender
        and v not in excluded
        and v != narrator_voice
        and i.get("subgroup") not in disabled_subgroups
        and role in voice_roles_map.get(v, [])
    ]
    if not cands:
        return []
    if role == "human":
        return _distinct_order(cands, refs, prefer_qwen=prefer_qwen)
    # Для спецроли сначала профильные голоса (фэнтези или без роли human), затем универсальные
    special = [
        v for v in cands
        if catalog[v].get("group") == "fantasy" or "human" not in voice_roles_map.get(v, [])
    ]
    general = [v for v in cands if v not in special]
    return _distinct_order(special, refs, prefer_qwen=prefer_qwen) + _distinct_order(general, refs, prefer_qwen=prefer_qwen)


def cast_voices(
    script: List[Dict],
    narrator_voice: str,
    excluded_voices: Optional[List[str]] = None,
    verbose: bool = True,
    fixed: Optional[Dict[str, str]] = None,
    char_roles: Optional[Dict[str, str]] = None,
    disabled_subgroups: Optional[List[str]] = None,
    prefer_qwen: bool = False,
) -> Dict[str, str]:
    """
    Назначает голоса всем персонажам сценария (меняет script на месте). Возвращает {персонаж: голос}.
    fixed: голоса персонажей серии {имя: голос}. Они сохраняются, если голос включён, не занят
    рассказчиком и подходит по полу; новым персонажам достаются голоса, не занятые серией.
    """
    counts: Counter = Counter()
    genders: Dict[str, Counter] = {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or "Персонаж"
            counts[spk] += 1
            genders.setdefault(spk, Counter())[e.get("gender") or "male"] += 1

    fixed = fixed or {}
    series_taken = {v for v in fixed.values() if v}
    mapping: Dict[str, str] = {}
    kept = []
    reserved = {narrator_voice}
    excluded = set(excluded_voices or [])
    disabled_sg = set(disabled_subgroups or [])
    v_roles = config.all_voice_roles()
    roles_map: Dict[str, str] = {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or "Персонаж"
            if spk not in roles_map:
                roles_map[spk] = (char_roles or {}).get(spk) or e.get("role") or "human"
    pools = {}
    for g in ("male", "female"):
        hp = _role_voice_pool("human", g, narrator_voice, excluded, disabled_sg, v_roles, prefer_qwen=prefer_qwen)
        pools[g] = hp or voice_pool(g, narrator_voice, excluded_voices)
    # Главные герои этой книги: их голос не делим ни с кем, даже если так записано в серии
    top = {s for s, _n in counts.most_common(3)}
    holder: Dict[str, str] = {}
    co = _talks_with(script)

    def clash(spk: str, v: str) -> int:
        """Сколько раз spk говорит рядом с теми, у кого уже голос v."""
        return sum(n for o, n in co.get(spk, {}).items() if mapping.get(o) == v)
    for spk, _n in counts.most_common():
        g = genders[spk].most_common(1)[0][0]
        v = fixed.get(spk)
        # Голос серии (в том числе выбранный вручную) оставляем, если он включён и не у рассказчика
        if v and v in config.VOICE_CATALOG and v not in excluded and v not in reserved \
                and config.VOICE_CATALOG[v]["gender"] == g and holder.get(v) not in top and not clash(spk, v):
            mapping[spk] = v
            kept.append(spk)
            holder.setdefault(v, spk)

    for spk, _n in counts.most_common():
        if spk in mapping:
            continue
        g = genders[spk].most_common(1)[0][0]
        g = g if g in pools else "male"
        pool = pools[g]
        in_book = set(mapping.values())
        role = roles_map.get(spk, "human")
        chosen = None
        if role != "human":
            spec_pool = _role_voice_pool(role, g, narrator_voice, excluded, disabled_sg, v_roles, prefer_qwen=prefer_qwen)
            spec_free = [v for v in spec_pool if v not in series_taken and v not in in_book] or [v for v in spec_pool if v not in in_book]
            if spec_free:
                chosen = spec_free[0]
        if chosen:
            mapping[spk] = chosen
            continue
        # Сначала голоса, не занятые ни серией, ни этой книгой; потом не занятые книгой
        free = [v for v in pool if v not in series_taken and v not in in_book] or [v for v in pool if v not in in_book]
        if free:
            mapping[spk] = free[0]
        else:
            # Голосов не хватило: повторяем голос самого незаметного персонажа книги,
            # чтобы эпизодический герой не заговорил голосом главного
            weight = {v: 0 for v in pool}
            for other, v in mapping.items():
                if v in weight:
                    weight[v] = max(weight[v], counts[other])
            # и только среди тех, с кем он не разговаривает (собеседники всегда звучат по-разному)
            mapping[spk] = min(pool, key=lambda v: (clash(spk, v), weight[v], pool.index(v)))

    thought_to_narrator = getattr(config, "THOUGHT_VOICE", "character") == "narrator"
    for e in script:
        if e.get("type") == "dialogue":
            spk_name = e.get("speaker") or "Персонаж"
            e["voice"] = mapping.get(spk_name, e.get("voice"))
            e["role"] = roles_map.get(spk_name, "human")
            if thought_to_narrator and e.get("is_thought"):
                e["voice"] = narrator_voice
        else:
            e["voice"] = narrator_voice

    if verbose and mapping:
        narr = config.VOICE_CATALOG.get(narrator_voice, {})
        print(f"  Автокастинг: рассказчик {narr.get('name', narrator_voice)} ({narrator_voice})"
              + (f", голосов из серии: {len(kept)}" if fixed else ""), flush=True)
        for spk, _n in counts.most_common():
            vid = mapping[spk]
            info = config.VOICE_CATALOG.get(vid, {})
            mark = " (серия)" if spk in kept else ""
            r = roles_map.get(spk, "human")
            rmark = f" [роль: {r}]" if r != "human" else ""
            print(f"    {spk} ({counts[spk]} репл.) -> {info.get('name', vid)} [{vid}, {info.get('pitch', '')}]{rmark}{mark}", flush=True)
        for g in ("male", "female"):
            n = sum(1 for s in counts if genders[s].most_common(1)[0][0] == g)
            if n > len(pools[g]):
                print(f"  ВНИМАНИЕ: {g}-персонажей {n}, а голосов {len(pools[g])}: часть голосов повторяется", flush=True)
    return mapping
