"""
Регрессионные тесты v0.9.11-v0.9.13 по итогам полного аудита аудиокниги «Магнус Красный».
Запуск: venv/bin/python3 tests/check_v0913_audit_fixes.py
"""
import os
import shutil
import sys
import tempfile

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import (
    asr_guard,
    homographs,
    parser_fb2,
    parser_txt,
    qwen_text,
    stress,
    text_normalizer as tn,
    text_utils,
    voice_fx,
)
from src.assembler import AudioAssembler
from src.llm_dialog_tagger import Roster

errors = []
ok_count = 0


def check(cond: bool, msg: str) -> None:
    global ok_count
    if cond:
        ok_count += 1
        print(f"  [ OK ] {msg}")
    else:
        errors.append(msg)
        print(f"  [FAIL] {msg}")


def test_stage1_linguistics_and_qwen_text() -> None:
    print("1. Этап 1 (v0.9.11): лингвистика, словари, mark_vse, qwen_text")
    # 1a. по-своему / по-моему / по-твоему + Тем не менее + Всё уже в порядке
    h = homographs.mark_context("Он делает по-своему, а к своему другу пошел иначе.")
    check("по-св+оему" in h and "своем+у" in h, f"homographs по-своему vs своему: {h!r}")
    c1 = text_utils.clean_for_tts("По-своему, по-моему, по-твоему. Тем не менее, чем угодно. Всё уже в порядке.")
    check("По-св+оему" in c1 and "по-м+оему" in c1 and "по-тв+оему" in c1, f"наречия по-*: {c1!r}")
    check("Т+ем не менее" in c1 and "ч+ем угодно" in c1, f"без ложной ё: {c1!r}")
    check("+уже" not in c1, f"'Всё уже в порядке' без '+уже': {c1!r}")

    # 1b. mark_vse на всех 9 случаях из аудита
    vse_cases = [
        ("Все вокс-системы отключены.", "Вс+е вокс-системы отключены."),
        ("Большинство, не все.", "Большинство, не вс+е."),
        ("Вы все тут.", "Вы вс+е тут."),
        ("Они все здесь.", "Они вс+е здесь."),
        ("Они все равны.", "Они вс+е равны."),
        ("Все, кроме неё.", "Вс+е, кроме неё."),
        ("Так говорят все.", "Так говорят вс+е."),
        ("И все в столице умрут.", "И вс+е в столице умрут."),
        ("Через все Исчисления.", "Через вс+е Исчисления."),
    ]
    for src, want in vse_cases:
        got = stress.mark_vse(src)
        check(got == want, f"mark_vse({src!r}) -> {got!r}")

    # 1c. BPE-защита Qwen (безопасн*, категори*) + склейка аббревиатур + твёрдое э у Терры
    fx = qwen_text.fix_stressed(
        "Категория девять. Это безопасное место безопасности. По-своему.",
        "Катег+ория д+евять. +Это безоп+асное м+есто безоп+асности. П+о-своем+у.",
    )
    check("Категория " in fx and "безопасное " in fx and "безопасности." in fx and "По-св+оему." in fx,
          f"qwen_text.fix_stressed: {fx!r}")
    qp = qwen_text.prepare("Броня бэ-тэ-+эр, пэ-вэ-+о, э-эм-+и, эс-зэ-+у на Т+ерре и терр+анский флот.")
    check("бэтэ+эр" in qp and "пэвэ+о" in qp and "эм+и" in qp and "эсзэ+у" in qp and "Т+эрре" in qp and "тэрр+анский" in qp,
          f"qwen_text.prepare: {qp!r}")

    # 1d. Словари WH40k + слэши в заголовках
    forms = stress.load_forms(None, "", universe="warhammer40k")
    say = stress.load_sayings(None, "", universe="warhammer40k")
    s_wh = stress.apply_sayings(stress.apply("Азек, Астартес, Т’Кар, М’элтан, СЗУ, ГМО, Жаррукин, Атхарва, Давин.", forms), say)
    check("+Азэк" in s_wh and "Аст+артэс" in s_wh and "Тэк+ар" in s_wh and "М+элтан" in s_wh and "Жаррук+ин" in s_wh and "Атх+арва" in s_wh,
          f"WH40k словарь: {s_wh!r}")
    hd = tn.spoken_heading("1. Жаррукин/Повелитель Сынов/Железный владыка")
    check("Жаррукин. Повелитель Сынов. Железный владыка" in hd, f"spoken_heading слэши: {hd!r}")


def test_stage2_audio_asr_thoughts_jingles() -> None:
    print("2. Этап 2 (v0.9.12): asr_guard концовки, фильтр мыслей, джинглы, фейды FX")
    # 2a. asr_guard ловит обрыв/пропуск коротких последних слов
    for ref, hyp in [
        ("Тяжелые шлемы скрывали лицо.", "Тяжелые шлемы скрывали."),
        ("Он стер пот со лба.", "Он стер пот со."),
        ("Это правда, сказал он.", "Это правда, сказал."),
        ("Они смотрели на Астартес.", "Они смотрели на Аста."),
    ]:
        drops = asr_guard.find_drops(ref, hyp)
        check(bool(drops), f"asr_guard поймал обрыв конца ({ref!r} vs {hyp!r}): {drops}")
    check(not asr_guard.find_drops("Он открыл тяжелую дверь.", "Он открыл тяжелую дверь."),
          "asr_guard без ложных срабатываний на чистой фразе")

    # 2b. Слышимый фильтр мыслей (удлиняет хвост ревербом и реально меняет АЧХ)
    asm = AudioAssembler()
    sr = asm.sample_rate
    t = np.linspace(0, 0.8, int(sr * 0.8), dtype=np.float32)
    dry = 0.2 * (np.sin(2 * np.pi * 120 * t) + np.sin(2 * np.pi * 900 * t) + np.sin(2 * np.pi * 7500 * t)).astype(np.float32)
    th = asm._apply_thought_effect(dry)
    check(len(th) > len(dry) and float(np.sqrt(np.mean(th[:len(dry)] ** 2))) < float(np.sqrt(np.mean(dry ** 2))),
          f"фильтр мыслей активен (len {len(dry)}->{len(th)})")

    # 2c. Дедупликация джинглов на 3 подряд заголовках (титульник)
    tmp = tempfile.mkdtemp(prefix="lenin_t0913_jng_")
    try:
        p1 = os.path.join(tmp, "p1.wav")
        sf.write(p1, 0.1 * np.sin(2 * np.pi * 220 * t), sr, subtype="PCM_16")
        entries = [
            {"part_id": 1, "filepath": p1, "voice": "wtc_narrator", "type": "chapter_title", "text": "Титул 1", "pid": 1},
            {"part_id": 2, "filepath": p1, "voice": "wtc_narrator", "type": "chapter_title", "text": "Титул 2", "pid": 2},
            {"part_id": 3, "filepath": p1, "voice": "wtc_narrator", "type": "chapter_title", "text": "Титул 3", "pid": 3},
            {"part_id": 4, "filepath": p1, "voice": "wtc_narrator", "type": "narrator", "text": "Текст книги.", "pid": 4},
        ]
        res_none = asm.assemble(entries, os.path.join(tmp, "no_j"), export_format="mp3", jingle_style="none")
        res_cl = asm.assemble(entries, os.path.join(tmp, "with_j"), export_format="mp3", jingle_style="classic")
        diff_s = res_cl["duration_sec"] - res_none["duration_sec"]
        # 1 джингл classic длится ~2-5 с; 3 джингла дали бы > 8 с
        check(0.5 < diff_s < 7.0, f"3 подряд заголовка получили 1 джингл, а не 3 (+{diff_s:.2f} с)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 2d. voice_fx.finish() делает плавный фейд на краях
    y_fx = voice_fx.finish(np.full(sr, 0.3, dtype=np.float64), np.full(sr, 0.3, dtype=np.float64))
    check(abs(float(y_fx[0])) < 1e-4 and abs(float(y_fx[-1])) < 1e-4,
          f"voice_fx.finish() обнуляет края против щелчков (start={y_fx[0]:.6f}, end={y_fx[-1]:.6f})")


def test_stage3_parser_ocr_and_fuzzy_roster() -> None:
    print("3. Этап 3 (v0.9.13): парсер тире/кавычек, санитайзер FB2, опечатки имён")
    # 3a. Вставное тире внутри реплики (в т. ч. «куски металла») не рвет речь, а редкие глаголы-ремарки отделяются!
    for s_dash in (
        "- Да, то, что сотворили здесь, - мерзко, чудовищно, совершенно безнравственно.",
        "- Частично сгнившую ткань - вероятно, обрывки мундиров, - куски металла и обломки механизмов.",
    ):
        segs_d = parser_txt._parse_paragraph(s_dash)
        check(len(segs_d) == 1 and segs_d[0]["type"] == "dialogue",
              f"тире внутри реплики осталось речью: {segs_d}")
    for s_rem in (
        "- Что ж, ладно, - смирился Ариман, направляя разум в Исчисления.",
        "- Могу дать его, - заявил Железный Воин.",
        "- ...то готов пожертвовать чем угодно, - окончил Магнус.",
    ):
        segs_r = parser_txt._parse_paragraph(s_rem)
        check(len(segs_r) == 2 and segs_r[0]["type"] == "dialogue" and segs_r[1]["type"] == "narrator",
              f"ремарка с редким глаголом отделена рассказчику: {segs_r}")

    # 3b. Пропущенное открывающее тире в FB2 восстанавливается как прямая речь
    s_miss = "Какое из них? - уточнил Магнус."
    segs_m = parser_txt._parse_paragraph(s_miss)
    check(len(segs_m) == 2 and segs_m[0]["type"] == "dialogue" and segs_m[1]["type"] == "narrator",
          f"пропущенное открывающее тире восстановлено: {segs_m}")

    # 3c. Одиночные слова и названия в кавычках остаются за рассказчиком
    for narr_q in [
        "На его защиту обрушилась волна монологов - устоять было просто: «думы» людей напоминали тявканье.",
        "«Претор» взревел и дал залп по позициям врага.",
        "Он выпустил из хватки труп и детали «Носорога». На руины просыпался блестящий металлический град.",
    ]:
        sq = parser_txt._parse_paragraph(narr_q)
        check(all(x["type"] == "narrator" for x in sq), f"кавычки в авторском тексте остались за рассказчиком: {sq}")

    # 3d. Санитайзер переносов и оторванных букв FB2 (не ломает нормальные дефисы!)
    ocr_in = "Боец видел культи-ста и примарх а, кто-то вышел из-под вокс-системы Шай-Тан."
    ocr_out = parser_fb2._fix_ocr_breaks(ocr_in)
    check("культиста" in ocr_out and "примарха" in ocr_out
          and "кто-то" in ocr_out and "из-под" in ocr_out and "вокс-системы" in ocr_out and "Шай-Тан" in ocr_out,
          f"OCR-санитайзер FB2: {ocr_out!r}")

    # 3e. Нечеткая склейка опечаток имён и запрет 'сущность'/'создание'
    r = Roster()
    r.add("Кидомор Форрикс", "male", ["Форрикс"])
    r.add("Астинь Эшколь", "female", [])
    r.add("Шай-Тан", "male", ["сущность", "создание"])
    check(r.resolve("Кимодор") == "Кидомор Форрикс", f"Кимодор -> {r.resolve('Кимодор')}")
    check(r.resolve("Аштинь") == "Астинь Эшколь", f"Аштинь -> {r.resolve('Аштинь')}")
    check(r.resolve("Асгинь") == "Астинь Эшколь", f"Асгинь -> {r.resolve('Асгинь')}")
    check("сущность" not in r.alias and "создание" not in r.alias,
          "общие слова 'сущность'/'создание' не попали в r.alias")


if __name__ == "__main__":
    test_stage1_linguistics_and_qwen_text()
    test_stage2_audio_asr_thoughts_jingles()
    test_stage3_parser_ocr_and_fuzzy_roster()
    print(f"\nИтого: {ok_count} OK, {len(errors)} FAIL")
    if errors:
        print("ОШИБКИ:", errors)
        sys.exit(1)
