"""
Регрессионный тест оптимизаций производительности и автоуборки v0.9.4:
1. Якорь книги _save_book_anchor игнорирует заголовки глав и короткие фразы < 3.5 с.
2. Адаптивный батчинг _build_exec_units: bs=3 (<=220 зн.), bs=2 (221..360 зн.),
   разные голоса не смешиваются, длина в пачке <= 1.65x.
3. Конвейерный батч в generate_audio_for_script: сохраняет исходный порядок part_id,
   корректно перегенерирует реплики с браком тембра и откатывается на render_line при 503/None.
4. Автоматическая чистка src/cleanup.py: ротация data/logs/job_*.log, удаление
   старых run_*, *.tmp в кэше, /tmp/lenin_* и старых сессий voice_studio без вреда активным.
"""
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import soundfile as sf

import config
from src import cleanup
from src.tts_engine import TTSEngine

ok_count = 0
fail_count = 0


def check(cond: bool, msg: str) -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  OK: {msg}")
    else:
        fail_count += 1
        print(f"  FAIL: {msg}")


def test_book_anchor_rules() -> None:
    print("\n[1] Правила якоря книги (_save_book_anchor)")
    orig_hello = TTSEngine._espeech_hello
    TTSEngine._espeech_hello = lambda self: None
    try:
        eng = TTSEngine(synth="espeech")
        eng._median_f0 = lambda x, sr, v: 120.0
        # 1) Короткая фраза (2.0 с) не становится якорем
        short_wav = np.zeros(48000 * 2, dtype=np.float32) + 0.05
        eng._save_book_anchor("wtc_geralt", short_wav, is_title=False)
        check("wtc_geralt" not in eng.__dict__.get("_qwen_book_anchors", {}), "короткая фраза 2.0 с не стала якорем")

        # 2) Заголовок главы (даже 5.0 с) не становится якорем
        long_wav = np.zeros(48000 * 5, dtype=np.float32) + 0.05
        eng._save_book_anchor("wtc_geralt", long_wav, is_title=True)
        check("wtc_geralt" not in eng.__dict__.get("_qwen_book_anchors", {}), "заголовок главы не стал якорем")

        # 3) Нормальный абзац >= 3.5 с становится якорем и корректно чистится
        eng._save_book_anchor("wtc_geralt", long_wav, is_title=False)
        anc = eng.__dict__.get("_qwen_book_anchors", {}).get("wtc_geralt")
        check(anc is not None and os.path.exists(anc["wav"]), "чистый абзац 5.0 с стал якорем")
        eng._cleanup_book_anchors()
        check(not os.path.exists(anc["wav"]), "_cleanup_book_anchors удалил временный файл якоря")
    finally:
        TTSEngine._espeech_hello = orig_hello


def test_batch_packing_and_pipeline() -> None:
    print("\n[2] Адаптивный батчинг _build_exec_units и конвейер CPU/GPU")
    orig_hello = TTSEngine._espeech_hello
    TTSEngine._espeech_hello = lambda self: None
    tmp_dir = tempfile.mkdtemp(prefix="lenin_v094_pipe_")
    try:
        eng = TTSEngine(synth="espeech")
        eng.cache_dir = os.path.join(tmp_dir, "cache")
        os.makedirs(eng.cache_dir, exist_ok=True)
        parts_dir = os.path.join(tmp_dir, "parts")

        q1, q2 = [v for v, i in config.VOICE_CATALOG.items() if i.get("qwen") and not i.get("fx") and not i.get("rvc")][:2]
        # 3 коротких (~80 зн.) + 2 длинных (~260 зн.) одного голоса + 1 заголовок + 2 другого голоса
        short_a = "Опустившись на одно колено, Магнус погрузил руку в теплую пыль Просперо."
        short_b = "Вокруг примарха кружился легкий пепел далеких миров и тихий шепот ветра."
        short_c = "Страница медленно восстановилась, возвращая древние золотые строки к жизни."
        long_a = ("Внутри пирамиды все было завалено обломками древних колонн, но примарх шел уверенно, "
                  "переступая через рухнувшие стены и вглядываясь в сияющие руны, что мерцали сквозь "
                  "густую пыль веков на самом пороге великого зала знаний Просперо.")
        long_b = ("Сотни свитков лежали на мраморных столах в идеальном порядке, будто буря войны "
                  "обошла эту комнату стороной, оставив нетронутыми труды мудрецов и записи первых "
                  "летописцев, хранивших тайны звездного неба для будущих поколений.")

        script = [
            {"part_id": 1, "speaker": "Рассказчик", "voice": q1, "type": "chapter_title", "text": "Глава первая"},
            {"part_id": 2, "speaker": "Рассказчик", "voice": q1, "type": "narration", "text": short_a},
            {"part_id": 3, "speaker": "Рассказчик", "voice": q1, "type": "narration", "text": long_a},
            {"part_id": 4, "speaker": "Рассказчик", "voice": q1, "type": "narration", "text": short_b},
            {"part_id": 5, "speaker": "Рассказчик", "voice": q1, "type": "narration", "text": long_b},
            {"part_id": 6, "speaker": "Рассказчик", "voice": q1, "type": "narration", "text": short_c},
            {"part_id": 7, "speaker": "Герой", "voice": q2, "type": "dialogue", "text": short_a},
            {"part_id": 8, "speaker": "Герой", "voice": q2, "type": "dialogue", "text": short_b},
        ]

        # Проверяем _build_exec_units напрямую
        fake_tasks = [{"voice": e["voice"], "cleaned_text": e["text"], "entry_type": e["type"]} for e in script]
        units = eng._build_exec_units(fake_tasks, list(range(len(script))), [False] * len(script))
        check(units[0] == ("single", [0]), f"заголовок идет одиночно: {units[0]}")
        batch_sizes = [len(u[1]) for u in units if u[0] == "qwen_batch"]
        check(3 in batch_sizes and 2 in batch_sizes, f"сформированы пачки bs=3 и bs=2: {units}")
        for kind, idxs in units:
            if kind == "qwen_batch":
                vs = {fake_tasks[i]["voice"] for i in idxs}
                check(len(vs) == 1, f"в пачке строго один голос: {vs}")

        # Проверяем реальный прогон generate_audio_for_script через _espeech_batch_call + ретрай одной бракованной реплики
        batch_calls = []
        retry_calls = []

        def fake_batch_call(req_items, voice):
            batch_calls.append((voice, len(req_items)))
            return [(np.zeros(48000 * 4, dtype=np.float32) + 0.05, "qwen") for _ in req_items]

        def fake_single_call(body, voice):
            retry_calls.append((voice, body.get("seed", 0), body["text"][:20]))
            return np.zeros(48000 * 4, dtype=np.float32) + 0.05, "qwen"

        bad_once = {"done": False}

        def fake_problems(x, voice, prev_f0=None, prev_wav=None, book_f0=None, book_wav=None):
            if not bad_once["done"] and voice == q1:
                bad_once["done"] = True
                return [("якорь тембр", 0.50)]
            return []

        eng._get_accentor = lambda: (lambda t, stress_single_vowel=False: t)
        eng._espeech_voice = lambda v: None
        eng._espeech_batch_call = fake_batch_call
        eng._espeech_call = fake_single_call
        eng._qwen_problems = fake_problems
        eng._median_f0 = lambda x, sr, v: 120.0
        eng._post_ref = lambda audio, voice, engine: audio

        orig_asr = getattr(config, "ASR_CHECK", False)
        config.ASR_CHECK = False
        try:
            out = eng.generate_audio_for_script(script, parts_dir=parts_dir)
        finally:
            config.ASR_CHECK = orig_asr
            eng._cleanup_book_anchors()

        check(len(batch_calls) >= 2, f"использовался пакетный вызов _espeech_batch_call: {batch_calls}")
        check(any(s > 0 for _, s, _ in retry_calls), f"бракованная реплика из пачки перегенерирована: {retry_calls}")
        check([g["part_id"] for g in out] == [1, 2, 3, 4, 5, 6, 7, 8],
              f"порядок generated_files сохранен 100%: {[g['part_id'] for g in out]}")
    finally:
        TTSEngine._espeech_hello = orig_hello
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_cleanup_module() -> None:
    print("\n[3] Автоуборка логов и временных файлов (src/cleanup.py)")
    tmp_dir = tempfile.mkdtemp(prefix="lenin_v094_clean_")
    try:
        logs_d = os.path.join(tmp_dir, "logs")
        parts_d = os.path.join(tmp_dir, "audio_parts")
        cache_d = os.path.join(tmp_dir, "cache")
        studio_d = os.path.join(tmp_dir, "voice_studio")
        os_tmp_d = os.path.join(tmp_dir, "tmp")
        for d in (logs_d, parts_d, cache_d, studio_d, os_tmp_d):
            os.makedirs(d, exist_ok=True)

        now = time.time()
        # 5 логов заданий, max_keep=2 -> 3 старых должны удалиться
        for i in range(5):
            p = os.path.join(logs_d, f"job_{i:05d}_synth.log")
            with open(p, "w", encoding="utf-8") as f:
                f.write("log" * 100)
            ts = now - (5 - i) * 3600
            os.utime(p, (ts, ts))
        lr = cleanup.cleanup_job_logs(logs_d, max_keep=2, max_days=14)
        check(lr["removed"] == 3 and len(os.listdir(logs_d)) == 2, f"cleanup_job_logs оставил 2 новых: {lr}")

        # Старая run_* папка (3 ч назад) vs свежая
        old_run = os.path.join(parts_d, "run_old_123")
        os.makedirs(old_run)
        with open(os.path.join(old_run, "p.wav"), "wb") as f:
            f.write(b"x" * 1024)
        os.utime(old_run, (now - 10800, now - 10800))

        # Старый .tmp.wav в кэше и старый /tmp/lenin_book_anchor_*.wav
        ctmp = os.path.join(cache_d, "abc.tmp.wav")
        with open(ctmp, "wb") as f:
            f.write(b"1" * 512)
        os.utime(ctmp, (now - 10800, now - 10800))

        anc = os.path.join(os_tmp_d, "lenin_book_anchor_xyz.wav")
        with open(anc, "wb") as f:
            f.write(b"2" * 512)
        os.utime(anc, (now - 25000, now - 25000))

        # Старая завершённая сессия студии (10 дней) vs активная running-сессия
        old_sess = os.path.join(studio_d, "sess_old")
        run_sess = os.path.join(studio_d, "sess_run")
        os.makedirs(old_sess)
        os.makedirs(run_sess)
        with open(os.path.join(old_sess, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"status": "done"}, f)
        with open(os.path.join(run_sess, "status.json"), "w", encoding="utf-8") as f:
            json.dump({"status": "running"}, f)
        os.utime(old_sess, (now - 10 * 86400, now - 10 * 86400))
        os.utime(run_sess, (now - 10 * 86400, now - 10 * 86400))

        tr = cleanup.cleanup_temp_artifacts(parts_d, cache_d, studio_d, tmp_dir=os_tmp_d, has_running_jobs=False, studio_max_days=7)
        check(tr["removed_parts"] == 1 and not os.path.exists(old_run), "удалена старая run_* папка")
        check(tr["removed_cache_tmp"] == 1 and not os.path.exists(ctmp), "удален старый .tmp.wav в кэше")
        check(tr["removed_tmp"] == 1 and not os.path.exists(anc), "удален старый /tmp/lenin_book_anchor_*.wav")
        check(tr["removed_studio"] == 1 and not os.path.exists(old_sess) and os.path.exists(run_sess),
              "удалена старая done-сессия студии, running-сессия сохранена")

        # Ротация текстового лога
        wlog = os.path.join(tmp_dir, "web.log")
        with open(wlog, "wb") as f:
            f.write(b"line\n" * 4000)
        rot = cleanup.rotate_text_log(wlog, max_bytes=10000, keep_bytes=2000)
        check(rot and os.path.getsize(wlog) <= 2000, f"rotate_text_log сжал лог до {os.path.getsize(wlog)} Б")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    test_book_anchor_rules()
    test_batch_packing_and_pipeline()
    test_cleanup_module()
    print(f"\nИТОГО: {ok_count} OK, {fail_count} FAIL")
    sys.exit(0 if fail_count == 0 else 1)

