"""Проверка фиксов качества по итогам теста Чехова «Хамелеон»."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from src import casting, parser_txt, stress
from src.text_utils import clean_for_tts

failures = []

def check(name, cond, detail=""):
    if cond:
        print(f"  OK: {name}")
    else:
        print(f"  FAIL: {name} {detail}")
        failures.append(name)

# 1. Рассказчик wtc_narrator использует спокойный эталон wtc_narr_quiet.wav
narr = config.VOICE_CATALOG["wtc_narrator"]
check("wtc_narrator ref_wav == wtc_narr_quiet.wav",
      narr.get("ref_wav", "").endswith("wtc_narr_quiet.wav"),
      narr.get("ref_wav"))

# 2. Живые актёрские голоса Ведьмака включены на Qwen и допущены на роль human
for vid in ("wtc_soltys", "wtc_foltest", "wtc_krepp", "wtc_tchoon", "wtc_geralt"):
    info = config.VOICE_CATALOG[vid]
    check(f"{vid} qwen=ru-stress", info.get("qwen") == "ru-stress", info.get("qwen"))
    check(f"{vid} default_roles has human", "human" in info.get("default_roles", []), info.get("default_roles"))

# 3. Приоритет Qwen-актёров при prefer_qwen=True (и сохранение Silero при prefer_qwen=False)
sample_script = [
    {"type": "dialogue", "speaker": "Хрюкин", "gender": "male", "role": "human", "text": "Так ты кусаться?"},
    {"type": "dialogue", "speaker": "Очумелов", "gender": "male", "role": "human", "text": "По какому случаю?"},
    {"type": "dialogue", "speaker": "Городовой", "gender": "male", "role": "human", "text": "Никак беспорядок!"},
]
s_qwen = [dict(x) for x in sample_script]
mp_q = casting.cast_voices(s_qwen, "wtc_narrator", verbose=False, prefer_qwen=True)
check("prefer_qwen=True picks Qwen actors",
      all(config.VOICE_CATALOG[v].get("qwen") for v in mp_q.values()),
      str(mp_q))

s_def = [dict(x) for x in sample_script]
mp_d = casting.cast_voices(s_def, "wtc_narrator", verbose=False, prefer_qwen=False)
check("prefer_qwen=False keeps Silero first",
      all(config.VOICE_CATALOG[v]["engine"] in ("silero", "silero_cis") for v in mp_d.values()),
      str(mp_d))

# 4. Фикс протяжных междометий А... а! -> Аа!, без поломки пауз и заикания Я... я
c1 = clean_for_tts("Держи! А\u2026 а!", keep_ellipsis=True)
c2 = clean_for_tts("Кругом тишина\u2026 На площади ни души\u2026", keep_ellipsis=True)
c3 = clean_for_tts("Я\u2026 я не хотел.", keep_ellipsis=True)
check("clean_for_tts A... a! -> Aa!", "Аа!" in c1, repr(c1))
check("clean_for_tts keeps normal ellipsis", "\u2026" in c2, repr(c2))
check("clean_for_tts keeps Я... я stutter", "\u2026" in c3, repr(c3))

# 5. Словарь stress_common.txt: знамения -> знам+ения
forms = stress.load_forms(None, None)
check("stress знамение -> знам+ение", forms.get("знамение") == "знам+ение", forms.get("знамение"))
check("stress знамения -> знам+ения", forms.get("знамения") == "знам+ения", forms.get("знамения"))

# 6. auto_terms комментирует русские фамилии, но оставляет активными фэнтези-слова
with tempfile.TemporaryDirectory() as td:
    fake_book = os.path.join(td, "test_book.txt")
    open(fake_book, "w", encoding="utf-8").write("x")
    texts = ["Елдырин и Жигалова пошли. Астреос и Астреос и Астреос шли по Тизка."]
    names = ["Елдырин", "Жигалова", "Астреос"]
    p, cnt = stress.auto_terms(fake_book, texts, names, title="Test", series_name="")
    content = open(p, encoding="utf-8").read() if p and os.path.exists(p) else ""
    check("auto_terms comments Елдырин", "# Елдырин =" in content, content)
    check("auto_terms comments Жигалова", "# Жигалова =" in content, content)
    check("auto_terms keeps Астреос active", "\nАстреос =" in content or content.startswith("Астреос ="), content)

# 7. Парсер диалогов: строка 19 (ложная ремарка внутри речи) и строка 54 (тире без пробела перед ним)
chekhov_19 = "\u2014 Иду я, ваше благородие, никого не трогаю\u2026 \u2014 начинает Хрюкин, кашляя в кулак. \u2014 Насчёт дров с Митрий Митричем, \u2014 и вдруг эта подлая ни с того, ни с сего за палец\u2026 Вы меня извините, я человек, который работающий\u2026"
chekhov_54 = "\u2014 Да разве братец ихний приехали? Владимир Иваныч? \u2014 спрашивает Очумелов, и всё лицо его заливается улыбкой умиления.\u2014 Ишь ты, господи! А я и не знал! Погостить приехали?"
with tempfile.TemporaryDirectory() as td:
    fp = os.path.join(td, "ch.txt")
    with open(fp, "w", encoding="utf-8") as f:
        f.write(chekhov_19 + "\n\n" + chekhov_54 + "\n")
    segs = parser_txt.parse_txt(fp)
    seg_types = [(s.get("type"), s.get("text", "")[:40]) for s in segs]
    has_19_in_narr = any(s.get("type") == "narrator" and "и вдруг эта подлая" in s.get("text", "") for s in segs)
    has_54_split_dlg = any(s.get("type") == "dialogue" and "Ишь ты, господи" in s.get("text", "") for s in segs)
    has_54_split_nar = any(s.get("type") == "narrator" and "улыбкой умиления" in s.get("text", "") and "Ишь ты" not in s.get("text", "") for s in segs)
    check("parser line 19 stays dialogue (not narrator)", not has_19_in_narr, str(seg_types))
    check("parser line 54 splits narrator and dialogue", has_54_split_dlg and has_54_split_nar, str(seg_types))

# 8. Проверка на реальном файле Чехова если он есть
ch_real = "/mnt/city17/voice_lab/test_chameleon/Антон Чехов - Хамелеон.txt"
if os.path.exists(ch_real):
    rsegs = parser_txt.parse_txt(ch_real)
    r_19_bad = any(s.get("type") == "narrator" and "и вдруг эта подлая" in s.get("text", "") for s in rsegs)
    r_54_ok = any(s.get("type") == "dialogue" and "Ишь ты, господи" in s.get("text", "") for s in rsegs)
    check("real Chekhov file line 19 not narrator", not r_19_bad)
    check("real Chekhov file line 54 split ok", r_54_ok)

print(f"\ncheck_quality_fixes: {'FAIL ' + str(failures) if failures else 'ALL OK'}")
sys.exit(1 if failures else 0)
