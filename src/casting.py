import re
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
from typing import Dict, List, Optional, Tuple

import config

# Чем меньше число, тем раньше голос раздаётся (главным героям)
ENGINE_PRIORITY = {"silero": 0, "silero_cis": 1}

# Голоса с нетипичной для пола высотой (высокий мужской, низкий женский) раздаются последними,
# чтобы, например, волк не заговорил почти женским голосом
ATYPICAL_MALE_F0 = 145
ATYPICAL_FEMALE_F0 = 175


def _tier(vid: str, prefer_qwen: bool = False, allow_atypical: bool = False):
    info = config.VOICE_CATALOG[vid]
    f0 = info.get("f0", 0)
    atypical = False if allow_atypical else (
        (info["gender"] == "male" and f0 > ATYPICAL_MALE_F0) or
        (info["gender"] == "female" and 0 < f0 < ATYPICAL_FEMALE_F0)
    )
    if prefer_qwen:
        if info.get("qwen"):
            prio = 0
        elif info["engine"] == "espeech_ref":
            prio = 1
        elif info["engine"] == "silero":
            prio = 2
        elif info["engine"] == "silero_cis":
            prio = 3
        else:
            prio = 4
        return (prio, int(atypical))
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


def voice_pool(
    gender: str,
    narrator_voice: str,
    excluded_voices: Optional[List[str]] = None,
    disabled_subgroups: Optional[set] = None,
    prefer_qwen: bool = False,
) -> List[str]:
    """Голоса для автокастинга заданного пола в порядке раздачи."""
    catalog = config.VOICE_CATALOG
    excluded = set(excluded_voices or [])
    dis_sg = set(disabled_subgroups or ())
    narrator = catalog.get(narrator_voice, {})
    reserved = {narrator_voice}
    allowed_g = ("neutral",) if gender == "neutral" else (gender, "neutral")
    cands = []
    if prefer_qwen:
        cands = [
            v for v, i in catalog.items()
            if i["gender"] in allowed_g and i.get("qwen")
            and i.get("subgroup") not in dis_sg
            and v not in excluded and v not in reserved
        ]
    if not cands:
        cands = [
            v for v, i in catalog.items()
            if i["gender"] in allowed_g and i.get("auto_cast", True)
            and i.get("subgroup") not in dis_sg
            and v not in excluded and v not in reserved
        ]
    if not cands:  # всё отключено: берём любые включённые голоса этого пола, кроме голосов рассказчика
        cands = [
            v for v, i in catalog.items()
            if i["gender"] in allowed_g and i.get("subgroup") not in dis_sg
            and v not in excluded and v not in reserved and (_auto(i) or (prefer_qwen and i.get("qwen")))
        ]
    if not cands:  # совсем ничего: любые включённые голоса
        cands = [
            v for v, i in catalog.items()
            if v not in excluded and v not in reserved and (_auto(i) or (prefer_qwen and i.get("qwen")))
        ] or [narrator_voice]

    refs = [narrator["f0"]] if narrator.get("gender") == gender and "f0" in narrator else []
    return _distinct_order(cands, refs, prefer_qwen=prefer_qwen)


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
    allowed_g = ("neutral",) if gender == "neutral" else (gender, "neutral")
    cands = [
        v for v, i in catalog.items()
        if i["gender"] in allowed_g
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


_POL_SET = frozenset(config.VOICE_POLARITY_TAGS)
_COMEDY_SET = frozenset(config.VOICE_COMEDY_TAGS)
_MODE_SET = frozenset(config.VOICE_MODE_TAGS)
_REGISTER_SET = frozenset(config.VOICE_REGISTER_TAGS)
_ARCHETYPE_SET = frozenset(config.VOICE_ARCHETYPE_TAGS)
_AGE_LIST = list(config.VOICE_AGE_TAGS)
_AGE_IDX = {a: i for i, a in enumerate(_AGE_LIST)}
_TIMBRE_SET = frozenset(config.VOICE_TIMBRE_TAGS)
_MASS_SET = frozenset(config.VOICE_MASS_TAGS)
_BRIGHT_SET = frozenset(config.VOICE_BRIGHTNESS_TAGS)
_SPEECH_SET = frozenset(config.VOICE_SPEECH_TAGS)

_ARCH_GROUP = {
    t: gid for gid, g in config.VOICE_TAG_GROUPS.items() if g.get("layer") == "archetype" for t in g["tags"]
}
_ADJACENT_REGISTERS = {
    "народный": {"уличный", "архаичный", "деловой"},
    "уличный": {"народный"},
    "деловой": {"народный", "интеллигентный", "официозный"},
    "интеллигентный": {"деловой", "аристократичный", "архаичный"},
    "аристократичный": {"интеллигентный", "официозный"},
    "официозный": {"деловой", "аристократичный"},
    "архаичный": {"народный", "интеллигентный"},
}
_PITCH_LIST = ("низкий", "средний", "высокий")
_PITCH_IDX = {p: i for i, p in enumerate(_PITCH_LIST)}
_LIGHT_SIGNALS = frozenset({"светлый", "добрый"})
_DARK_SIGNALS = frozenset({"тёмный", "злодей-интеллектуал", "громила / хищник", "безумец / фанатик"})
_SERIOUS_SIGNALS = frozenset({"властитель", "злодей-интеллектуал", "воин / силовик", "безумец / фанатик"})


def _voice_tag_score(
    vid: str,
    wanted_traits: List[str],
    voice_tags_map: Dict[str, List[str]],
    char_importance: str = "secondary",
    char_moods: Optional[List[str]] = None,
    v3_map: Optional[Dict[str, Dict]] = None,
) -> float:
    """v3-скоринг: сырая сумма баллов (без перенормировки к 100), половинный вес при null, жёсткая полярность и комизм."""
    if not wanted_traits:
        return 0.0
    wanted_list = [str(tr or "").strip().lower() for tr in wanted_traits if str(tr or "").strip() and str(tr).strip().lower() != "unknown"]
    if not wanted_list:
        return 0.0
    wanted_set = set(wanted_list)
    vlist = [str(x or "").strip().lower() for x in voice_tags_map.get(vid, [])]
    vset = set(vlist)
    info = config.VOICE_CATALOG.get(vid, {})
    v3 = (v3_map or {}).get(vid) or {}
    score = 0.0

    # 1. Архетипы (main +25, тот же квадрант +15, alt +10)
    c_arch = [t for t in wanted_list if t in _ARCHETYPE_SET]
    v_arch = [t for t in vlist if t in _ARCHETYPE_SET]
    if c_arch and v_arch:
        if c_arch[0] == v_arch[0]:
            score += 25.0
        elif c_arch[0] in v_arch[1:]:
            score += 10.0
        elif set(c_arch[1:]) & set(v_arch):
            score += 10.0
        elif {_ARCH_GROUP.get(x) for x in c_arch} & {_ARCH_GROUP.get(x) for x in v_arch}:
            score += 15.0

    # 2. Возраст (6 ступеней: 0 -> +20, ±1 -> +12, ±2 -> +4, >=3 -> -30)
    c_ages = [_AGE_IDX[t] for t in wanted_list if t in _AGE_IDX]
    v_ages = [_AGE_IDX[t] for t in vlist if t in _AGE_IDX]
    if c_ages and v_ages:
        dist = min(abs(ca - va) for ca in c_ages for va in v_ages)
        if dist == 0:
            score += 20.0
        elif dist == 1:
            score += 12.0
        elif dist == 2:
            score += 4.0
        else:
            score -= 30.0

    # 3. Полярность (+10 / с neutral +5 / конфликт светлый <-> тёмный = -35)
    char_light = bool(wanted_set & _LIGHT_SIGNALS)
    char_dark = bool(wanted_set & _DARK_SIGNALS)
    voice_light = bool(vset & _LIGHT_SIGNALS)
    voice_dark = bool(vset & _DARK_SIGNALS)
    c_pol = wanted_set & _POL_SET
    v_pol = vset & _POL_SET
    if c_pol and v_pol:
        if c_pol & v_pol:
            score += 10.0
        elif "нейтральный" in c_pol or "нейтральный" in v_pol:
            score += 5.0
    if char_dark and not char_light and voice_light and not voice_dark:
        score -= 35.0
    elif char_light and not char_dark and voice_dark and not voice_light:
        score -= 35.0

    # 4. Комизм (отдельно от полярности: только комедия на серьёзной драме = -25)
    c_comic = ("только комедия" in wanted_set) or ("комизм допустим" in wanted_set) or ("комичный" in wanted_set)
    char_serious = bool(wanted_set & _SERIOUS_SIGNALS) or ("без комедии" in wanted_set)
    v_com_only = ("только комедия" in vset) or ("комичный" in vset)
    v_com_ok = "комизм допустим" in vset
    if c_comic:
        if v_com_only:
            score += 8.0
        elif v_com_ok:
            score += 5.0
    elif (char_dark or char_serious) and v_com_only:
        score -= 25.0

    # 5. Жанровый режим (+10 прямое, real вместо сказки +6, монстр в реализме -40)
    c_modes = wanted_set & _MODE_SET
    v_modes = vset & _MODE_SET
    if c_modes:
        if c_modes & v_modes:
            score += 10.0
        elif "сказка / гротеск" in c_modes and "реализм" in v_modes:
            score += 6.0
        elif "реализм" in c_modes and v_modes and "реализм" not in v_modes:
            score -= 40.0
    elif v_modes and "реализм" not in v_modes:
        score -= 15.0

    # 6. Тембр (+10) и особенности речи (+8 только если требует книга)
    c_tim = wanted_set & _TIMBRE_SET
    v_tim = vset & _TIMBRE_SET
    if c_tim and v_tim:
        score += min(10.0, 6.0 * len(c_tim & v_tim))
    c_sp = wanted_set & _SPEECH_SET
    v_sp = vset & _SPEECH_SET
    if c_sp and v_sp and (c_sp & v_sp):
        score += 8.0

    # 7. Регистр (+5 прямое, +2.5 смежное или null у голоса - защита быстро размеченных!)
    c_regs = wanted_set & _REGISTER_SET
    v_regs = vset & _REGISTER_SET
    if c_regs:
        if not v_regs:
            score += 2.5
        elif c_regs & v_regs:
            score += 5.0
        elif any(vr in _ADJACENT_REGISTERS.get(cr, set()) for cr in c_regs for vr in v_regs):
            score += 2.5

    # 8. Масса (+5 прямое, +2.5 при null, конфликт лёгкий <-> тяжёлый = -12)
    c_mass = wanted_set & _MASS_SET
    v_mass = vset & _MASS_SET
    if c_mass:
        if not v_mass:
            score += 2.5
        elif c_mass & v_mass:
            score += 5.0
        elif ("лёгкий" in c_mass and "тяжёлый" in v_mass) or ("тяжёлый" in c_mass and "лёгкий" in v_mass):
            score -= 12.0

    # 9. Авто-высота по F0 (+10 / соседний +4)
    p_band = v3.get("pitch") or (config.pitch_band(info.get("gender", "male"), int(info.get("f0") or 0)) if info else "средний")
    want_pitch = next((p for p in _PITCH_LIST if p in wanted_set), None)
    if not want_pitch:
        if "тяжёлый" in c_mass:
            want_pitch = "низкий"
        elif "лёгкий" in c_mass or "гнусавый" in c_tim:
            want_pitch = "высокий"
    if want_pitch and p_band in _PITCH_IDX:
        pd = abs(_PITCH_IDX[want_pitch] - _PITCH_IDX[p_band])
        if pd == 0:
            score += 10.0
        elif pd == 1:
            score += 4.0
        else:
            score -= 4.0

    # 10. Яркость под значимость персонажа
    v_br = vset & _BRIGHT_SET
    if char_importance == "main":
        if "особый" in v_br:
            score += 5.0
        elif "характерный" in v_br:
            score += 3.0
    elif char_importance == "episodic":
        if "фоновый" in v_br:
            score += 5.0
        elif "особый" in v_br:
            score -= 4.0

    # 11. Эмоциональное покрытие takes (+8 * доля покрытых не-neutral эмоций) и штраф non-neutral primary
    if v3:
        prim_id = v3.get("primary_take") or "neutral"
        takes = v3.get("takes") or []
        prim_tk = next((t for t in takes if t.get("id") == prim_id), None)
        if prim_tk and prim_tk.get("emotion") not in (None, "", "neutral"):
            score -= 15.0
        if char_moods:
            non_neut = [m for m in char_moods if m and m != "neutral"]
            if non_neut:
                avail = {t.get("emotion") for t in takes if t.get("status") != "rejected"}
                covered = sum(1 for m in non_neut if m in avail)
                score += round(8.0 * covered / len(non_neut), 2)
    # Если голос neutral, а у персонажа нет маркеров ребёнка/робота/существа - слегка снижаем приоритет,
    # чтобы обычный взрослый мужчина/женщина предпочитал голос своего пола, а ИИ/ребёнок/дух спокойно брал neutral
    if info.get("gender") == "neutral":
        neutral_wants = {"ребёнок", "синтетика / эфир", "монстр / нелюдь", "сказка / гротеск"}
        if not (wanted_set & neutral_wants):
            score -= 8.0
    return score


def _llm_stepwise_tiebreak(
    spk: str,
    gender: str,
    wanted: List[str],
    top3_vids: List[str],
    line_sample: str,
    v3_map: Dict[str, Dict],
) -> Tuple[Optional[str], str]:
    """Пошаговый LLM-тайбрейкер для 1 главного персонажа на очищенном Top-3 (при разрыве Top-1/Top-2 < 6)."""
    if len(top3_vids) < 2:
        return None, ""
    try:
        from src.llm_dialog_tagger import LLMClient
        from src import voices as _v3
        client = LLMClient()
        if not client.available():
            return None, ""
    except Exception:
        return None, ""
    import random
    shuffled = list(top3_vids[:3])
    random.Random(spk).shuffle(shuffled)
    alias_to_vid = {f"V0{i+1}": vid for i, vid in enumerate(shuffled)}
    cards = []
    for alias, vid in alias_to_vid.items():
        rec = v3_map.get(vid) or _v3.v3_from_catalog(vid)
        cards.append(_v3.build_voice_card(rec, alias=alias, include_id=True))
    g_ru = {"male": "мужчина", "female": "женщина", "neutral": "нейтральный"}.get(gender, "мужчина")
    system = (
        "Ты режиссёр кастинга аудиокниги. Выбери ОДИН лучший голос (V01, V02 или V03) для персонажа. "
        "Соблюдай полярность (светлый не отдавать тёмному злодею) и жанр. "
        'Верни строго JSON: {"pick": "V01", "reason": "до 6 слов"}.'
    )
    user = (
        f"Персонаж: {spk} ({g_ru}) | профиль: {', '.join(wanted) or 'не указан'}"
        + (f" | реплика: «{line_sample[:100]}»" if line_sample else "")
        + "\n\nКандидаты:\n" + "\n".join(cards)
    )
    try:
        data = client.chat_json(system, user, max_tokens=160, thinking=False)
        pick_alias = str((data or {}).get("pick") or "").strip().upper()
        if pick_alias in alias_to_vid:
            return alias_to_vid[pick_alias], str((data or {}).get("reason") or "выбор режиссёра").strip()[:60]
    except Exception:
        pass
    return None, ""


def _improve_by_swaps(
    mapping: Dict[str, str],
    score_cache: Dict[str, Dict[str, float]],
    cooccur: Dict[str, set],
    frozen: set,
    max_rounds: int = 3,
) -> int:
    """Локальный поиск парных перестановок для повышения суммы баллов без конфликтов в сценах."""
    swaps = 0
    catalog = config.VOICE_CATALOG
    movables = [s for s in mapping if s not in frozen]
    for _ in range(max_rounds):
        improved = False
        for i in range(len(movables)):
            a = movables[i]
            va = mapping[a]
            ga = catalog.get(va, {}).get("gender")
            for j in range(i + 1, len(movables)):
                b = movables[j]
                vb = mapping[b]
                if va == vb or catalog.get(vb, {}).get("gender") != ga:
                    continue
                if any(mapping.get(nb) == vb for nb in cooccur.get(a, ()) if nb != b):
                    continue
                if any(mapping.get(nb) == va for nb in cooccur.get(b, ()) if nb != a):
                    continue
                cur = score_cache.get(a, {}).get(va, 0.0) + score_cache.get(b, {}).get(vb, 0.0)
                nxt = score_cache.get(a, {}).get(vb, 0.0) + score_cache.get(b, {}).get(va, 0.0)
                if nxt > cur + 1.0:
                    mapping[a], mapping[b] = vb, va
                    swaps += 1
                    improved = True
                    break
        if not improved:
            break
    return swaps


def _llm_director_cast(
    target_spks: List[str],
    genders: Dict[str, Counter],
    char_traits: Dict[str, List[str]],
    pools: Dict[str, List[str]],
    script: List[Dict],
    voice_tags_map: Dict[str, List[str]],
    taken_voices: set,
    verbose: bool = True,
):
    """Один короткий запрос к локальной LLM-режиссёру для смыслового подбора голосов по тегам и описаниям."""
    if not target_spks:
        return {}, {}
    try:
        from src.llm_dialog_tagger import LLMClient
        client = LLMClient()
        if not client.available():
            return {}, {}
    except Exception:
        return {}, {}

    lines_map = {}
    for e in script:
        if e.get("type") == "dialogue":
            s = e.get("speaker") or "Персонаж"
            if s not in lines_map and e.get("text"):
                lines_map[s] = str(e["text"]).strip()[:100]

    char_lines = []
    for spk in target_spks[:15]:
        g = genders[spk].most_common(1)[0][0]
        tr = ", ".join(char_traits.get(spk, [])[:5]) or "нет"
        ln = lines_map.get(spk, "")
        char_lines.append(f"- {spk} ({'м' if g == 'male' else 'ж'}) | теги: {tr}" + (f" | реплика: «{ln}»" if ln else ""))

    voice_lines = []
    allowed_by_gender = {}
    for g in ("male", "female"):
        cands = [v for v in pools.get(g, []) if v not in taken_voices][:24]
        allowed_by_gender[g] = set(cands)
        for v in cands:
            info = config.VOICE_CATALOG[v]
            vtags = ", ".join(voice_tags_map.get(v, [])) or "-"
            vdesc = str(info.get("desc") or "").strip()[:90]
            voice_lines.append(f"- {v} ({'м' if g == 'male' else 'ж'}) | {info['name']} | теги: {vtags} | {vdesc}")
    if not voice_lines:
        return {}, {}

    system = (
        "Ты режиссёр кастинга аудиокниги (схема v3). Подбери каждому персонажу голос подходящего пола: "
        "(1) полярность (светлый/нейтральный/тёмный) - ЗАПРЕЩЕНО отдавать светлый голос тёмному злодею и наоборот; "
        "(2) комизм (без комедии/комизм допустим/только комедия) - только комедия нельзя на трагическую роль; "
        "(3) жанровый режим (реализм/сказка / гротеск/монстр / нелюдь/синтетика / эфир); "
        "(4) основной (1-й) и запасной архетипы, возраст (±1 ступень), регистр и яркость. "
        "Не повторяй один голос у разных главных персонажей. "
        "Верни строго JSON: {\"cast\": {\"Имя\": {\"voice\": \"id_голоса\", \"reason\": \"до 6 слов\"}}}."
    )
    user = "Персонажи:\n" + "\n".join(char_lines) + "\n\nДоступные голоса:\n" + "\n".join(voice_lines)
    try:
        data = client.chat_json(system, user, max_tokens=900, thinking=False)
    except Exception:
        return {}, {}
    raw_cast = data.get("cast") if isinstance(data, dict) else None
    if not isinstance(raw_cast, dict):
        return {}, {}

    picks, reasons = {}, {}
    used = set(taken_voices)
    for spk in target_spks[:15]:
        entry = raw_cast.get(spk)
        if not isinstance(entry, dict):
            continue
        vid = str(entry.get("voice") or "").strip()
        g = genders[spk].most_common(1)[0][0]
        if vid and vid in allowed_by_gender.get(g, set()) and vid not in used:
            picks[spk] = vid
            reasons[spk] = str(entry.get("reason") or "по образу").strip()[:80]
            used.add(vid)
    if verbose and picks:
        print(f"  [Режиссёр LLM] Подобрано голосов по тегам/описаниям: {len(picks)}", flush=True)
    return picks, reasons



# --- Канонические голоса по умолчанию для выбранной вселенной ---
# Ключ верхнего уровня = id вселенной из universes/ (например "warhammer40k").
# Ангрон (wh40k_angron) намеренно не закреплён - добавим после утверждения голоса.
UNIVERSE_CANONICAL_VOICES: Dict[str, Dict[str, List[str]]] = {
    "warhammer40k": {
        "wh40k_emperor": [
            "император", "император человечества", "повелитель человечества",
            "бог-император", "бог император", "владыка человечества",
        ],
        "wh40k_malcador": [
            "малкадор", "сигиллит", "малкадор сигиллит", "малкадор-сигиллит",
            "регент терры", "первый лорд терры",
        ],
        "wh40k_lion": [
            "лев эль'джонсон", "лев эль джонсон", "лев эльджонсон",
            "лион эль'джонсон", "лион эль джонсон", "эль'джонсон", "эль джонсон", "лев",
        ],
        "wh40k_fulgrim": ["фулгрим", "феникиец", "примарх фулгрим"],
        "wh40k_perturabo": ["пертурабо", "повелитель железа", "примарх пертурабо"],
        "wh40k_khan": [
            "джагатай хан", "джагатай-хан", "джагатай", "ягатай хан", "ягатай",
            "великий хан", "каган", "примарх джагатай",
        ],
        "wh40k_russ": [
            "леман русс", "леман рус", "русс", "волчий король",
            "палач императора", "примарх русс", "примарх леман русс",
        ],
        "wh40k_dorn": [
            "рогал дорн", "дорн", "преторианец терры", "примарх дорн", "примарх рогал дорн",
        ],
        "wh40k_curze": [
            "конрад керз", "керз", "ночной призрак", "примарх керз",
        ],
        "wh40k_sanguinius": [
            "сангвиний", "великий ангел", "крылатый примарх", "примарх сангвиний",
        ],
        "wh40k_ferrus": [
            "феррус манус", "феррус", "железнорукий", "горгон", "примарх феррус",
        ],
        "wh40k_guilliman": [
            "робут жиллиман", "робуте жиллиман", "жиллиман", "жилиман",
            "гиллиман", "робут гиллиман", "владыка ультрамара", "примарх жиллиман",
        ],
        "wh40k_mortarion": [
            "мортарион", "бледный король", "повелитель смерти", "примарх мортарион",
        ],
        "wh40k_magnus": [
            "магнус красный", "магнус", "алый король", "магнус рыжий",
            "повелитель просперо", "примарх магнус",
        ],
        "wh40k_horus": [
            "хорус луперкаль", "хорус", "гор луперкаль", "гор", "луперкаль",
            "воитель хорус", "воитель гор", "примарх хорус", "примарх гор",
        ],
        "wh40k_lorgar": [
            "лоргар аврелиан", "лоргар", "аврелиан", "уризен", "примарх лоргар",
        ],
        "wh40k_vulkan": [
            "вулкан", "владыка драконов", "примарх вулкан",
        ],
        "wh40k_corax": [
            "корвус коракс", "коракс", "повелитель воронов", "примарх коракс",
        ],
        "wh40k_alpharius": [
            "альфарий", "омегон", "альфарий омегон", "альфарий / омегон",
            "альфарий-омегон", "примарх альфарий",
        ],
    }
}

_CANON_LEAD_TITLES = ("примарх", "лорд", "владыка", "магистр", "отец", "воитель", "брат")
_CANON_NON_SELF_PREFIXES = (
    "сын", "сыны", "воин", "жрец", "слуга", "капитан", "сержант", "офицер",
    "легионер", "десантник", "гвардеец", "страж", "гонец", "посланник",
    "чемпион", "ветеран", "командир", "магистр ордена", "апотекарий", "капеллан",
)


def _norm_canon_name(text: str) -> str:
    s = (text or "").lower().replace("ё", "е")
    s = re.sub(r"\([^)]*\)", " ", s)
    s = s.replace("’", "'").replace("`", "'").replace("«", " ").replace("»", " ")
    s = re.sub(r"[^a-zа-я0-9'\s/-]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def match_universe_voice(
    speaker: str,
    universe: str,
    excluded: Optional[set] = None,
    disabled_subgroups: Optional[set] = None,
    narrator_voice: str = "",
) -> Optional[str]:
    """Возвращает каноничный voice_id для персонажа в выбранной вселенной, если голос доступен."""
    table = UNIVERSE_CANONICAL_VOICES.get((universe or "").strip())
    if not table or not speaker:
        return None
    norm = _norm_canon_name(speaker)
    if not norm:
        return None
    # Защита от ролей вида "сын Хоруса", "воин Льва", "жрец Императора"
    for bad in _CANON_NON_SELF_PREFIXES:
        if norm == bad or norm.startswith(bad + " "):
            return None

    # Снимаем ведущие титулы вроде "примарх Магнус" -> "магнус"
    stripped = norm
    for tit in _CANON_LEAD_TITLES:
        if stripped.startswith(tit + " "):
            stripped = stripped[len(tit) + 1:].strip()

    excl = excluded or set()
    dis_sg = disabled_subgroups or set()

    def _usable(vid: str) -> bool:
        info = config.VOICE_CATALOG.get(vid)
        if not info or vid in excl or vid == narrator_voice:
            return False
        if info.get("subgroup") in dis_sg:
            return False
        return True

    # 1. Точное совпадение с нормализованным именем или именем без титула
    for vid, aliases in table.items():
        if not _usable(vid):
            continue
        for al in aliases:
            na = _norm_canon_name(al)
            if norm == na or stripped == na:
                return vid

    # 2. Составное имя (например "Магнус Красный, повелитель Просперо"): ищем точное вхождение многословного алиаса
    for vid, aliases in table.items():
        if not _usable(vid):
            continue
        for al in aliases:
            na = _norm_canon_name(al)
            if " " in na and (norm.startswith(na + " ") or stripped.startswith(na + " ")):
                return vid
    return None


def apply_universe_canonical_voices(
    script: List[Dict],
    universe: str,
    characters: Optional[List[Dict]] = None,
    narrator_voice: str = "",
    excluded_voices: Optional[List[str]] = None,
    disabled_subgroups: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Применяет канонические голоса вселенной к уже разобранному сценарию. Возвращает {имя: voice_id}."""
    if not script or (universe or "").strip() not in UNIVERSE_CANONICAL_VOICES:
        return {}
    excl = set(excluded_voices or [])
    dis_sg = set(disabled_subgroups or [])
    applied: Dict[str, str] = {}
    seen_speakers = []
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or ""
            if spk and spk not in seen_speakers:
                seen_speakers.append(spk)
    for spk in seen_speakers:
        vid = match_universe_voice(spk, universe, excluded=excl, disabled_subgroups=dis_sg, narrator_voice=narrator_voice)
        if vid:
            applied[spk] = vid
    if not applied:
        return {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or ""
            if spk in applied:
                e["voice"] = applied[spk]
                e["cast_reason"] = f"канон вселенной ({universe})"
    if characters:
        for c in characters:
            nm = c.get("name") or ""
            if nm in applied:
                c["voice"] = applied[nm]
                c["cast_reason"] = f"канон вселенной ({universe})"
    return applied


def cast_voices(
    script: List[Dict],
    narrator_voice: str,
    excluded_voices: Optional[List[str]] = None,
    verbose: bool = True,
    fixed: Optional[Dict[str, str]] = None,
    char_roles: Optional[Dict[str, str]] = None,
    disabled_subgroups: Optional[List[str]] = None,
    prefer_qwen: bool = False,
    char_traits: Optional[Dict[str, List[str]]] = None,
    use_llm_director: bool = False,
    roster: Optional[Dict] = None,
    universe: str = "",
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
    v_tags = config.all_voice_tags()
    try:
        from src import voices as _v3_mod
        v3_map = _v3_mod.load_all_voices_v3()
    except Exception:
        v3_map = {}
    traits_map: Dict[str, List[str]] = {
        k: config.normalize_tags(v) for k, v in (char_traits or {}).items()
    }
    cast_reasons: Dict[str, str] = {}
    roles_map: Dict[str, str] = {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or "Персонаж"
            if spk not in roles_map:
                roles_map[spk] = (char_roles or {}).get(spk) or e.get("role") or "human"
    canon_table = UNIVERSE_CANONICAL_VOICES.get((universe or "").strip()) or {}
    canon_reserved = set(canon_table.keys()) if canon_table else set()
    pool_excluded = excluded | canon_reserved
    # В режиме Qwen/ESpeech безэмоциональные Silero/СНГ исключаются из автокастинга, пока есть живые голоса
    eff_disabled_sg = (disabled_sg | {"silero", "silero_cis"}) if prefer_qwen else disabled_sg
    pools = {}
    for g in ("male", "female", "neutral"):
        hp = _role_voice_pool("human", g, narrator_voice, pool_excluded, eff_disabled_sg, v_roles, prefer_qwen=prefer_qwen)
        if not hp and prefer_qwen:
            hp = _role_voice_pool("human", g, narrator_voice, pool_excluded, disabled_sg, v_roles, prefer_qwen=prefer_qwen)
        pools[g] = hp or voice_pool(
            g, narrator_voice, list(pool_excluded),
            disabled_subgroups=eff_disabled_sg if prefer_qwen else disabled_sg,
            prefer_qwen=prefer_qwen,
        )
    # Главные герои этой книги: их голос не делим ни с кем, даже если так записано в серии
    top = {s for s, _n in counts.most_common(3)}
    holder: Dict[str, str] = {}
    co = _talks_with(script)

    def clash(spk: str, v: str) -> int:
        """Сколько раз spk говорит рядом с теми, у кого уже голос v."""
        return sum(n for o, n in co.get(spk, {}).items() if mapping.get(o) == v)
    # Канонические персонажи выбранной вселенной (Император, Малкадор, 17 примархов для WH40k)
    if canon_table:
        for spk, _n in counts.most_common():
            if spk in mapping:
                continue
            cv = match_universe_voice(spk, universe, excluded=excluded, disabled_subgroups=disabled_sg, narrator_voice=narrator_voice)
            if cv and holder.get(cv) not in top and not clash(spk, cv):
                mapping[spk] = cv
                kept.append(spk)
                holder.setdefault(cv, spk)
                cast_reasons[spk] = f"канон вселенной ({universe})"

    for spk, _n in counts.most_common():
        if spk in mapping:
            continue
        g = genders[spk].most_common(1)[0][0]
        v = fixed.get(spk)
        # Голос серии оставляем, если он включён, не в отключённой/Silero-группе (при Qwen) и не у рассказчика
        if v and v in config.VOICE_CATALOG and v not in excluded and v not in reserved \
                and config.VOICE_CATALOG[v].get("subgroup") not in eff_disabled_sg \
                and config.VOICE_CATALOG[v]["gender"] == g and holder.get(v) not in top and not clash(spk, v):
            mapping[spk] = v
            kept.append(spk)
            holder.setdefault(v, spk)

    # В v3 вместо пакетного перехвата всех ролей используется пошаговый Top-3 тайбрейкер (_llm_stepwise_tiebreak)
    # внутри _pick_by_tags для спорных главных героев (при разрыве Top-1/Top-2 < 6 баллов).
    llm_picks, llm_reasons = {}, {}

    def _pick_by_tags(cands: List[str], spk_name: str):
        wanted = traits_map.get(spk_name) or []
        if not wanted or not cands:
            return cands[0], ""
        n_lines = counts.get(spk_name, 0)
        imp = "main" if n_lines >= 10 else ("episodic" if n_lines <= 2 else "secondary")
        _allow_atyp = bool(set(wanted) & {"лёгкий", "ребёнок", "подросток", "высокий", "гнусавый"})
        def _rank(idx_v):
            idx, v = idx_v
            tier_val = _tier(v, prefer_qwen=prefer_qwen, allow_atypical=_allow_atyp)
            sc = _voice_tag_score(v, wanted, v_tags, char_importance=imp, v3_map=v3_map)
            return (tier_val, -sc, idx)
        ranked = sorted(enumerate(cands), key=_rank)
        _best_i, best_v = ranked[0]
        sc = _voice_tag_score(best_v, wanted, v_tags, char_importance=imp, v3_map=v3_map)
        # Пошаговый Top-3 LLM-тайбрейкер для главных героев при разрыве Top-1/Top-2 < 6 баллов
        if use_llm_director and imp == "main" and len(ranked) >= 2:
            sc2 = _voice_tag_score(ranked[1][1], wanted, v_tags, char_importance=imp, v3_map=v3_map)
            if abs(sc - sc2) < 6.0:
                g_spk = genders[spk_name].most_common(1)[0][0] if spk_name in genders else "male"
                ln_spk = next((str(e.get("text") or "") for e in script if e.get("type") == "dialogue" and e.get("speaker") == spk_name), "")
                t_vid, t_rsn = _llm_stepwise_tiebreak(spk_name, g_spk, wanted, [x[1] for x in ranked[:3]], ln_spk, v3_map)
                if t_vid and t_vid in cands:
                    return t_vid, ("режиссёр (Top-3): " + t_rsn)
        if sc > 0:
            vset = set(v_tags.get(best_v, []))
            matched = [t for t in wanted if t in vset]
            reason = ("теги: " + ", ".join(matched)) if matched else "описание голоса"
            return best_v, reason
        return cands[0], ""

    for spk, _n in counts.most_common():
        if spk in mapping:
            continue
        g = genders[spk].most_common(1)[0][0]
        g = g if g in pools else "male"
        pool = pools[g]
        in_book = set(mapping.values())
        role = roles_map.get(spk, "human")
        if spk in llm_picks and llm_picks[spk] not in in_book and not clash(spk, llm_picks[spk]):
            mapping[spk] = llm_picks[spk]
            cast_reasons[spk] = "режиссёр: " + llm_reasons.get(spk, "по образу")
            continue
        chosen = None
        if role != "human":
            spec_pool = _role_voice_pool(role, g, narrator_voice, pool_excluded, eff_disabled_sg, v_roles, prefer_qwen=prefer_qwen)
            if not spec_pool and prefer_qwen:
                spec_pool = _role_voice_pool(role, g, narrator_voice, pool_excluded, disabled_sg, v_roles, prefer_qwen=prefer_qwen)
            spec_free = [v for v in spec_pool if v not in series_taken and v not in in_book] or [v for v in spec_pool if v not in in_book]
            if spec_free:
                chosen, rsn = _pick_by_tags(spec_free, spk)
                if rsn:
                    cast_reasons[spk] = rsn
        if chosen:
            mapping[spk] = chosen
            continue
        # Сначала голоса, не занятые ни серией, ни этой книгой; потом не занятые книгой
        free = [v for v in pool if v not in series_taken and v not in in_book] or [v for v in pool if v not in in_book]
        if free:
            best_v, rsn = _pick_by_tags(free, spk)
            mapping[spk] = best_v
            if rsn:
                cast_reasons[spk] = rsn
        else:
            # Голосов не хватило: повторяем голос самого незаметного персонажа книги,
            # чтобы эпизодический герой не заговорил голосом главного
            weight = {v: 0 for v in pool}
            for other, v in mapping.items():
                if v in weight:
                    weight[v] = max(weight[v], counts[other])
            # и только среди тех, с кем он не разговаривает (собеседники всегда звучат по-разному)
            mapping[spk] = min(pool, key=lambda v: (clash(spk, v), weight[v], pool.index(v)))

    # Пост-оптимизация v3: парные перестановки среди нефиксированных персонажей с тегами
    if len(mapping) >= 2 and traits_map:
        _sc_cache: Dict[str, Dict[str, float]] = {}
        _all_assigned_v = list(set(mapping.values()))
        for _s in mapping:
            _w = traits_map.get(_s) or []
            if not _w:
                continue
            _nl = counts.get(_s, 0)
            _im = "main" if _nl >= 10 else ("episodic" if _nl <= 2 else "secondary")
            _sc_cache[_s] = {
                _v: _voice_tag_score(_v, _w, v_tags, char_importance=_im, v3_map=v3_map)
                for _v in _all_assigned_v
            }
        _co_sets = {k: set(v.keys()) for k, v in co.items()}
        _improve_by_swaps(mapping, _sc_cache, _co_sets, set(kept), max_rounds=3)

    thought_to_narrator = getattr(config, "THOUGHT_VOICE", "character") == "narrator"
    for e in script:
        if e.get("type") == "dialogue":
            spk_name = e.get("speaker") or "Персонаж"
            e["voice"] = mapping.get(spk_name, e.get("voice"))
            e["role"] = roles_map.get(spk_name, "human")
            if traits_map.get(spk_name):
                e["traits"] = list(traits_map[spk_name])
            if cast_reasons.get(spk_name):
                e["cast_reason"] = cast_reasons[spk_name]
            if thought_to_narrator and e.get("is_thought"):
                e["voice"] = narrator_voice
        else:
            e["voice"] = narrator_voice

    if roster:
        for spk_name, rinfo in roster.items():
            if isinstance(rinfo, dict):
                if traits_map.get(spk_name):
                    rinfo["traits"] = list(traits_map[spk_name])
                if cast_reasons.get(spk_name):
                    rinfo["cast_reason"] = cast_reasons[spk_name]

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
            cmark = f" ({cast_reasons[spk]})" if cast_reasons.get(spk) else ""
            print(f"    {spk} ({counts[spk]} репл.) -> {info.get('name', vid)} [{vid}, {info.get('pitch', '')}]{rmark}{cmark}{mark}", flush=True)
        for g in ("male", "female"):
            n = sum(1 for s in counts if genders[s].most_common(1)[0][0] == g)
            if n > len(pools[g]):
                print(f"  ВНИМАНИЕ: {g}-персонажей {n}, а голосов {len(pools[g])}: часть голосов повторяется", flush=True)
    return mapping
