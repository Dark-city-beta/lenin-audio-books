"""
Регрессионные тесты v0.9.8 (устойчивость синтеза, заголовки глав, V3-тейки, импорт, бот).
Запуск: venv/bin/python3 tests/check_v098_hardening.py
"""
import glob
import json
import os
import shutil
import sys
import tempfile

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from src import book_import, text_normalizer as tn, tts_engine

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


def test_transient_retry_and_final_pass() -> None:
    print("1. Автоповторы и финальный проход доозвучки в tts_engine.py")
    tmp = tempfile.mkdtemp(prefix="lenin_t098_retry_")
    try:
        good_wav = os.path.join(tmp, "good.wav")
        sr = 48000
        t = np.linspace(0, 0.5, int(sr * 0.5), dtype=np.float32)
        sf.write(good_wav, 0.15 * np.sin(2 * np.pi * 220 * t), sr, subtype="PCM_16")

        # 1a. Разовая 500-ошибка -> восстанавливается на 2-й попытке, тишины нет
        eng = tts_engine.TTSEngine(synth="silero")
        calls = {"n": 0}

        def flaky_once(text, voice):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("ESpeech: 500 transient glitch")
            return good_wav, voice, False

        eng.render_line = flaky_once
        out_dir = os.path.join(tmp, "p1")
        parts = eng.generate_audio_for_script(
            [{"part_id": 1, "speaker": "Герой", "voice": "wtc_geralt", "type": "dialogue", "text": "Проверка повтора."}],
            parts_dir=out_dir,
        )
        rms = float(np.sqrt(np.mean(sf.read(parts[0]["filepath"], dtype="float32")[0] ** 2)))
        check(calls["n"] == 2 and eng.last_errors == 0 and rms > 0.05,
              f"разовая ошибка повторена без тишины (calls={calls['n']}, errors={eng.last_errors}, rms={rms:.3f})")

        # 1b. Отказ на всех быстрых повторах (3 попытки) -> спасает финальный проход (4-я попытка)
        calls2 = {"n": 0}

        def flaky_until_final(text, voice):
            calls2["n"] += 1
            if calls2["n"] <= config.LINE_RETRY_COUNT + 1:
                raise RuntimeError("ESpeech: 500 busy GPU")
            return good_wav, voice, False

        eng.render_line = flaky_until_final
        out_dir2 = os.path.join(tmp, "p2")
        parts2 = eng.generate_audio_for_script(
            [{"part_id": 2, "speaker": "Герой", "voice": "wtc_geralt", "type": "dialogue", "text": "Финальный дожим."}],
            parts_dir=out_dir2,
        )
        rms2 = float(np.sqrt(np.mean(sf.read(parts2[0]["filepath"], dtype="float32")[0] ** 2)))
        check(calls2["n"] == config.LINE_RETRY_COUNT + 2 and eng.last_errors == 0 and rms2 > 0.05,
              f"финальный проход доозвучки спас реплику (calls={calls2['n']}, errors={eng.last_errors}, rms={rms2:.3f})")

        # 1c. Неисправимый отказ на всех попытках -> честно фиксирует last_errors=1 и пишет тишину 1 с
        calls3 = {"n": 0}

        def always_fail(text, voice):
            calls3["n"] += 1
            raise RuntimeError("permanent synthesis error")

        eng.render_line = always_fail
        out_dir3 = os.path.join(tmp, "p3")
        parts3 = eng.generate_audio_for_script(
            [{"part_id": 3, "speaker": "Герой", "voice": "wtc_geralt", "type": "dialogue", "text": "Постоянный сбой."}],
            parts_dir=out_dir3,
        )
        rms3 = float(np.sqrt(np.mean(sf.read(parts3[0]["filepath"], dtype="float32")[0] ** 2)))
        check(calls3["n"] == config.LINE_RETRY_COUNT + 2 and eng.last_errors == 1 and rms3 == 0.0,
              f"постоянный сбой после всех повторов дает last_errors=1 (calls={calls3['n']}, rms={rms3:.3f})")

        # 1d. ESpeechUnavailable немедленно прерывает сборку без повторов
        calls4 = {"n": 0}

        def dead_server(text, voice):
            calls4["n"] += 1
            raise tts_engine.ESpeechUnavailable("laptop offline")

        eng.render_line = dead_server
        raised = False
        try:
            eng.generate_audio_for_script(
                [{"part_id": 4, "speaker": "Герой", "voice": "wtc_geralt", "type": "dialogue", "text": "Нет сети."}],
                parts_dir=os.path.join(tmp, "p4"),
            )
        except tts_engine.ESpeechUnavailable:
            raised = True
        check(raised and calls4["n"] == 1, f"ESpeechUnavailable сразу останавливает сборку (calls={calls4['n']})")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_roman_chapter_headings() -> None:
    print("2. Согласование рода римских глав и слов с ударением '+'")
    cases = [
        ("Глава I. Пролог", "Гл+ава первая. Пролог"),
        ("Глава II. Машины и орки", "Гл+ава вторая. Машины и орки"),
        ("Глава IV. Осада", "Гл+ава четвёртая. Осада"),
        ("Часть II. Финал", "Часть вторая. Финал"),
        ("Книга III", "Книга третья"),
    ]
    tmp = tempfile.mkdtemp(prefix="lenin_t098_head_")
    try:
        good_wav = os.path.join(tmp, "ok.wav")
        sf.write(good_wav, np.zeros(4800, dtype=np.float32), 48000, subtype="PCM_16")
        eng = tts_engine.TTSEngine(synth="silero")
        seen = []

        def capture(cleaned_text, voice):
            seen.append(cleaned_text)
            return good_wav, voice, False

        eng.render_line = capture
        script = [
            {"part_id": i, "speaker": "Рассказчик", "voice": "eugene", "type": "chapter_title", "text": src}
            for i, (src, _) in enumerate(cases, 1)
        ]
        eng.generate_audio_for_script(script, parts_dir=os.path.join(tmp, "parts"))
        for (src, expected), got in zip(cases, seen):
            check(got == expected, f"заголовок '{src}' -> '{got}' (ожидалось '{expected}')")

        # Прямая проверка text_normalizer при уже проставленном '+'
        got_plus = tn.normalize_text_for_speech("Гл+ава I. Пролог")
        check(got_plus == "Гл+ава первая. Пролог", f"normalize('Гл+ава I. Пролог') -> '{got_plus}'")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_v3_voice_takes_exist() -> None:
    print("3. Целостность WAV-файлов во всех V3-карточках data/voices/*.json")
    vdir = os.path.join(ROOT, "data", "voices")
    ref_dir = os.path.join(ROOT, "assets", "voices_ref")
    if not os.path.isdir(vdir):
        check(True, "каталог data/voices отсутствует (CI/чистый клон)")
        return
    missing = []
    checked = 0
    for path in sorted(glob.glob(os.path.join(vdir, "*.json"))):
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
        for tk in doc.get("takes") or []:
            wav = tk.get("wav")
            if not wav:
                continue
            checked += 1
            full = wav if os.path.isabs(wav) else os.path.join(ref_dir, wav)
            if not os.path.exists(full):
                missing.append(f"{os.path.basename(path)}:{tk.get('id')}->{wav}")
    check(not missing, f"все {checked} V3-тейков ссылаются на существующие WAV (битых: {missing})")


def test_bot_live_narrator_default() -> None:
    print("4. Живой Qwen-рассказчик по умолчанию в bot.py")
    import bot
    st = bot._default_state()
    narr = st["narrator"]
    info = config.VOICE_CATALOG.get(narr, {})
    check(bool(info.get("qwen")) and info.get("subgroup") not in ("silero", "silero_cis"),
          f"bot._default_state()['narrator'] = '{narr}' (qwen={info.get('qwen')}, subgroup={info.get('subgroup')})")


def test_book_import_creates_dirs() -> None:
    print("5. Автосоздание input_dir/output_dir в book_import.import_book()")
    tmp = tempfile.mkdtemp(prefix="lenin_t098_imp_")
    try:
        src_txt = os.path.join(tmp, "sample.txt")
        with open(src_txt, "w", encoding="utf-8") as f:
            f.write("Глава 1. Начало пути\n\nПривет, старый друг, сказал Иван и уверенно открыл тяжелую дверь.\n")
        in_dir = os.path.join(tmp, "nested", "input")
        out_dir = os.path.join(tmp, "nested", "output")
        res = book_import.import_book(src_txt, in_dir, out_dir)
        check(os.path.exists(res["path"]) and os.path.isdir(out_dir),
              f"import_book сам создал папки и сохранил {os.path.basename(res['path'])}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_transient_retry_and_final_pass()
    test_roman_chapter_headings()
    test_v3_voice_takes_exist()
    test_bot_live_narrator_default()
    test_book_import_creates_dirs()
    print(f"\nИтого: {ok_count} OK, {len(errors)} FAIL")
    if errors:
        print("ОШИБКИ:", errors)
        sys.exit(1)
