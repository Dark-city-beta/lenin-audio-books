"""Регрессионные тесты Этапов 2-4 (v0.9.19): канон WH40k, BPE Омегон, ёфикатор, сноски,
гомоглифы римских цифр, тёзки (два Амона), пролог в emphasis, спецсекции, битый XML."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import parser_fb2, parser_txt, text_normalizer, yoficator, stress, qwen_text
from src.llm_dialog_tagger import Roster

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = ""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [OK] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name}: {detail}")


print("=== 1. Сноски, битый XML, пролог в <emphasis>, Действующие лица, пустые строки ===")
fb2_sample = """<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
<body>
  <section>
    <title><p>Действующие лица</p></title>
    <p>Амон - капитан Тысячи Сынов.</p>
    <p>Амон - страж Кустодес.</p>
    <cite><p>Все прах.</p></cite>
    <p>Скрытый пролог начался прямо здесь: длинный абзац повествования без списочного тире, описывающий закат над древней Тизкой и пирамидами Просперо, где собирались воины пятнадцатого легиона перед великим походом.</p>
  </section>
  <section>
    <title><p>Глава 1</p><p>Пролог Аримана</p></title>
    <p><emphasis>Первый абзац сна Аримана целиком курсивом.</emphasis></p>
    <p><emphasis>Второй абзац сна Аримана целиком курсивом.</emphasis></p>
    <p><emphasis>Третий абзац сна Аримана целиком курсивом.</emphasis></p>
    <p>Обычный абзац: <emphasis>Простыми</emphasis> Астартес он их не считал. Из Древней Терры.<a type="note">[1]</a>Вероятно, так из-за Ормузда,<sup>2</sup>и жители Агхору<a type="note">[3]</a> знали это.</p>
    <p>+++ Имперские войска отступают с Марса +++</p>
    <p>- Ты готов? - спросил Ариман.</p>
    <empty-line/>
    <p>- Да, - ответил брат.</p>
    <p>Битый незакрытый тег <b>не должен уронить парсер!
  </section>
</body>
</FictionBook>
"""
with tempfile.NamedTemporaryFile("w", suffix=".fb2", delete=False, encoding="utf-8") as f:
    f.write(fb2_sample)
    fb2_path = f.name
try:
    segs = parser_fb2.parse_fb2(fb2_path)
    texts = [s["text"] for s in segs]
    joined = "\n".join(texts)
    check("Битый XML FB2 разобран без падения (recover=True)", len(segs) >= 8, f"len={len(segs)}")
    check("Терры.[1]Вероятно -> Терры. Вероятно", "Терры. Вероятно" in joined, joined)
    check("Ормузда,[2]и -> Ормузда, и", "Ормузда, и" in joined, joined)
    check("Агхору[3] -> Агхору (слово не съедено)", "жители Агхору знали" in joined, joined)
    check("Рамка +++ убрана, текст внутри сохранён", "Имперские войска отступают с Марса" in joined and "+++" not in joined, joined)
    # Пролог в 3 абзаца курсивом не имеет italic=True
    prolog_segs = [s for s in segs if "сна Аримана" in s["text"]]
    check("Многоабзацный пролог в <emphasis>: italic сброшен", len(prolog_segs) == 3 and all(not s.get("italic") and s.get("italic_block") for s in prolog_segs), str(prolog_segs))
    # Одиночное инлайн-ударение не помечено italic
    inline_segs = [s for s in segs if "Простыми Астартес" in s["text"]]
    check("Инлайн <emphasis>Простыми</emphasis> читается в потоке без italic", len(inline_segs) == 1 and not inline_segs[0].get("italic"))
    # Действующие лица не создали фейковых dialogue
    cast_segs = [s for s in segs if "страж Кустодес" in s["text"]]
    check("Список в 'Действующие лица' остался narrator", len(cast_segs) == 1 and cast_segs[0]["type"] == "narrator", str(cast_segs))
    # Паразитный empty_line между двумя репликами удалён
    dlg_idxs = [i for i, s in enumerate(segs) if s["type"] == "dialogue"]
    has_empty_between = any(segs[i]["type"] == "empty_line" for i in range(dlg_idxs[0], dlg_idxs[-1])) if len(dlg_idxs) >= 2 else False
    check("Паразитная empty-line посреди диалога удалена", not has_empty_between)
finally:
    os.remove(fb2_path)

print("=== 2. Предохранитель #2: OCR дефисные разрывы без порчи нормальных слов ===")
safe_phrase = "Шай-Тан, железо-никелевого, генно-инженерными, бог-отец, мир-город, не-людей, дежа-вю, ба-бах и культи-ста."
fixed_ocr = parser_fb2._fix_ocr_breaks(safe_phrase)
for keep in ("Шай-Тан", "железо-никелевого", "генно-инженерными", "бог-отец", "мир-город", "не-людей", "дежа-вю", "ба-бах"):
    check(f"Сохранено нормальное дефисное слово '{keep}'", keep in fixed_ocr, fixed_ocr)
check("Склеен реальный OCR-перенос 'культи-ста' -> 'культиста'", "культиста" in fixed_ocr, fixed_ocr)

print("=== 3. Гомоглифы римских цифр, падежи, даты Империума и техно-обозначения ===")
n_rom = text_normalizer.normalize_text_for_speech("Воин ХV легиона служил в IХ роте в 004.M31, эпоха М41, перегрузка -4G, -20°C.")
check("ХV легиона (кир+лат) -> пятнадцатого легиона", "пятнадцатого легиона" in n_rom.lower(), n_rom)
check("в IХ роте (лат+кир) -> в девятой роте", "девятой роте" in n_rom.lower(), n_rom)
check("004.M31 -> четыре, эм тридцать один", "четыре, эм тридцать один" in n_rom.lower(), n_rom)
check("М41 -> эм сорок один", "эм сорок один" in n_rom.lower(), n_rom)
check("-4G -> минус четыре джи", "минус четыре джи" in n_rom.lower(), n_rom)
check("-20°C -> минус двадцать градусов Цельсия", "градусов цельсия" in n_rom.lower(), n_rom)

n_bin = text_normalizer.normalize_text_for_speech("Кант: 01010101010101010101 [УДАЛЕНО] ████")
check("Бинарный кант сжат и [УДАЛЕНО] озвучено", "ноль один ноль один" in n_bin and "удалено" in n_bin and "█" not in n_bin, n_bin)

print("=== 4. Ёфикатор (WH40k + защита омографов и зеленокожих) ===")
yo_in = "Все прах. Все Астартес шли вперед. Тем не менее, чем угодно, о чем ты говоришь? Зеленокожих жгли огнеметом, плазмометом и звездолетом. В небе сияли огни, а язык прижался к небу."
yo_out = stress.mark_vse(yoficator.yoficate(yo_in, mark_vse_pl=True))
check("Все прах -> Всё прах", "Всё прах" in yo_out, yo_out)
check("Все Астартес -> Вс+е Астартес", "Вс+е Астартес" in yo_out, yo_out)
check("Тем не менее без ложной ё", "Тем не менее" in yo_out, yo_out)
check("чем угодно без ложной ё, но 'о чём' с ё", "чем угодно, о чём" in yo_out, yo_out)
check("Зеленокожих осталось через е", "Зеленокожих" in yo_out, yo_out)
check("огнеметом/плазмометом/звездолетом -> с ё", "огнемётом" in yo_out and "плазмомётом" in yo_out and "звездолётом" in yo_out, yo_out)
check("'В небе' осталось через е, а 'язык прижался к нёбу' с ё", "В небе" in yo_out and "к нёбу" in yo_out, yo_out)

print("=== 5. Канон WH40k, 3 вида апострофов и BPE-защита Омегон ===")
forms = stress.load_forms(None, "", universe="warhammer40k")
say = stress.load_sayings(None, "", universe="warhammer40k")
ap_test = stress.apply_sayings(stress.apply("Т'Кар, Т’Кар, Т`Кар, Жиллиман, Тизка, Малкадор, Механикум, Механикус, Омегон.", forms), say)
check("Все 3 вида апострофа у Т'Кар/Т’Кар/Т`Кар -> Тэк+ар", ap_test.count("Тэк+ар") == 3, ap_test)
check("Утверждённые ударения применены", "Жиллим+ан" in ap_test and "Т+изка" in ap_test and "Малкад+ор" in ap_test and "Мех+аникум" in ap_test and "Мех+аникус" in ap_test, ap_test)
q_fixed = qwen_text.fix_stressed("Омегон и Категория", "Омег+он и Катег+ория")
check("BPE-защита Qwen3-TTS снимает '+' с Омег+он и Катег+ория", "Омегон" in q_fixed and "Категория" in q_fixed, q_fixed)

print("=== 6. Разрешение тёзок в Roster (два разных Амона) ===")
r = Roster()
r.add("Амон (Тысяча Сынов)", "male", [])
r.add("Амон (Кустодес)", "male", [])
check("Оба Амона хранятся раздельно в Roster", "Амон (Тысяча Сынов)" in r.chars and "Амон (Кустодес)" in r.chars, list(r.chars.keys()))
check("Голое 'амон' помечено как ambiguous_aliases", "амон" in r.ambiguous_aliases, str(r.ambiguous_aliases))
check("resolve('Амон (Кустодес)') не перенаправляется на Тысячу Сынов", r.resolve("Амон (Кустодес)") == "Амон (Кустодес)")


print("=== 7. v0.9.20 регрессионные тесты (5 багов из verify_v0919) ===")
def _test_v0920_fixes():
    import re, yaml
    from src.parser_fb2 import _extract_xml_text, _clean_text
    from src.parser_txt import segment_paragraph
    from src import stress as _st
    from src.stress import mark_vse
    from src.yoficator import yoficate
    from src.llm_dialog_tagger import Roster, explicit_speakers, _scene_namesake_warnings
    from lxml import etree

    # 1. Гора != Хоруса, крута/круты без +, Т’Кар -> Тэк+ар, Слаанешь -> Слаан+еш
    f_wh = _st.load_forms(None, "", universe="warhammer40k")
    s_wh = _st.load_sayings(None, "", universe="warhammer40k")
    s_gora = _st.apply_sayings(_st.apply("Величественная Гора на Агхору, тропа крута, склоны круты.", f_wh), s_wh)
    check("v0920 Гора не Хоруса", "Хоруса" not in s_gora and "Гора" in s_gora, s_gora)
    check("v0920 крута/круты без +", "кр+ута" not in s_gora and "кр+уты" not in s_gora, s_gora)
    s_tkar = _st.apply_sayings(_st.apply("Фозис Т’Кар, Т'Кар и Т`Кар против Слаанешь.", f_wh), s_wh)
    check("v0920 Т’Кар -> Тэк+ар (все 3 апострофа)", s_tkar.count("Тэк+ар") == 3, s_tkar)
    check("v0920 Слаанешь -> Слаан+еш", "Слаан+еш" in s_tkar and "Слаан+ешь" not in s_tkar, s_tkar)

    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "universes", "warhammer40k.canon.yaml"), encoding="utf-8") as f:
        ydata = yaml.safe_load(f)
    seen_norm = set()
    dups = []
    for t in ydata.get("terms", []):
        k = re.sub(r"[\x27\u2019`]", "'", t.get("word", "")).lower()
        if k in seen_norm:
            dups.append(k)
        seen_norm.add(k)
    check("v0920 нет дублей апострофов в canon.yaml", not dups, str(dups))

    # 2. Пробел после сноски между двумя <emphasis>
    xml_p = etree.fromstring(
        b'<p><emphasis>\xd0\xa2\xd0\xb5\xd1\x80\xd1\x80\xd1\x8b.</emphasis>'
        b'<a type="note">[1]</a>'
        b'<emphasis>\xd0\x92\xd0\xb5\xd1\x80\xd0\xbe\xd1\x8f\xd1\x82\xd0\xbd\xd0\xbe</emphasis></p>'
    )
    ex1 = _clean_text(_extract_xml_text(xml_p))
    check("v0920 сноска между <emphasis> Терры. Вероятно", ex1 == "Терры. Вероятно", ex1)
    ex2 = _clean_text("из-за Ормузда,и отчасти 004.M31 и 3.14, т.е. ok.ru")
    check("v0920 Ормузда, и + защита 004.M31/3.14/т.е./ok.ru",
          "Ормузда, и" in ex2 and "004.M31" in ex2 and "3.14" in ex2 and "т.е." in ex2 and "ok.ru" in ex2, ex2)

    # 4. Ёфикатор: не о чем / не в чем + 3 FP mark_vse
    y_neg = yoficate("Волноваться не о чем, упрекнуть не в чем, не на чем, не с чем, не при чем. Но о чем речь и ни в чем?")
    check("v0920 не о чем / не в чем остаются с е",
          "не о чем" in y_neg and "не в чем" in y_neg and "не на чем" in y_neg and "не с чем" in y_neg and "не при чем" in y_neg, y_neg)
    check("v0920 о чём / ни в чём получают ё", "о чём" in y_neg and "ни в чём" in y_neg, y_neg)

    for label, phrase in [
        ("они все снаружи", "Я думал, они все снаружи остались."),
        ("не все ещё улетели", "Значит, не все ещё улетели."),
        ("все выше званием", "А все выше званием могли и не существовать."),
    ]:
        y_res = mark_vse(yoficate(phrase))
        check(f"v0920 {label} != всё", "всё" not in y_res.lower(), y_res)

    # 5. Ремарка внутри кавычек-ёлочек + тёзки + явная ремарка Хаэдо
    segs, _ = segment_paragraph("«Неприкасаемые, - раздался в его мозгу голос, сохранивший знакомые модуляции. - Могущественные, но не слишком»")
    check("v0920 сплит ремарки в ёлочках",
          len(segs) == 3 and segs[0]["type"] == "dialogue" and segs[1]["type"] == "narrator" and segs[2]["type"] == "dialogue",
          str([(s["type"], s["text"]) for s in segs]))

    r2 = Roster()
    r2.add("Амон", "male", ["капитан Девятого братства", "советник Магнуса"])
    r2.add("Амон (Кустодес)", "male", ["Амон Тауромах"])
    check("v0920 тёзки Амон и Амон (Кустодес) не сливаются",
          "Амон" in r2.chars and "Амон (Кустодес)" in r2.chars, str(list(r2.chars.keys())))

    mini = [
        {"type": "dialogue", "pid": 1, "speaker": "Амон (Кустодес)", "gender": "male", "text": "- Охрана Императора."},
        {"type": "narrator", "pid": 1, "speaker": "narrator", "text": "осторожно ответил Амон."},
        {"type": "dialogue", "pid": 2, "speaker": "Магнус", "gender": "male", "text": "- Система идентифицировала метки,"},
        {"type": "narrator", "pid": 2, "speaker": "narrator", "text": "сказал Хаэдо."},
    ]
    explicit_speakers(mini, r2)
    check("v0920 осторожно ответил Амон не сбивает Амон (Кустодес)",
          mini[0]["speaker"] == "Амон (Кустодес)", mini[0]["speaker"])
    check("v0920 сказал Хаэдо создаёт и назначает Хаэдо",
          mini[2]["speaker"] == "Хаэдо" and "Хаэдо" in r2.chars, mini[2]["speaker"])

    warns = _scene_namesake_warnings(
        "Ты носишь древнее имя, Амон. Так же зовут моего адъютанта.", r2, {}
    )
    check("v0920 детектор тёзок в сцене", bool(warns), str(warns))

_test_v0920_fixes()


print("=== 8. v0.9.21: контекстные Гор/круты, Глава 1 -> первая, чистые aliases у тёзок ===")
def _test_v0921_fixes():
    from src import stress as _st
    from src.text_normalizer import normalize_text_for_speech
    from src.llm_dialog_tagger import Roster

    # Контекстный Гор -> Хорус (только в книге со старым переводом без Хорус, без географии)
    f_gor = _st.detect_universe_book_flags("Воитель Гор возглавил Сыны Гора в Ересь Гора.", "warhammer40k")
    f_hor = _st.detect_universe_book_flags("Воитель Гор и Хорус Луперкаль.", "warhammer40k")
    f_ts  = _st.detect_universe_book_flags("На планете Агхору стояла величественная Гора.", "warhammer40k")
    check("v0921 флаг horus_as_gor в старом переводе", f_gor.get("horus_as_gor") is True, str(f_gor))
    check("v0921 флаг horus_as_gor выключен если есть Хорус", f_hor.get("horus_as_gor") is False, str(f_hor))
    check("v0921 флаг horus_as_gor выключен в Тысяче Сынов", f_ts.get("horus_as_gor") is False, str(f_ts))

    out_gor = _st.apply_universe_contextual(
        "Воители Гора шли вперёд. Гор кивнул. Величественная Гора была осью мира. Гора возвышалась. На Горе лежал снег. Горе побеждённым!",
        "warhammer40k", f_gor
    )
    check("v0921 Гор->Хорус с защитой географии",
          "Воители Хоруса" in out_gor and "Хорус кивнул" in out_gor
          and "Величественная Гора была" in out_gor and "Гора возвышалась" in out_gor
          and "На Горе лежал" in out_gor and "Горе побеждённым" in out_gor, out_gor)

    # Контекстные круты/крута (только с маркерами Тау/крутов и без тропа/склоны)
    f_kr = _st.detect_universe_book_flags("Наёмники тау и отряд крутов под командой шас'о.", "warhammer40k")
    f_nokr = _st.detect_universe_book_flags("Тропа крута, склоны круты.", "warhammer40k")
    check("v0921 флаг has_kroot с Тау", f_kr.get("has_kroot") is True and f_nokr.get("has_kroot") is False)
    out_kr = _st.apply_universe_contextual("Круты налетели, крута убили. Но тропа крута и склоны круты.", "warhammer40k", f_kr)
    check("v0921 круты/крута контекстно",
          "Кр+уты налетели, кр+ута убили" in out_kr and "тропа крута и склоны круты" in out_kr, out_kr)

    # Глава 1 / Глава 4 -> женское порядковое
    ch1 = normalize_text_for_speech("Глава 1. ГОРА")
    ch4 = normalize_text_for_speech("Глава 4. ПРИГОВОР")
    check("v0921 Глава 1 -> Глава первая", "Глава первая" in ch1, ch1)
    check("v0921 Глава 4 -> Глава четвёртая", "Глава четвёртая" in ch4, ch4)

    # У Амон (Кустодес) в aliases нет голого «Амон»
    r3 = Roster()
    r3.add("Амон", "male", ["капитан Девятого братства"])
    r3.add("Амон (Кустодес)", "male", ["Амон", "кустодий"])
    check("v0921 голое Амон не попало в aliases Амон (Кустодес)",
          "Амон" not in r3.chars["Амон (Кустодес)"]["aliases"] and "амон" in r3.ambiguous_aliases,
          str(r3.chars["Амон (Кустодес)"]["aliases"]))

_test_v0921_fixes()


print("=== 9. v0.9.22: # авто в словаре серии не перебивает словарь вселенной (Агхору) ===")
def _test_v0922_auto_vs_universe():
    import tempfile
    from src import stress as _st

    # Живой тест с временным файлом книги: # авто не перебивает Агх+ору из warhammer40k, а ручная запись перебивает
    with tempfile.TemporaryDirectory() as td:
        fake_book = os.path.join(td, "test_book.fb2")
        open(fake_book, "w").close()
        _st.write_text(fake_book, "Агхору = +Агхору    # авто, 100 раз\n")
        f_auto = _st.load_forms(fake_book, "", universe="warhammer40k")
        out_auto = _st.apply("Солнце Агхору.", f_auto)
        check("v0922 # авто в книге не перебивает Агх+ору вселенной", out_auto == "Солнце Агх+ору.", out_auto)

        _st.write_text(fake_book, "Агхору = +Агхору\n")
        f_man = _st.load_forms(fake_book, "", universe="warhammer40k")
        out_man = _st.apply("Солнце Агхору.", f_man)
        check("v0922 ручная правка без # авто перебивает словарь вселенной", out_man == "Солнце +Агхору.", out_man)

_test_v0922_auto_vs_universe()


print("=== 10. v0.9.23: канон Ангрон/Газгкулл, валидация битого кэша WAV, атомарная запись, короткие ремарки ===")
def _test_v0923_stability_and_speed():
    import tempfile
    import numpy as np
    import soundfile as sf
    from src import stress as _st
    from src.tts_engine import TTSEngine
    from src.asr_guard import Guard as ASRGuard

    # 1. Канон Ангрон -> +Ангрон, Газгкулл / Газкулл -> Г+азгкулл / Г+азкулл
    f_wh = _st.load_forms(None, "", universe="warhammer40k")
    s_ag = _st.apply("Ангрон, Газгкулл и Газкулл шли в бой.", f_wh)
    check("v0923 Ангрон -> +Ангрон", "+Ангрон" in s_ag, s_ag)
    check("v0923 Газгкулл/Газкулл -> Г+азгкулл/Г+азкулл", "Г+азгкулл" in s_ag and "Г+азкулл" in s_ag, s_ag)

    # 2. _cache_ok отбрасывает и удаляет битые 0-байтные / не-RIFF WAV, но пропускает валидный WAV
    with tempfile.TemporaryDirectory() as td:
        bad0 = os.path.join(td, "zero.wav")
        open(bad0, "wb").close()
        check("v0923 _cache_ok бракует 0-байтный WAV", not TTSEngine._cache_ok(bad0) and not os.path.exists(bad0))

        bad_hdr = os.path.join(td, "garbage.wav")
        with open(bad_hdr, "wb") as f:
            f.write(b"NOT_A_WAV_HEADER" * 100)
        check("v0923 _cache_ok бракует битый заголовок", not TTSEngine._cache_ok(bad_hdr) and not os.path.exists(bad_hdr))

        good_wav = os.path.join(td, "good.wav")
        sf.write(good_wav, np.zeros(4800, dtype=np.float32), 48000)
        check("v0923 _cache_ok принимает валидный WAV", TTSEngine._cache_ok(good_wav))

        # 3. Атомарная запись .asr (без .tmp хвостов)
        ASRGuard.mark(good_wav, "привет", [])
        check("v0923 ASRGuard.mark пишет атомарно без .tmp",
              os.path.exists(good_wav + ".asr") and not os.path.exists(good_wav + ".asr.tmp"))

    # 4. Ультракороткие ремарки (<1.35 с) не вызывают шумный ECAPA, но строго ловят обрыв конца
    eng = TTSEngine.__new__(TTSEngine)
    eng.sample_rate = 48000
    ecapa_called = [0]
    eng._timbre_sims = lambda *a, **k: (ecapa_called.__setitem__(0, ecapa_called[0] + 1) or ({}, {}))
    eng._ref_f0 = lambda v: 110.0
    eng._median_f0 = lambda x, sr, v: 115.0
    eng.voice_info = lambda v: {}
    short_clean = np.zeros(int(48000 * 1.0), dtype=np.float32)
    short_clean[:20000] = 0.05
    probs_short = eng._qwen_problems(short_clean, "wtc_narrator", book_f0=110.0, text="расслышал Лемюэль.")
    check("v0923 ультракороткая ремарка не гоняет шумный ECAPA", ecapa_called[0] == 0 and not probs_short, str((ecapa_called[0], probs_short)))

    short_cut = np.full(int(48000 * 1.0), 0.3, dtype=np.float32)
    probs_cut = eng._qwen_problems(short_cut, "wtc_narrator", book_f0=110.0, text="Нет.")
    check("v0923 ультракороткая ремарка строго ловит обрыв конца", any(p == "обрыв конца" for p, _ in probs_cut), str(probs_cut))

_test_v0923_stability_and_speed()

print(f"\nИТОГ: {passed} OK, {failed} FAIL")
sys.exit(1 if failed else 0)
