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
check("Все 3 вида апострофа у Т'Кар/Т’Кар/Т`Кар -> Ткар", ap_test.count("Ткар") == 3, ap_test)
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

print(f"\nИТОГ: {passed} OK, {failed} FAIL")
sys.exit(1 if failed else 0)
