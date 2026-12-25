"""Проверка унифицированной v3-системы классификации, дублей (Takes) и автокастинга (10 ручных осей, 57 тегов)."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import archetypes, casting, voice_studio, voices
import web

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  OK: {name}")
    else:
        print(f"  FAIL: {name} {detail}")
        failures.append(name)


# 1. Структура v3-матрицы и справочных карточек ?-подсказок
check("schema_version == 3.0", config.VOICE_SCHEMA_VERSION == "3.0", config.VOICE_SCHEMA_VERSION)
check("13 tag groups", len(config.VOICE_TAG_GROUPS) == 13, str(list(config.VOICE_TAG_GROUPS.keys())))
check("3 polarity tags", len(config.VOICE_POLARITY_TAGS) == 3, str(config.VOICE_POLARITY_TAGS))
check("3 comedy tags (separate axis)", len(config.VOICE_COMEDY_TAGS) == 3, str(config.VOICE_COMEDY_TAGS))
check("4 mode tags", len(config.VOICE_MODE_TAGS) == 4, str(config.VOICE_MODE_TAGS))
check("7 register tags", len(config.VOICE_REGISTER_TAGS) == 7, str(config.VOICE_REGISTER_TAGS))
check("16 archetype tags", len(config.VOICE_ARCHETYPE_TAGS) == 16, str(config.VOICE_ARCHETYPE_TAGS))
check("6 age tags", len(config.VOICE_AGE_TAGS) == 6, str(config.VOICE_AGE_TAGS))
check("8 timbre tags", len(config.VOICE_TIMBRE_TAGS) == 8, str(config.VOICE_TIMBRE_TAGS))
check("3 mass tags", len(config.VOICE_MASS_TAGS) == 3, str(config.VOICE_MASS_TAGS))
check("3 brightness tags", len(config.VOICE_BRIGHTNESS_TAGS) == 3, str(config.VOICE_BRIGHTNESS_TAGS))
check("4 speech tags", len(config.VOICE_SPEECH_TAGS) == 4, str(config.VOICE_SPEECH_TAGS))
check("57 unique tags (0 duplicates)", len(config.VOICE_TAGS) == 57 and len(set(config.VOICE_TAGS)) == 57, str(len(config.VOICE_TAGS)))
missing_hints = [x for x in config.VOICE_TAGS if not config.VOICE_TAG_HINTS.get(x)]
check("all 57 tags have hints", not missing_hints, str(missing_hints))
req_help_keys = {
    "gender", "narrator_ok", "polarity", "comedy", "modes",
    "archetype", "age", "register", "timbre", "mass", "brightness", "speech",
}
check("VOICE_AXIS_HELP covers all 12 axes", req_help_keys.issubset(set(config.VOICE_AXIS_HELP.keys())))

# 2. pitch_band и tempo_band
check("pitch_band male low", config.pitch_band("male", 95) == "низкий")
check("pitch_band male mid", config.pitch_band("male", 128) == "средний")
check("pitch_band male high", config.pitch_band("male", 165) == "высокий")
check("pitch_band female low", config.pitch_band("female", 170) == "низкий")
check("pitch_band female mid", config.pitch_band("female", 210) == "средний")
check("pitch_band female high", config.pitch_band("female", 245) == "высокий")
check("pitch_band neutral high", config.pitch_band("neutral", 230) == "высокий")
check("tempo_band slow", config.tempo_band("раз два три четыре", 5.0) == "медленный")
check("tempo_band fast", config.tempo_band("абвгдеёжзийклмнопрстуфхцчшщъыьэюя " * 5, 4.0) == "быстрый")

# 3. enforce_tag_limits (v3 лимиты + правило соседних возрастов + миграция v2 -> v3)
_lim_out = config.enforce_tag_limits([
    "светлый", "тёмный",
    "без комедии", "только комедия",
    "реализм", "сказка / гротеск", "монстр / нелюдь", "синтетика / эфир",
    "народный", "уличный",
    "властитель", "обыватель", "романтик",
    "молодой", "пожилой",  # не соседние - второй должен отброситься
    "ровный", "хриплый", "скрипучий",
    "лёгкий", "тяжёлый",
    "фоновый", "особый",
    "картавость", "акцент",
])
check("limit polarity == 1", sum(1 for x in _lim_out if x in config.VOICE_POLARITY_TAGS) == 1, str(_lim_out))
check("limit comedy == 1", sum(1 for x in _lim_out if x in config.VOICE_COMEDY_TAGS) == 1, str(_lim_out))
check("limit mode == 3", sum(1 for x in _lim_out if x in config.VOICE_MODE_TAGS) == 3, str(_lim_out))
check("limit register == 1", sum(1 for x in _lim_out if x in config.VOICE_REGISTER_TAGS) == 1, str(_lim_out))
check("limit archetype == 2", sum(1 for x in _lim_out if x in config.VOICE_ARCHETYPE_TAGS) == 2, str(_lim_out))
check("age non-adjacent drops second", [x for x in _lim_out if x in config.VOICE_AGE_TAGS] == ["молодой"], str(_lim_out))
_adj_ages = config.enforce_tag_limits(["молодой", "зрелый"])
check("age adjacent keeps both", _adj_ages == ["молодой", "зрелый"], str(_adj_ages))
check("limit timbre == 2", sum(1 for x in _lim_out if x in config.VOICE_TIMBRE_TAGS) == 2, str(_lim_out))
check("limit mass == 1", sum(1 for x in _lim_out if x in config.VOICE_MASS_TAGS) == 1, str(_lim_out))
check("limit brightness == 1", sum(1 for x in _lim_out if x in config.VOICE_BRIGHTNESS_TAGS) == 1, str(_lim_out))
check("limit speech == 1", sum(1 for x in _lim_out if x in config.VOICE_SPEECH_TAGS) == 1, str(_lim_out))
check("limit custom == 3", len(config.enforce_tag_limits(["м1", "м2", "м3", "м4", "м5"])) == 3)
_conv = config.convert_v2_tags_to_v3(["комичный", "гротеск / сказка", "писклявый", "бархатный"])
check("v2->v3 converts комичный & гротеск", "только комедия" in _conv and "сказка / гротеск" in _conv and "гнусавый" in _conv, str(_conv))

# 4. Все голоса каталога (встроенные + пользовательские) валидны по v3 и присутствуют в data/voices/
_pol_s = set(config.VOICE_POLARITY_TAGS)
_mode_s = set(config.VOICE_MODE_TAGS)
_arch_s = set(config.VOICE_ARCHETYPE_TAGS)
_age_s = set(config.VOICE_AGE_TAGS)
_all_s = set(config.VOICE_TAGS)
_bad = []
for _vid, _info in config.VOICE_CATALOG.items():
    _tags = config.get_voice_tags(_vid)
    if not (set(_tags) & _pol_s) or not (set(_tags) & _mode_s) or not (set(_tags) & _arch_s) or not (set(_tags) & _age_s):
        _bad.append((_vid, "missing core v3 axis", _tags))
    elif _tags != config.enforce_tag_limits(_tags):
        _bad.append((_vid, "exceeds v3 limits", _tags))
    elif sum(1 for t in _tags if t not in _all_s) > config.VOICE_CUSTOM_TAGS_LIMIT:
        _bad.append((_vid, "too many free notes", _tags))
check("all catalog voices valid v3", not _bad, str(_bad[:5]))

v3_all = voices.load_all_voices_v3()
check("data/voices covers full catalog", len(v3_all) >= len(config.VOICE_CATALOG), f"{len(v3_all)} vs {len(config.VOICE_CATALOG)}")

# 5. src/voices.py: resolve_take (откат только вниз), build_voice_card (без имени актёра), coverage_matrix, compute_legacy_roles
_sample_v3 = {
    "id": "usr_test_actor",
    "name": "Секретное Имя Актёра",
    "gender": "male",
    "f0": 115,
    "pitch": "средний",
    "tempo": "средний",
    "narrator_ok": True,
    "polarity": "тёмный",
    "comedy": "комизм допустим",
    "modes": ["реализм", "сказка / гротеск"],
    "archetype": {"main": "трикстер / делец", "alt": "злодей-интеллектуал"},
    "age": ["зрелый"],
    "register": "аристократичный",
    "timbre": ["хриплый"],
    "mass": "средняя масса",
    "brightness": "характерный",
    "speech": [],
    "notes": ["саркастичный"],
    "primary_take": "neutral",
    "takes": [
        {"id": "neutral", "emotion": "neutral", "wav": "a_n.wav", "ref_text": "Нейтр", "status": "approved"},
        {"id": "angry", "emotion": "angry", "wav": "a_a.wav", "ref_text": "Злой", "status": "approved"},
    ],
}
check("resolve_take exact angry", voices.resolve_take(_sample_v3, "angry")["id"] == "angry")
check("resolve_take battle -> angry (downward)", voices.resolve_take(_sample_v3, "battle")["id"] == "angry")
check("resolve_take whisper -> neutral (never angry!)", voices.resolve_take(_sample_v3, "whisper")["id"] == "neutral")
_card = voices.build_voice_card(_sample_v3, alias="V01")
check("build_voice_card hides actor name & lists takes", "Секретное" not in _card and "V01" in _card and "злость" in _card, _card)
_cov = voices.coverage_matrix()
check("coverage_matrix structure", _cov["total_voices"] >= 74 and len(_cov["cells"]) == 2 * 6 * 3)
_leg_goblin = voices.compute_legacy_roles({"modes": ["монстр / нелюдь"], "archetype": {"main": "подхалим / робкий"}, "age": ["молодой"], "narrator_ok": False})
check("compute_legacy_roles goblin -> ork/demon", "ork" in _leg_goblin or "demon" in _leg_goblin, str(_leg_goblin))

# 6. Правила профайлера v3 (src/archetypes.py)
_tr_bear = archetypes.detect_traits_by_rules("Медведь", "Рычу на весь лес!", "Огромный медведь")
check("rules: Медведь -> сказка / гротеск + тяжёлый", "сказка / гротеск" in _tr_bear and "тяжёлый" in _tr_bear, str(_tr_bear))
_tr_hare = archetypes.detect_traits_by_rules("Заяц", "Ой, боюсь!", "Маленький пугливый заяц")
check("rules: Заяц -> сказка / гротеск + лёгкий", "сказка / гротеск" in _tr_hare and "лёгкий" in _tr_hare, str(_tr_hare))
_tr_buro = archetypes.detect_traits_by_rules("Надзиратель", "Ужо я протокол составлю!", "Чиновник и бюрократ")
check("rules: Чиновник -> чинуша / педант + официозный", "чинуша / педант" in _tr_buro and "официозный" in _tr_buro, str(_tr_buro))
_tr_ai = archetypes.detect_traits_by_rules("ИИ Корабля", "Системы в норме.", "Искусственный интеллект")
check("rules: ИИ -> синтетика / эфир", "синтетика / эфир" in _tr_ai, str(_tr_ai))

# 7. v3 скоринг: сырая сумма без перенормировки, половинный вес при null, жёсткая полярность и комизм, takes-бонус, _improve_by_swaps
_vt_syn = {
    "v_main": ["светлый", "без комедии", "реализм", "интеллигентный", "герой / лидер", "зрелый", "средняя масса", "особый"],
    "v_fast": ["светлый", "без комедии", "реализм", "герой / лидер", "зрелый", "характерный"],  # без register/mass (быстрая разметка)
    "v_dark": ["тёмный", "без комедии", "реализм", "официозный", "злодей-интеллектуал", "зрелый", "тяжёлый", "особый"],
    "v_comic": ["нейтральный", "только комедия", "сказка / гротеск", "народный", "балагур / добряк", "молодой", "лёгкий", "характерный"],
    "v_monster": ["тёмный", "без комедии", "монстр / нелюдь", "уличный", "громила / хищник", "зрелый", "тяжёлый", "особый"],
    "v_extra": ["нейтральный", "без комедии", "реализм", "народный", "обыватель", "зрелый", "средняя масса", "фоновый"],
}
check("polarity barrier: light voice on dark villain < -20", casting._voice_tag_score("v_main", ["тёмный", "злодей-интеллектуал", "реализм"], _vt_syn) < -20.0)
check("comedy barrier: comic-only voice on dark serious < -15", casting._voice_tag_score("v_comic", ["тёмный", "властитель", "без комедии", "реализм"], _vt_syn) < -15.0)
check("mode barrier: monster voice on realism < -30", casting._voice_tag_score("v_monster", ["реализм", "деловой", "обыватель"], _vt_syn) < -30.0)
_s_full = casting._voice_tag_score("v_main", ["светлый", "реализм", "интеллигентный", "герой / лидер", "зрелый", "средняя масса"], _vt_syn)
_s_fast = casting._voice_tag_score("v_fast", ["светлый", "реализм", "интеллигентный", "герой / лидер", "зрелый", "средняя масса"], _vt_syn)
check("fast-tagged voice (null reg/mass) gets half-weight (+2.5 each)", _s_full > _s_fast and (_s_full - _s_fast) <= 8.0, f"full={_s_full} fast={_s_fast}")
_s_emo_yes = casting._voice_tag_score("v_dark", ["тёмный", "злодей-интеллектуал"], _vt_syn, char_moods=["angry"], v3_map={"v_dark": _sample_v3})
_s_emo_no = casting._voice_tag_score("v_dark", ["тёмный", "злодей-интеллектуал"], _vt_syn, char_moods=["angry"], v3_map={"v_dark": {"primary_take": "neutral", "takes": [{"id": "neutral", "emotion": "neutral"}]}})
check("emotional take bonus adds +8", _s_emo_yes > _s_emo_no + 7.0, f"yes={_s_emo_yes} no={_s_emo_no}")

# Тест _improve_by_swaps
_swap_map = {"Hero": "baya", "Villain": "kseniya"}
_swap_sc = {"Hero": {"baya": 10.0, "kseniya": 50.0}, "Villain": {"baya": 50.0, "kseniya": 10.0}}
_swaps_done = casting._improve_by_swaps(_swap_map, _swap_sc, {"Hero": set(), "Villain": set()}, set())
check("_improve_by_swaps improves global score", _swaps_done == 1 and _swap_map["Hero"] == "kseniya" and _swap_map["Villain"] == "baya", str(_swap_map))

# Сказки: медведь ниже зайца по F0
_sc_fairy = [
    {"type": "dialogue", "speaker": "Медведь", "gender": "male", "role": "human", "text": "Ррр!"},
    {"type": "dialogue", "speaker": "Заяц", "gender": "male", "role": "human", "text": "Пи-пи!"},
]
_mp_fairy = casting.cast_voices(
    _sc_fairy, "wtc_narrator", verbose=False, prefer_qwen=True,
    char_traits={
        "Медведь": ["нейтральный", "без комедии", "сказка / гротеск", "народный", "громила / хищник", "зрелый", "тяжёлый"],
        "Заяц": ["нейтральный", "только комедия", "сказка / гротеск", "народный", "подхалим / робкий", "подросток", "лёгкий", "гнусавый"],
    },
)
_f0_bear = config.VOICE_CATALOG[_mp_fairy["Медведь"]]["f0"]
_f0_hare = config.VOICE_CATALOG[_mp_fairy["Заяц"]]["f0"]
check("bear voice F0 < hare voice F0", _f0_bear < _f0_hare, f"bear={_mp_fairy['Медведь']}({_f0_bear}) hare={_mp_fairy['Заяц']}({_f0_hare})")

# 8. Изолированный тест register_custom_voice (legacy child -> neutral + ребёнок), data/voices/ sync и add_take_to_voice
_ocf = config.CUSTOM_VOICES_FILE
_occ = dict(config._CUSTOM_VOICES_CACHE)
_orf = config.VOICE_ROLES_FILE
_orc = dict(config._VOICE_ROLES_CACHE)
_ov3 = config.VOICES_V3_DIR
_oref = config.VOICES_REF_DIR
_ost = config.VOICE_STUDIO_DIR
with tempfile.TemporaryDirectory() as td:
    try:
        config.CUSTOM_VOICES_FILE = os.path.join(td, "custom_voices.json")
        config.VOICE_ROLES_FILE = os.path.join(td, "voice_roles.json")
        config.VOICES_V3_DIR = os.path.join(td, "voices")
        config.VOICES_REF_DIR = os.path.join(td, "voices_ref")
        config.VOICE_STUDIO_DIR = os.path.join(td, "studio")
        config._CUSTOM_VOICES_CACHE.update(path=None, mtime=None)
        config._VOICE_ROLES_CACHE.update(path=None, mtime=None)
        r_m = config.register_custom_voice({"id": "usr_fb_m", "name": "М", "gender": "male", "fallback": "baya", "ref_wav": "custom_usr_fb_m.wav", "ref_text": "Текст"})
        r_c = config.register_custom_voice({"id": "usr_fb_c", "name": "Д", "gender": "child", "fallback": "eugene", "ref_wav": "custom_usr_fb_c.wav", "ref_text": "Текст", "narrator_ok": False, "tags": ["светлый", "сказка / гротеск", "подхалим / робкий", "лёгкий"]})
        check("male voice corrects female fallback -> eugene", r_m["entry"]["fallback"] == "eugene")
        check("legacy child -> neutral + ребёнок tag & baya fallback", r_c["entry"]["gender"] == "neutral" and "ребёнок" in r_c["entry"]["default_tags"] and r_c["entry"]["fallback"] == "baya", str(r_c["entry"]))
        v3_c = voices.get_voice_v3("usr_fb_c")
        check("register_custom_voice writes v3 JSON with narrator_ok=False", bool(v3_c) and v3_c["narrator_ok"] is False and v3_c["gender"] == "neutral", str(v3_c))

        # Тест add_take_to_voice
        sid = "st_20261225_000001_abcd"
        cdir = os.path.join(config.VOICE_STUDIO_DIR, sid, "clips")
        os.makedirs(cdir, exist_ok=True)
        # Создаём короткий валидный WAV для ffmpeg
        import wave
        wav_p = os.path.join(cdir, "cand_001.wav")
        with wave.open(wav_p, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 1600)
        rtk = voice_studio.add_take_to_voice(sid, "cand_001", "usr_fb_m", "angry", "Да как ты смеешь!")
        v3_m = voices.get_voice_v3("usr_fb_m")
        check("add_take_to_voice appends angry take", rtk.get("ok") and rtk.get("takes_count") == 2 and any(t.get("emotion") == "angry" for t in (v3_m or {}).get("takes", [])), str(rtk))
        # Проверка: moods.voice_for реально подхватывает v3 дубль angry на сцену «бой»
        from src import moods as _mmod
        check("moods.voice_for picks v3 angry take on battle", _mmod.voice_for("usr_fb_m", "бой") == "usr_fb_m.angry", _mmod.voice_for("usr_fb_m", "бой"))
        # Проверка: нейтральный голос с допуском попадает в автокастинг (cast_voices) для neutral персонажа
        config.save_voice_roles("usr_fb_c", ["human", "robot"])
        _sc_neut = [{"type": "dialogue", "speaker": "ИИ-Ядро", "gender": "neutral", "role": "human", "text": "Инициализация."}]
        _mp_neut = casting.cast_voices(_sc_neut, "eugene", verbose=False, char_traits={"ИИ-Ядро": ["светлый", "сказка / гротеск", "ребёнок"]})
        check("neutral voice picked by cast_voices", _mp_neut.get("ИИ-Ядро") == "usr_fb_c", str(_mp_neut))
        # Проверка: delete_custom_voice удаляет и доп. WAV дубля, и чистит MOOD_BANKS / MOOD_VOICES
        take_wav = os.path.join(config.VOICES_REF_DIR, "custom_usr_fb_m_angry.wav")
        check("take WAV exists before delete", os.path.exists(take_wav))
        dres = config.delete_custom_voice("usr_fb_m")
        check("delete_custom_voice cleans take WAV & MOOD_VOICES", dres.get("ok") and not os.path.exists(take_wav) and "usr_fb_m.angry" not in config.MOOD_VOICES and "usr_fb_m" not in config.MOOD_BANKS)
    finally:
        config.CUSTOM_VOICES_FILE = _ocf
        config.VOICE_ROLES_FILE = _orf
        config.VOICES_V3_DIR = _ov3
        config.VOICES_REF_DIR = _oref
        config.VOICE_STUDIO_DIR = _ost
        config._CUSTOM_VOICES_CACHE.update(_occ)
        config._VOICE_ROLES_CACHE.update(_orc)
        config.load_custom_voices(force=True)

# 9. HTML и API проверки /voice_studio, / и /api/voices/coverage
_cli = web.app.test_client()
h_vs = _cli.get("/voice_studio").get_data(as_text=True)
h_root = _cli.get("/").get_data(as_text=True)
r_cov = _cli.get("/api/voices/coverage")
check("GET /api/voices/coverage 200 OK", r_cov.status_code == 200 and r_cov.get_json().get("total_voices", 0) >= 74)
check("VS HTML has ?-help drawers & AXIS_HELP", "const AXIS_HELP =" in h_vs and "function toggleHelpBox(" in h_vs and "help-toggle" in h_vs)
check("VS HTML has 3-emotions test & add_take", "function testClone3Emotions(" in h_vs and "function addTakeToExisting(" in h_vs and "/voice_studio/test_emotions" in h_vs and "/voice_studio/add_take" in h_vs)
check("VS HTML has fast defaults & adv-axes details & narrator_ok", "V3_DEFAULTS" in h_vs and "adv-axes" in h_vs and "Подходит для диктора (3-е лицо)" in h_vs)
check("VS HTML has neutral gender & coverage matrix & dynamic counter", "Нейтральный (ребёнок / существо / ИИ)" in h_vs and "МАТРИЦА ПОКРЫТИЯ БАЗЫ" in h_vs and 'id="customVoicesCount"' in h_vs)
check("VS HTML has no location.reload() in addVoiceToComplex", "location.reload()" not in h_vs.split("function addVoiceToComplex")[1].split("function deleteCustomVoice")[0])
check("Root HTML has ?-help drawers & toggleMetaHelp & VOICE_TAG_LIMITS", "function toggleMetaHelp(" in h_root and "axis-help-box" in h_root and "const VOICE_TAG_LIMITS =" in h_root)
check("Root HTML renders non-empty help bullets & titles (h_root_help_bullets)", "1 · Полярность / характер" in h_root and "<li>" in h_root)
check("VS HTML coverage shows real Qwen & gaps counts", "пробелов &lt; 3 Qwen: 0)" not in h_vs and "Qwen:  ·" not in h_vs)

print(f"\ncheck_voice_tags: {'FAIL ' + str(failures) if failures else 'ALL OK'}")
sys.exit(1 if failures else 0)
