"""Проверка системы тегов голосов, Студии голосов (Авто + подписи + транслит) и умного автокастинга."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

# 1. Все 74 встроенных голоса имеют непустые default_tags
builtins = list(config._BUILTIN_VOICE_IDS)
empty = [v for v in builtins if not config.VOICE_CATALOG[v].get("default_tags")]
check(f"all {len(builtins)} built-in voices have default_tags", not empty, str(empty))

# 2. normalize_tags
nt = config.normalize_tags("Графиня,  вредная соседка , ГРАФИНЯ, ,  алкаш ")
check("normalize_tags dedup/lowercase", nt == ["графиня", "вредная соседка", "алкаш"], str(nt))

# 3. save_voice_meta в изолированном файле
orig_meta = config.VOICE_META_FILE
orig_cache = dict(config._VOICE_META_CACHE)
orig_desc = config.VOICE_CATALOG["wtc_krepp"]["desc"]
with tempfile.TemporaryDirectory() as td:
    try:
        config.VOICE_META_FILE = os.path.join(td, "voice_meta.json")
        config._VOICE_META_CACHE.update(path=None, mtime=None, data={})
        saved = config.save_voice_meta("wtc_krepp", tags=["чиновник", "напыщенный"], desc="Тестовое описание")
        check("save_voice_meta returns tags", saved["tags"] == ["чиновник", "напыщенный"], str(saved))
        check("get_voice_tags reloads", config.get_voice_tags("wtc_krepp") == ["чиновник", "напыщенный"])
        check("get_voice_desc reloads", config.get_voice_desc("wtc_krepp") == "Тестовое описание")
    finally:
        config.VOICE_META_FILE = orig_meta
        config._VOICE_META_CACHE.update(orig_cache)
        config.VOICE_CATALOG["wtc_krepp"]["desc"] = orig_desc

# 4. Определение тегов по правилам
t1 = archetypes.detect_traits_by_rules("Граф Девиль", line="Я высокомерный аристократ.")
t2 = archetypes.detect_traits_by_rules("Пьяный дебошир", line="Дайте выпить, мерзавцы!")
t3 = archetypes.detect_traits_by_rules("Старуха-соседка", context="вредная соседка ворчала")
t4 = archetypes.detect_traits_by_rules("Фронтовой товарищ", line="Солдат, прикрой!")
check("traits Граф Девиль", "аристократ" in t1 and "высокомерный" in t1, str(t1))
check("traits пьяный дебошир", "алкоголик" in t2 and "грубый" in t2, str(t2))
check("traits старуха-соседка", "соседка" in t3 and "пожилой" in t3 and "сварливый" in t3, str(t3))
check("traits фронтовой товарищ", "военный" in t4, str(t4))

# 5. Подбор голоса по тегам в cast_voices
script = [
    {"type": "dialogue", "speaker": "Сидор", "gender": "male", "role": "human", "text": "Эх, выпить бы..."},
    {"type": "dialogue", "speaker": "Барон", "gender": "male", "role": "human", "text": "Вы не достойны!"},
]
mp = casting.cast_voices(
    script, "wtc_narrator", verbose=False, prefer_qwen=True,
    char_traits={"Сидор": ["алкоголик", "хитрец", "простолюдин"], "Барон": ["аристократ", "высокомерный"]},
)
check("casting matches Сидор -> wtc_soltys by tags", mp.get("Сидор") == "wtc_soltys", str(mp))
check("casting matches Барон -> wtc_foltest by tags", mp.get("Барон") == "wtc_foltest", str(mp))
check("casting attaches cast_reason", any(e.get("cast_reason") for e in script), str(script))

# 6. voice_studio.rename_cluster в изолированной папке
orig_vs_dir = config.VOICE_STUDIO_DIR
with tempfile.TemporaryDirectory() as td:
    try:
        config.VOICE_STUDIO_DIR = td
        sid = "st_20261223_000000_abcd"
        sdir = os.path.join(td, sid)
        os.makedirs(sdir)
        sess_path = os.path.join(sdir, "session.json")
        json.dump({"id": sid, "clusters": [{"id": 1, "label": "Голос #1"}]}, open(sess_path, "w", encoding="utf-8"), ensure_ascii=False)
        res = voice_studio.rename_cluster(sid, 1, "Граф Девиль (Яковлев)")
        check("rename_cluster ok", res.get("ok") and res.get("custom_label") == "Граф Девиль (Яковлев)", str(res))
        reloaded = json.load(open(sess_path, encoding="utf-8"))
        check("rename_cluster persisted", reloaded["clusters"][0].get("custom_label") == "Граф Девиль (Яковлев)")
    finally:
        config.VOICE_STUDIO_DIR = orig_vs_dir

# 7. Веб-эндпоинты и HTML (изолированно от data/web_state.json и data/voice_meta.json)
orig_save = web.save_state
orig_meta2 = config.VOICE_META_FILE
orig_cache2 = dict(config._VOICE_META_CACHE)
orig_desc2 = config.VOICE_CATALOG["wtc_soltys"]["desc"]
with tempfile.TemporaryDirectory() as td:
    try:
        web.save_state = lambda: None
        config.VOICE_META_FILE = os.path.join(td, "voice_meta.json")
        config._VOICE_META_CACHE.update(path=None, mtime=None, data={})
        client = web.app.test_client()
        r = client.post("/set_voice_meta", json={"voice": "wtc_soltys", "tags": ["алкоголик", "весёлый"], "desc": "Весёлый алкаш"})
        d = r.get_json()
        check("POST /set_voice_meta ok", d.get("ok") and d.get("tags") == ["алкоголик", "весёлый"], str(d))

        h_main = client.get("/").get_data(as_text=True)
        check("main HTML has toggleVoiceMetaEdit", "toggleVoiceMetaEdit" in h_main)
        check("main HTML has saveVoiceMeta", "saveVoiceMeta" in h_main)
        check("main HTML has badge-tag", "badge-tag" in h_main)

        h_vs = client.get("/voice_studio").get_data(as_text=True)
        check("voice_studio HTML has Авто (все)", "Авто (все)" in h_vs)
        check("voice_studio HTML has slugifyVoiceId", "slugifyVoiceId" in h_vs)
        check("voice_studio HTML has saveClusterLabel", "saveClusterLabel" in h_vs)
        check("voice_studio HTML has TAG_GROUPS", "TAG_GROUPS" in h_vs)
    finally:
        web.save_state = orig_save
        config.VOICE_META_FILE = orig_meta2
        config._VOICE_META_CACHE.update(orig_cache2)
        config.VOICE_CATALOG["wtc_soltys"]["desc"] = orig_desc2

print(f"\ncheck_voice_tags: {'FAIL ' + str(failures) if failures else 'ALL OK'}")
sys.exit(1 if failures else 0)
