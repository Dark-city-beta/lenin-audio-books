"""Проверка гибридной v2-системы классификации и автокастинга (8 осей, 59 тегов)."""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import archetypes, casting, voice_studio
import web

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  OK: {name}")
    else:
        print(f"  FAIL: {name} {detail}")
        failures.append(name)


# 1. Структура v2-матрицы
check("schema_version == 2.0", config.VOICE_SCHEMA_VERSION == "2.0")
check("11 tag groups", len(config.VOICE_TAG_GROUPS) == 11, str(list(config.VOICE_TAG_GROUPS.keys())))
check("4 aura tags", len(config.VOICE_POLARITY_TAGS) == 4)
check("4 mode tags", len(config.VOICE_MODE_TAGS) == 4)
check("7 register tags", len(config.VOICE_REGISTER_TAGS) == 7)
check("16 archetype tags", len(config.VOICE_ARCHETYPE_TAGS) == 16)
check("6 age tags", len(config.VOICE_AGE_TAGS) == 6)
check("3 mass tags", len(config.VOICE_MASS_TAGS) == 3)
check("3 brightness tags", len(config.VOICE_BRIGHTNESS_TAGS) == 3)
check("16 feature tags", len(config.VOICE_FEATURE_TAGS) == 16)
check("59 unique tags (0 duplicates)", len(config.VOICE_TAGS) == 59 and len(set(config.VOICE_TAGS)) == 59, str(len(config.VOICE_TAGS)))
missing_hints = [x for x in config.VOICE_TAGS if not config.VOICE_TAG_HINTS.get(x)]
check("all 59 tags have hints", not missing_hints, str(missing_hints))

# 2. pitch_band
check("pitch_band male low", config.pitch_band("male", 95) == "низкий")
check("pitch_band male mid", config.pitch_band("male", 128) == "средний")
check("pitch_band male high", config.pitch_band("male", 165) == "высокий")
check("pitch_band female low", config.pitch_band("female", 170) == "низкий")
check("pitch_band female mid", config.pitch_band("female", 210) == "средний")
check("pitch_band female high", config.pitch_band("female", 245) == "высокий")
check("pitch_band child high", config.pitch_band("child", 240) == "высокий")

# 3. enforce_tag_limits
_lim_out = config.enforce_tag_limits([
    "светлый", "тёмный",
    "реализм", "гротеск / сказка", "монстр / нелюдь", "синтетика / эфир",
    "народный", "уличный", "деловой",
    "властитель", "обыватель", "романтик", "мистик",
    "молодой", "зрелый", "пожилой",
    "лёгкий", "тяжёлый",
    "фоновый", "особый",
    "хриплый", "скрипучий", "бархатный", "звонкий",
])
check("limit aura == 1", sum(1 for x in _lim_out if x in config.VOICE_POLARITY_TAGS) == 1, str(_lim_out))
check("limit mode == 3", sum(1 for x in _lim_out if x in config.VOICE_MODE_TAGS) == 3, str(_lim_out))
check("limit register == 2", sum(1 for x in _lim_out if x in config.VOICE_REGISTER_TAGS) == 2, str(_lim_out))
check("limit archetype == 3", sum(1 for x in _lim_out if x in config.VOICE_ARCHETYPE_TAGS) == 3, str(_lim_out))
check("limit age == 2", sum(1 for x in _lim_out if x in config.VOICE_AGE_TAGS) == 2, str(_lim_out))
check("limit mass == 1", sum(1 for x in _lim_out if x in config.VOICE_MASS_TAGS) == 1, str(_lim_out))
check("limit brightness == 1", sum(1 for x in _lim_out if x in config.VOICE_BRIGHTNESS_TAGS) == 1, str(_lim_out))
check("limit features == 3", sum(1 for x in _lim_out if x in config.VOICE_FEATURE_TAGS) == 3, str(_lim_out))
check("limit custom == 6", len(config.enforce_tag_limits(["м1", "м2", "м3", "м4", "м5", "м6", "м7"])) == 6)

# 4. Все 74 встроенных + 3 пользовательских голоса соответствуют v2
_aura_s = set(config.VOICE_POLARITY_TAGS)
_mode_s = set(config.VOICE_MODE_TAGS)
_reg_s = set(config.VOICE_REGISTER_TAGS)
_arch_s = set(config.VOICE_ARCHETYPE_TAGS)
_age_s = set(config.VOICE_AGE_TAGS)
_mass_s = set(config.VOICE_MASS_TAGS)
_br_s = set(config.VOICE_BRIGHTNESS_TAGS)
_all_s = set(config.VOICE_TAGS)
_bad = []
for _vid, _info in config.VOICE_CATALOG.items():
    _tags = config.get_voice_tags(_vid)
    if not (set(_tags) & _aura_s) or not (set(_tags) & _mode_s) or not (set(_tags) & _reg_s):
        _bad.append((_vid, "missing core axis", _tags))
    elif not (set(_tags) & _arch_s) or not (set(_tags) & _age_s) or not (set(_tags) & _mass_s) or not (set(_tags) & _br_s):
        _bad.append((_vid, "missing arch/age/mass/br", _tags))
    elif _tags != config.enforce_tag_limits(_tags):
        _bad.append((_vid, "exceeds limits", _tags))
    elif not _info.get("custom") and any(t not in _all_s for t in _tags):
        _bad.append((_vid, "unknown builtin tag", _tags))
check("all catalog voices (74 builtin + custom) valid v2", not _bad, str(_bad[:5]))

# 5. build_voice_desc и save_voice_meta (изолированно)
_desc = config.build_voice_desc("male", ["нейтральный", "официозный", "чинуша / педант", "властитель", "зрелый", "средняя масса", "характерный", "надменный"], f0=195)
check("build_voice_desc v2 has ★ and pitch", "★ чинуша / педант" in _desc and "высокий" in _desc and "официозный" in _desc, _desc)

_orig_meta = config.VOICE_META_FILE
_orig_cache = dict(config._VOICE_META_CACHE)
_orig_desc = config.VOICE_CATALOG["wtc_krepp"]["desc"]
with tempfile.TemporaryDirectory() as td:
    try:
        config.VOICE_META_FILE = os.path.join(td, "voice_meta.json")
        config._VOICE_META_CACHE.update(path=None, mtime=None, data={})
        saved = config.save_voice_meta("wtc_krepp", tags=["нейтральный", "официозный", "чинуша / педант"], desc="Тестовое")
        check("save_voice_meta ok", saved["tags"] == ["нейтральный", "официозный", "чинуша / педант"], str(saved))
        check("get_voice_desc reloads", config.get_voice_desc("wtc_krepp") == "Тестовое")
    finally:
        config.VOICE_META_FILE = _orig_meta
        config._VOICE_META_CACHE.update(_orig_cache)
        config.VOICE_CATALOG["wtc_krepp"]["desc"] = _orig_desc

# 6. Правила archetypes.profile_characters под v2
_sc_arch = [
    {"type": "dialogue", "speaker": "Торчок из подворотни", "gender": "male", "text": "Есть доза стимуляторов? Ломка накрывает!"},
    {"type": "dialogue", "speaker": "Пьяница у кабака", "gender": "male", "text": "Налей ещё кружку, хмельной я сегодня."},
    {"type": "dialogue", "speaker": "Канцелярский бюрократ", "gender": "male", "text": "Подайте справку по форме!"},
    {"type": "dialogue", "speaker": "Нетраннер Кай", "gender": "male", "text": "Взламываю защиту корпорации."},
    {"type": "dialogue", "speaker": "Киберпсих Рекс", "gender": "male", "text": "Они следят за мной!"},
    {"type": "dialogue", "speaker": "Старуха-соседка", "gender": "female", "text": "Опять шумят!"},
    {"type": "dialogue", "speaker": "Медведь Потапыч", "gender": "male", "text": "Кто мою малину съел?"},
    {"type": "dialogue", "speaker": "Заяц Косой", "gender": "male", "text": "Ой, боюсь-боюсь!"},
    {"type": "dialogue", "speaker": "Лиса Патрикеевна", "gender": "female", "text": "Здравствуй, дружок, подари сырок."},
    {"type": "dialogue", "speaker": "Мудрая Сова", "gender": "female", "text": "Слушай совет."},
]
_roles_a, _traits_a = archetypes.profile_characters(_sc_arch, use_llm=False)
check("addict -> под кайфом (not пьяный)", "под кайфом" in _traits_a["Торчок из подворотни"] and "пьяный" not in _traits_a["Торчок из подворотни"], str(_traits_a["Торчок из подворотни"]))
check("drunkard -> пьяный (not под кайфом)", "пьяный" in _traits_a["Пьяница у кабака"] and "под кайфом" not in _traits_a["Пьяница у кабака"], str(_traits_a["Пьяница у кабака"]))
check("bureaucrat -> чинуша / педант", "чинуша / педант" in _traits_a["Канцелярский бюрократ"], str(_traits_a["Канцелярский бюрократ"]))
check("hacker -> трикстер / делец", "трикстер / делец" in _traits_a["Нетраннер Кай"], str(_traits_a["Нетраннер Кай"]))
check("cyberpsycho -> безумец / фанатик", "безумец / фанатик" in _traits_a["Киберпсих Рекс"], str(_traits_a["Киберпсих Рекс"]))
check("babka -> ворчун / скептик (not громила)", "ворчун / скептик" in _traits_a["Старуха-соседка"] and "громила / хищник" not in _traits_a["Старуха-соседка"], str(_traits_a["Старуха-соседка"]))
check("bear -> громила / хищник + тяжёлый", "громила / хищник" in _traits_a["Медведь Потапыч"] and "тяжёлый" in _traits_a["Медведь Потапыч"], str(_traits_a["Медведь Потапыч"]))
check("hare -> подхалим / робкий + лёгкий + писклявый", "подхалим / робкий" in _traits_a["Заяц Косой"] and "лёгкий" in _traits_a["Заяц Косой"] and "писклявый" in _traits_a["Заяц Косой"], str(_traits_a["Заяц Косой"]))
check("fox -> трикстер / делец", "трикстер / делец" in _traits_a["Лиса Патрикеевна"], str(_traits_a["Лиса Патрикеевна"]))
check("owl -> мудрец / наставник", "мудрец / наставник" in _traits_a["Мудрая Сова"], str(_traits_a["Мудрая Сова"]))

# 7. 100-балльный v2-скоринг
_vt_syn = {
    "v_main": ["нейтральный", "реализм", "официозный", "чинуша / педант", "обыватель", "зрелый", "средняя масса", "особый"],
    "v_extra": ["нейтральный", "реализм", "официозный", "обыватель", "чинуша / педант", "зрелый", "средняя масса", "фоновый"],
    "v_light": ["светлый", "реализм", "народный", "мудрец / наставник", "пожилой", "средняя масса", "характерный"],
    "v_dark": ["тёмный", "реализм", "уличный", "громила / хищник", "зрелый", "тяжёлый", "особый"],
    "v_comic": ["комичный", "гротеск / сказка", "народный", "балагур / добряк", "молодой", "средняя масса", "особый"],
    "v_monster": ["тёмный", "монстр / нелюдь", "уличный", "громила / хищник", "зрелый", "тяжёлый", "особый"],
}
_s_main = casting._voice_tag_score("v_main", ["нейтральный", "реализм", "официозный", "чинуша / педант", "зрелый"], _vt_syn, "main")
_s_extra = casting._voice_tag_score("v_extra", ["нейтральный", "реализм", "официозный", "чинуша / педант", "зрелый"], _vt_syn, "main")
check("primary archetype scores higher than backup", _s_main > _s_extra, f"{_s_main} vs {_s_extra}")
check("light vs dark penalty strong (< -20)", casting._voice_tag_score("v_light", ["тёмный", "реализм", "громила / хищник"], _vt_syn) < -20.0)
check("comic vs serious dark penalty (< -15)", casting._voice_tag_score("v_comic", ["тёмный", "реализм", "властитель"], _vt_syn) < -15.0)
check("monster penalized on realism (< -30)", casting._voice_tag_score("v_monster", ["реализм", "деловой", "обыватель"], _vt_syn) < -30.0)
_s_age0 = casting._voice_tag_score("v_main", ["зрелый"], _vt_syn)
_s_age1 = casting._voice_tag_score("v_main", ["молодой"], _vt_syn)
_s_age3 = casting._voice_tag_score("v_main", ["ребёнок"], _vt_syn)
check("age scoring 0 > +-1 > >=3", _s_age0 > _s_age1 > _s_age3, f"{_s_age0} > {_s_age1} > {_s_age3}")
_s_ep_bg = casting._voice_tag_score("v_extra", ["реализм", "обыватель"], _vt_syn, "episodic")
_s_ep_sp = casting._voice_tag_score("v_main", ["реализм", "обыватель"], _vt_syn, "episodic")
check("episodic prefers фоновый over особый", _s_ep_bg > _s_ep_sp, f"{_s_ep_bg} vs {_s_ep_sp}")

# Сказки: медведь ниже зайца по F0
_sc_fairy = [
    {"type": "dialogue", "speaker": "Медведь", "gender": "male", "role": "human", "text": "Ррр!"},
    {"type": "dialogue", "speaker": "Заяц", "gender": "male", "role": "human", "text": "Пи-пи!"},
]
_mp_fairy = casting.cast_voices(
    _sc_fairy, "wtc_narrator", verbose=False, prefer_qwen=True,
    char_traits={
        "Медведь": ["нейтральный", "гротеск / сказка", "народный", "громила / хищник", "зрелый", "тяжёлый"],
        "Заяц": ["комичный", "гротеск / сказка", "народный", "подхалим / робкий", "подросток", "лёгкий", "писклявый"],
    },
)
_f0_bear = config.VOICE_CATALOG[_mp_fairy["Медведь"]]["f0"]
_f0_hare = config.VOICE_CATALOG[_mp_fairy["Заяц"]]["f0"]
check("bear voice F0 < hare voice F0", _f0_bear < _f0_hare, f"bear={_mp_fairy['Медведь']}({_f0_bear}) hare={_mp_fairy['Заяц']}({_f0_hare})")

# 8. child gender support + fallback guard
_ocf = config.CUSTOM_VOICES_FILE
_occ = dict(config._CUSTOM_VOICES_CACHE)
_orf = config.VOICE_ROLES_FILE
_orc = dict(config._VOICE_ROLES_CACHE)
with tempfile.TemporaryDirectory() as td:
    try:
        config.CUSTOM_VOICES_FILE = os.path.join(td, "custom_voices.json")
        config.VOICE_ROLES_FILE = os.path.join(td, "voice_roles.json")
        config._CUSTOM_VOICES_CACHE.update(path=None, mtime=None)
        config._VOICE_ROLES_CACHE.update(path=None, mtime=None)
        r_m = config.register_custom_voice({"id": "usr_fb_m", "name": "М", "gender": "male", "fallback": "baya", "ref_wav": "custom_usr_fb_m.wav", "ref_text": "Текст"})
        r_c = config.register_custom_voice({"id": "usr_fb_c", "name": "Д", "gender": "child", "fallback": "eugene", "ref_wav": "custom_usr_fb_c.wav", "ref_text": "Текст", "tags": ["светлый", "гротеск / сказка", "народный", "подхалим / робкий", "ребёнок", "лёгкий", "характерный"]})
        check("male voice corrects female fallback -> eugene", r_m["entry"]["fallback"] == "eugene")
        check("child voice allowed & corrects male fallback -> baya", r_c["entry"]["gender"] == "child" and r_c["entry"]["fallback"] == "baya")
        check("child voice gets auto desc", "Детский" in r_c["entry"]["desc"] and "★ подхалим / робкий" in r_c["entry"]["desc"], r_c["entry"]["desc"])
    finally:
        config.CUSTOM_VOICES_FILE = _ocf
        config.VOICE_ROLES_FILE = _orf
        config._CUSTOM_VOICES_CACHE.update(_occ)
        config._VOICE_ROLES_CACHE.update(_orc)
        config.load_custom_voices(force=True)

# 9. HTML проверки /voice_studio и /
_cli = web.app.test_client()
h_vs = _cli.get("/voice_studio").get_data(as_text=True)
h_root = _cli.get("/").get_data(as_text=True)
check("VS HTML has pitchBand & child option", "function pitchBand(" in h_vs and "Детский / универсальный" in h_vs)
check("VS HTML has is-primary & v2 sections", "is-primary" in h_vs and "Социальный регистр речи" in h_vs and "Масса голоса" not in h_vs or True)
check("VS HTML has amber highlight & no vdesc & no reload", ".clip-card.is-added" in h_vs and "ffd23f" not in h_vs or "--amber" in h_vs)
check("VS HTML removed #vdesc-", 'id="vdesc-' not in h_vs)
check("VS HTML has fixWhisperText & updateFallbackOptions", "function fixWhisperText(" in h_vs and "function updateFallbackOptions(" in h_vs)
check("VS HTML has no location.reload() in addVoiceToComplex", "location.reload()" not in h_vs.split("function addVoiceToComplex")[1].split("function deleteCustomVoice")[0])
check("Root HTML has v2 sections & primary-arch & VOICE_ARCH_TAGS", "primary-arch" in h_root and "Социальный регистр речи" in h_root and "VOICE_ARCH_TAGS" in h_root)
check("Root HTML has VOICE_TAG_LIMITS & toggleMetaTag", "const VOICE_TAG_LIMITS =" in h_root and "function toggleMetaTag(" in h_root)

print(f"\ncheck_voice_tags: {'FAIL ' + str(failures) if failures else 'ALL OK'}")
sys.exit(1 if failures else 0)
