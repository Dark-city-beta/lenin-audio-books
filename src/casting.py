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


_AURA_SET = frozenset(config.VOICE_POLARITY_TAGS)
_MODE_SET = frozenset(config.VOICE_MODE_TAGS)
_REGISTER_SET = frozenset(config.VOICE_REGISTER_TAGS)
_ARCHETYPE_SET = frozenset(config.VOICE_ARCHETYPE_TAGS)
_AGE_LIST = list(config.VOICE_AGE_TAGS)
_AGE_IDX = {a: i for i, a in enumerate(_AGE_LIST)}
_MASS_SET = frozenset(config.VOICE_MASS_TAGS)
_BRIGHT_SET = frozenset(config.VOICE_BRIGHTNESS_TAGS)
_FEAT_SET = frozenset(config.VOICE_FEATURE_TAGS)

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
_LIGHT_SIGNALS = frozenset({"светлый", "добрый"})
_DARK_SIGNALS = frozenset({"тёмный", "злодей-интеллектуал", "громила / хищник", "безумец / фанатик"})
_COMIC_SIGNALS = frozenset({"комичный"})
_SERIOUS_SIGNALS = frozenset({"властитель", "злодей-интеллектуал", "воин / силовик", "безумец / фанатик"})


def _voice_tag_score(
    vid: str,
    wanted_traits: List[str],
    voice_tags_map: Dict[str, List[str]],
    char_importance: str = "secondary",
) -> float:
    """100-балльный v2-скоринг: режим, регистр, основной/запасной архетип, возраст ±1, аура, масса, F0, яркость."""
    if not wanted_traits:
        return 0.0
    wanted_list = [str(tr or "").strip().lower() for tr in wanted_traits if str(tr or "").strip()]
    wanted_set = set(wanted_list)
    vlist = [str(x or "").strip().lower() for x in voice_tags_map.get(vid, [])]
    vset = set(vlist)
    info = config.VOICE_CATALOG.get(vid, {})
    score = 0.0

    # 1. Жанровый режим
    c_modes = wanted_set & _MODE_SET
    v_modes = vset & _MODE_SET
    if c_modes:
        if c_modes & v_modes:
            score += 10.0
        elif "реализм" in c_modes and v_modes and "реализм" not in v_modes:
            score -= 40.0
    elif v_modes and "реализм" not in v_modes:
        score -= 15.0

    # 2. Социальный регистр (25 прямое, 12 смежное)
    c_regs = wanted_set & _REGISTER_SET
    v_regs = vset & _REGISTER_SET
    if c_regs and v_regs:
        if c_regs & v_regs:
            score += 25.0
        elif any(vr in _ADJACENT_REGISTERS.get(cr, set()) for cr in c_regs for vr in v_regs):
            score += 12.0

    # 3. Архетипы: 1-й = основной (+25), запасные (+15 / +10), та же группа (+6)
    c_arch = [t for t in wanted_list if t in _ARCHETYPE_SET]
    v_arch = [t for t in vlist if t in _ARCHETYPE_SET]
    if c_arch and v_arch:
        c_main = c_arch[0]
        v_main = v_arch[0]
        if c_main == v_main:
            score += 25.0
        elif c_main in v_arch[1:]:
            score += 15.0
        elif set(c_arch[1:]) & set(v_arch):
            score += 10.0
        elif {_ARCH_GROUP.get(x) for x in c_arch} & {_ARCH_GROUP.get(x) for x in v_arch}:
            score += 6.0

    # 4. Возраст (6 ступеней: 0 -> +20, ±1 -> +10, ±2 -> -5, >=3 -> -30)
    c_ages = [_AGE_IDX[t] for t in wanted_list if t in _AGE_IDX]
    v_ages = [_AGE_IDX[t] for t in vlist if t in _AGE_IDX]
    if c_ages and v_ages:
        dist = min(abs(ca - va) for ca in c_ages for va in v_ages)
        if dist == 0:
            score += 20.0
        elif dist == 1:
            score += 10.0
        elif dist == 2:
            score -= 5.0
        else:
            score -= 30.0

    # 5. Аура / полярность (жёсткая защита светлый <-> тёмный = -35, комичный на драме = -25)
    char_light = bool(wanted_set & _LIGHT_SIGNALS)
    char_dark = bool(wanted_set & _DARK_SIGNALS)
    voice_light = bool(vset & _LIGHT_SIGNALS)
    voice_dark = bool(vset & _DARK_SIGNALS)
    c_aura = wanted_set & _AURA_SET
    v_aura = vset & _AURA_SET
    if c_aura and v_aura and (c_aura & v_aura):
        score += 10.0
    elif "светлый" in c_aura and "добрый" in vset:
        score += 8.0
    if char_dark and not char_light and voice_light and not voice_dark:
        score -= 35.0
    elif char_light and not char_dark and voice_dark and not voice_light:
        score -= 35.0
    char_comic = bool(wanted_set & _COMIC_SIGNALS)
    char_serious = bool(wanted_set & _SERIOUS_SIGNALS)
    if (char_dark or char_serious) and not char_comic and ("комичный" in v_aura):
        score -= 25.0

    # 6. Масса голоса (+8 совпадение, -12 конфликт лёгкий <-> тяжёлый)
    c_mass = wanted_set & _MASS_SET
    v_mass = vset & _MASS_SET
    if c_mass and v_mass:
        if c_mass & v_mass:
            score += 8.0
        elif ("лёгкий" in c_mass and "тяжёлый" in v_mass) or ("тяжёлый" in c_mass and "лёгкий" in v_mass):
            score -= 12.0

    # 7. Особенности (до +10) и авто-высота по F0
    c_feat = wanted_set & _FEAT_SET
    v_feat = vset & _FEAT_SET
    if c_feat and v_feat:
        score += min(10.0, 4.0 * len(c_feat & v_feat))
    p_band = config.pitch_band(info.get("gender", "male"), int(info.get("f0") or 0)) if info else "средний"
    if "тяжёлый" in c_mass or "низкий" in wanted_set:
        score += 4.0 if p_band == "низкий" else (-4.0 if p_band == "высокий" else 0.0)
    elif "лёгкий" in c_mass or "писклявый" in c_feat or "высокий" in wanted_set:
        score += 4.0 if p_band == "высокий" else (-4.0 if p_band == "низкий" else 0.0)

    # 8. Яркость по значимости персонажа
    v_br = vset & _BRIGHT_SET
    if char_importance == "main":
        if "особый" in v_br:
            score += 6.0
        elif "характерный" in v_br:
            score += 4.0
    elif char_importance == "episodic":
        if "фоновый" in v_br:
            score += 6.0
        elif "характерный" in v_br:
            score += 1.0
        elif "особый" in v_br:
            score -= 4.0
    return score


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
        "Ты режиссёр кастинга аудиокниги (схема v2). Подбери каждому персонажу голос ТОГО ЖЕ ПОЛА по 6 осям: "
        "(1) аура (светлый/нейтральный/тёмный/комичный) - ЗАПРЕЩЕНО отдавать светлый голос тёмному злодею, "
        "тёмный - светлому герою/мудрецу, комичный - трагической роли; "
        "(2) жанровый режим (реализм/гротеск/монстр/синтетика); "
        "(3) социальный регистр (народный/уличный/деловой/интеллигентный/аристократичный/официозный/архаичный); "
        "(4) основной (1-й) и запасные архетипы; "
        "(5) возраст (±1 ступень) и масса (лёгкий/тяжёлый); "
        "(6) яркость (особый/характерный - главным, фоновый - эпизодам). "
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

    llm_picks, llm_reasons = {}, {}
    if use_llm_director:
        unmapped_human = [s for s, _n in counts.most_common() if s not in mapping and roles_map.get(s, "human") == "human"]
        llm_picks, llm_reasons = _llm_director_cast(
            unmapped_human, genders, traits_map, pools, script, v_tags,
            taken_voices=set(mapping.values()) | series_taken, verbose=verbose,
        )

    def _pick_by_tags(cands: List[str], spk_name: str):
        wanted = traits_map.get(spk_name) or []
        if not wanted or not cands:
            return cands[0], ""
        n_lines = counts.get(spk_name, 0)
        imp = "main" if n_lines >= 10 else ("episodic" if n_lines <= 2 else "secondary")
        def _rank(idx_v):
            idx, v = idx_v
            tier_val = _tier(v, prefer_qwen=prefer_qwen)
            sc = _voice_tag_score(v, wanted, v_tags, char_importance=imp)
            return (tier_val, -sc, idx)
        _best_i, best_v = min(enumerate(cands), key=_rank)
        sc = _voice_tag_score(best_v, wanted, v_tags, char_importance=imp)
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
            spec_pool = _role_voice_pool(role, g, narrator_voice, excluded, disabled_sg, v_roles, prefer_qwen=prefer_qwen)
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
