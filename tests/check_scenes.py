"""Разрывы сцен, заголовки FB2, ограничитель пиков: venv/bin/python3 tests/check_scenes.py"""
import contextlib
import io
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np

import config
from src.assembler import AudioAssembler
from src.parser_fb2 import parse_fb2
from src.parser_txt import parse_txt
from src.role_assigner import assign_roles

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


def roles(paras):
    with contextlib.redirect_stdout(io.StringIO()):
        return assign_roles(paras, narrator_voice="ru_alexandr", excluded_voices=[], aliases={})


tmp = tempfile.mkdtemp(prefix="lb_check_")
try:
    # 1. TXT: «* * *» не читается вслух, а начинает новую сцену
    txt = os.path.join(tmp, "Проба.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("Глава 1\n\n  Иван вошёл в комнату.\n  — Привет, — сказал Иван.\n\n"
                "* * *\n\n  Утром Мария проснулась.\n  — Кто здесь? — спросила она.\n")
    s = roles(parse_txt(txt))
    check([e["text"] for e in s if e.get("scene_start")] == ["Утром Мария проснулась."],
          "TXT: после «* * *» новая сцена")
    check(not any("*" in e["text"] for e in s), "TXT: разделитель не читается вслух")

    # 2. FB2: строки заголовка через точку; подзаголовок читается и отделяет сцену;
    #    пустая строка между сценами это разрыв, а после каждого абзаца это вёрстка
    def fb2(body):
        return ('<?xml version="1.0" encoding="utf-8"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                '<description><title-info><book-title>Проба</book-title></title-info></description>'
                f'<body><section><title><p>Иван Петров</p><p>Проба пера</p></title>{body}</section></body></FictionBook>')

    path = os.path.join(tmp, "Проба.fb2")
    paras = "".join(f"<p>Абзац номер {i}.</p>" for i in range(1, 9))
    with open(path, "w", encoding="utf-8") as f:
        f.write(fb2(paras + "<empty-line/><p>Новая сцена.</p><subtitle>Год спустя</subtitle><p>Последний абзац.</p>"))
    s = roles(parse_fb2(path))
    check(s[0]["text"] == "Иван Петров. Проба пера", f"FB2: заголовок через точку ({s[0]['text']!r})")
    check([e["text"] for e in s if e.get("scene_start")] == ["Новая сцена.", "Год спустя", "Последний абзац."],
          "FB2: пустая строка и подзаголовок начинают сцену")
    check(any(e["text"] == "Год спустя" and e["type"] == "narrator" for e in s), "FB2: подзаголовок читает рассказчик")

    with open(path, "w", encoding="utf-8") as f:
        f.write(fb2("".join(f"<p>Абзац номер {i}.</p><empty-line/>" for i in range(1, 13))))
    s = roles(parse_fb2(path))
    check(not any(e.get("scene_start") for e in s), "FB2: пустая строка после каждого абзаца не разрыв сцены")

    # 3. Ограничитель: пик ложится на потолок, остальная фраза не тише
    a = AudioAssembler()
    sr = a.sample_rate
    t = np.arange(sr * 2) / sr
    x = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    x[sr // 2: sr // 2 + 200] *= 3.0  # короткий выброс до 0.9
    y = a._limit(x)
    check(float(np.abs(y).max()) <= a.max_peak + 1e-6, f"ограничитель: пик {np.abs(y).max():.3f} <= {a.max_peak}")
    far = slice(sr, 2 * sr)  # через полсекунды после выброса
    check(np.allclose(y[far], x[far]), "ограничитель: вдали от пика сигнал не меняется")
    quiet = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    check(a._limit(quiet) is quiet, "ограничитель: тихую фразу не трогает")

    # 4. Пауза перед новой сценой длиннее обычной
    p = a._pause_for_part({"type": "narrator", "pid": 1}, {"type": "narrator", "pid": 2, "scene_start": True})
    check(p == getattr(config, "PAUSE_SCENE_BREAK_MS", 1600) and p > config.PAUSE_AFTER_NARRATOR_MS,
          f"пауза перед новой сценой {p} мс")
    # 5. Номер главы в заголовке читается словами, а не буквами
    from src.text_normalizer import spoken_heading
    for src, want in (("IV. РАЗДЕЛЁННЫЙ КРУГ", "Глава четвёртая. РАЗДЕЛЁННЫЙ КРУГ"), ("II", "Глава вторая."),
                      ("12. Возвращение", "Глава двенадцатая. Возвращение"), ("Глава IV", "Глава IV"),
                      ("1984", "1984"), ("Пролог", "Пролог"), ("Часть первая. ИЗГНАННЫЕ", "Часть первая. ИЗГНАННЫЕ"),
                      ("I. ВУАЛЬ ПРИЗРАКОВ", "Глава первая. ВУАЛЬ ПРИЗРАКОВ"), ("CD. Диск", "CD. Диск"),
                      # номер цифрами после слова: порядковое, а не «Глава один» (09.12.2026)
                      ("Глава 1. Проверка", "Глава первая. Проверка"), ("Часть 2", "Часть вторая"),
                      ("Том 3", "Том третий"), ("Глава 5, в которой", "Глава пятая, в которой"),
                      ("ГЛАВА 21. Конец", "ГЛАВА двадцать первая. Конец"), ("Глава 1984 года", "Глава 1984 года")):
        got = spoken_heading(src)
        check(got == want, f"заголовок {src!r} -> {got!r}")
    # голый номер только при bare=True (в книге два и больше таких заголовков), «Глава 1» всегда
    check(spoken_heading("IV. Круг", bare=False) == "IV. Круг", "голый номер без bare не трогается")
    check(spoken_heading("Глава 2", bare=False) == "Глава вторая", "«Глава 2» читается порядковым и без bare")
    # 6. Названия в кавычках внутри авторской фразы: одна часть с запятыми, а не куски с паузами
    from src.parser_txt import segment_paragraph
    for text, speech in (("«Дщерь Хель», «Грозовой вирм» и «Молот старки» были крупнейшими.", False),
                         ("Он читал «Войну и мир» и газету «Правда» каждый вечер.", False),
                         ("Это была буква «I» из адамантия.", False),
                         ("«Глушилки» и устроили полное радиомолчание.", False),
                         ("Корабль назывался «Дщерь Хель».", False), ("Шли «Спарта» и «Ганза».", False),
                         ("Он прочёл «Войну и мир».", False), ("Он крикнул «Беги отсюда скорее».", True),
                         ("Он не чувствовал палубы. — «Ты выжил ради мести».", True),
                         ("«Да», — кивнул он.", True), ("«Нет», — прокричал голос.", True),
                         ("Он сказал: «Я приду». И ушёл.", True), ("«Мы победили!» Он улыбнулся.", True)):
        segs, _ = segment_paragraph(text, False)
        if speech:
            check(any(x["type"] == "dialogue" for x in segs), f"реплика в кавычках: {text!r}")
        else:
            check([(x["type"], x["text"]) for x in segs] == [("narrator", text)], f"название в кавычках одной частью: {text!r}")
    # 7. Отметка новой сцены доходит от сценария через синтез до сборщика (раньше терялась в синтезе)
    import soundfile as sf
    from src.tts_engine import TTSEngine
    wav = os.path.join(tmp, "line.wav")
    sf.write(wav, np.zeros(4800, dtype=np.float32), 48000)
    eng = TTSEngine.__new__(TTSEngine)  # без загрузки моделей: только проход по сценарию
    eng.sample_rate = 48000
    eng.synth = "silero"  # движок по умолчанию (атрибут появился вместе с ESpeech)
    eng.render_line = lambda text, voice: (wav, voice, True)
    eng._ensure_wav_peak = lambda path: None
    voice = config.DEFAULT_NARRATOR_VOICE
    scr = [{"part_id": 1, "type": "narrator", "speaker": "narrator", "voice": voice, "text": "Конец сцены.", "pid": 1},
           {"part_id": 2, "type": "narrator", "speaker": "narrator", "voice": voice, "text": "Новая сцена.", "pid": 2,
            "scene_start": True}]
    with contextlib.redirect_stdout(io.StringIO()):
        out = eng.generate_audio_for_script(scr, parts_dir=os.path.join(tmp, "parts"))
    check([bool(o.get("scene_start")) for o in out] == [False, True], "отметка сцены доходит до сборщика")
    check(a._pause_for_part(out[0], out[1]) == getattr(config, "PAUSE_SCENE_BREAK_MS", 1600), "пауза перед сценой в сборке")
    scr[1]["text"] = "*"  # пустая после очистки реплика пропускается, отметка уходит следующей
    scr.append({"part_id": 3, "type": "narrator", "speaker": "narrator", "voice": voice, "text": "Дальше.", "pid": 3})
    with contextlib.redirect_stdout(io.StringIO()):
        out = eng.generate_audio_for_script(scr, parts_dir=os.path.join(tmp, "parts"))
    check([o["part_id"] for o in out if o.get("scene_start")] == [3], "отметка пропущенной реплики переходит к следующей")
    # Убранные облачные голоса Edge в старом сценарии заменяются прежним запасным голосом (09.12.2026)
    old = [{"part_id": 1, "type": "dialogue", "speaker": "Пётр", "voice": "dmitry", "text": "Здравствуй.", "pid": 1},
           {"part_id": 2, "type": "dialogue", "speaker": "Анна", "voice": "svetlana", "text": "Привет.", "pid": 2}]
    with contextlib.redirect_stdout(io.StringIO()):
        out = eng.generate_audio_for_script(old, parts_dir=os.path.join(tmp, "parts"))
    check([o["voice"] for o in out] == ["eugene", "xenia"], f"голоса Edge заменены: {[o['voice'] for o in out]}")
    check(not any(v.get("engine") == "edge" for v in config.VOICE_CATALOG.values()), "в каталоге нет облачных голосов")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
sys.exit(1 if fails else 0)
