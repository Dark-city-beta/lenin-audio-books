"""
Регрессионный тест оптимизаций и багфиксов v0.9.2:
1. Потокобезопасные и атомарные save_state() и _save_script() под 8 потоками.
2. Синхронизация рассказчика в режиме «Только живые (Qwen)» (voice_preset + load_state).
3. Ленивая загрузка Silero в TTSEngine(synth="espeech").
4. Группировка реплик по движку и голосу в generate_audio_for_script с сохранением исходного порядка.
5. LRU-очистка аудиокэша prune_audio_cache() и удаление устаревших .espeech.wav.
6. AST-проверка: 0 subprocess.run() без timeout= и 0 open() без with в рабочем коде.
"""
import ast
import concurrent.futures
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import soundfile as sf

import config
import web
from src.tts_engine import TTSEngine, prune_audio_cache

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


def test_version_and_ast() -> None:
    print("\n[1] Версия и AST-гигиена кода")
    parts = config.VERSION.split(".")
    check(len(parts) == 3 and all(p.isdigit() for p in parts), f"трехзначная версия config.VERSION={config.VERSION}")
    check(getattr(config, "AUDIO_CACHE_MAX_GB", 0) > 0, f"AUDIO_CACHE_MAX_GB={getattr(config, 'AUDIO_CACHE_MAX_GB', None)}")
    check(getattr(config, "AUDIO_CACHE_MAX_DAYS", 0) > 0, f"AUDIO_CACHE_MAX_DAYS={getattr(config, 'AUDIO_CACHE_MAX_DAYS', None)}")

    root = pathlib.Path(config.PROJECT_ROOT)
    files = sorted(
        list(root.glob("*.py"))
        + list((root / "src").glob("*.py"))
        + [
            root / "tools" / "studio_ecapa.py",
            root / "tools" / "timbre_worker.py",
            root / "tools" / "espeech_laptop" / "espeech_server.py",
            root / "tools" / "espeech_laptop" / "qwen_server.py",
            root / "tools" / "espeech_laptop" / "rvc_server.py",
            root / "tools" / "espeech_laptop" / "tempo_calibrate.py",
        ]
    )
    bad_sub, bad_open = [], []
    for f in files:
        src = f.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(f))
        with_opens = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.With):
                for item in node.items:
                    for sub in ast.walk(item.context_expr):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "open":
                            with_opens.add(id(sub))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Attribute) and fn.attr == "run" and isinstance(fn.value, ast.Name) and fn.value.id == "subprocess":
                    if "timeout" not in {kw.arg for kw in node.keywords}:
                        bad_sub.append(f"{f.name}:{node.lineno}")
                if isinstance(fn, ast.Name) and fn.id == "open" and id(node) not in with_opens:
                    bad_open.append(f"{f.name}:{node.lineno}")
    check(not bad_sub, f"0 subprocess.run() без timeout= (найдено: {bad_sub})")
    check(not bad_open, f"0 open() без with (найдено: {bad_open})")


def test_web_threadsafe_and_live_narrator() -> None:
    print("\n[2] Потокобезопасные save_state / _save_script и авто-рассказчик live_qwen_only")
    tmp_dir = tempfile.mkdtemp(prefix="lenin_v092_web_")
    orig_state_file = web.STATE_FILE
    orig_output_dir = config.OUTPUT_DIR
    orig_save_state = web.save_state
    orig_state = {k: (set(v) if isinstance(v, set) else v) for k, v in web.state.items()}
    try:
        web.STATE_FILE = os.path.join(tmp_dir, "web_state.json")
        config.OUTPUT_DIR = tmp_dir
        web.state["file"] = os.path.join(tmp_dir, "demo_book.fb2")
        web.state["script"] = [{"part_id": 1, "speaker": "Рассказчик", "voice": "wtc_narrator", "text": "Тест"}]

        # Конкурентная запись из 8 потоков
        def _worker(i: int) -> None:
            for _ in range(12):
                web.save_state()
                web._save_script()

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_worker, i) for i in range(8)]
            for f in futs:
                f.result()

        with open(web.STATE_FILE, "r", encoding="utf-8") as f:
            saved_state = json.load(f)
        with open(web._script_path(web.state["file"]), "r", encoding="utf-8") as f:
            saved_script = json.load(f)
        leftover_tmps = [fn for fn in os.listdir(tmp_dir) if fn.endswith(".tmp")]
        check(isinstance(saved_state, dict) and "synth" in saved_state, "save_state валиден после 8 потоков")
        check(isinstance(saved_script, list) and len(saved_script) == 1, "_save_script валиден после 8 потоков")
        check(not leftover_tmps, f"нет остаточных .tmp файлов ({leftover_tmps})")

        # Тест live_qwen_only: автопереключение Silero-рассказчика на живого
        web.state["narrator"] = "ru_alexandr"
        web.state["live_qwen_only"] = False
        web.state["disabled_subgroups"] = set()
        web.state["excluded"] = set()
        client = web.app.test_client()
        resp = client.post("/voice_preset/live_qwen", json={"toggle": True})
        data = resp.get_json()
        check(resp.status_code == 200 and data.get("ok"), "POST /voice_preset/live_qwen успешен")
        check(data.get("narrator_switched") is True, "voice_preset сообщил narrator_switched=True")
        check(not web._is_silero_voice(web.state["narrator"]), f"рассказчик переключен на живого: {web.state['narrator']}")

        # Тест load_state: если в файле live_qwen_only=True, а narrator=ru_alexandr -> чинится на загрузке
        with open(web.STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "narrator": "ru_alexandr",
                "live_qwen_only": True,
                "disabled_subgroups": ["silero", "silero_cis"],
                "excluded": [],
                "synth": "espeech",
            }, f)
        web.state["narrator"] = "ru_alexandr"
        web.load_state()
        check(not web._is_silero_voice(web.state["narrator"]), f"load_state исправил Silero-рассказчика -> {web.state['narrator']}")
    finally:
        web.STATE_FILE = orig_state_file
        config.OUTPUT_DIR = orig_output_dir
        web.save_state = orig_save_state
        web.state.clear()
        web.state.update(orig_state)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_lazy_silero_and_batching() -> None:
    print("\n[3] Ленивый Silero и группировка реплик по движку и голосу")
    orig_hello = TTSEngine._espeech_hello
    TTSEngine._espeech_hello = lambda self: None
    tmp_dir = tempfile.mkdtemp(prefix="lenin_v092_tts_")
    try:
        eng = TTSEngine(synth="espeech")
        check(eng.model is None and len(eng._models) == 0, "TTSEngine(synth='espeech') не загрузил Silero")

        eng.cache_dir = os.path.join(tmp_dir, "cache")
        os.makedirs(eng.cache_dir, exist_ok=True)
        parts_dir = os.path.join(tmp_dir, "parts")

        # Ищем по одному реальному голосу для qwen, espeech и rvc из каталога
        qwen_voices = [v for v, i in config.VOICE_CATALOG.items() if i.get("qwen") and not i.get("rvc") and not i.get("fx_base")][:2]
        rvc_voices = [v for v, i in config.VOICE_CATALOG.items() if i.get("rvc") and not i.get("qwen") and not i.get("fx_base")][:1]
        espeech_voices = [v for v, i in config.VOICE_CATALOG.items() if not i.get("qwen") and not i.get("rvc") and not i.get("fx_base")][:1]
        check(len(qwen_voices) == 2 and len(rvc_voices) == 1 and len(espeech_voices) == 1,
              f"нашлись тестовые голоса: qwen={qwen_voices}, esp={espeech_voices}, rvc={rvc_voices}")

        q1, q2 = qwen_voices
        e1 = espeech_voices[0]
        r1 = rvc_voices[0]

        # Заранее прогреем кэш для part_id=4, чтобы убедиться что кэш идет первым
        script = [
            {"part_id": 1, "speaker": "Орк", "voice": r1, "type": "dialogue", "text": "Первая фраза орка для теста."},
            {"part_id": 2, "speaker": "Герой2", "voice": q2, "type": "dialogue", "text": "Вторая фраза второго героя."},
            {"part_id": 3, "speaker": "Боец", "voice": e1, "type": "dialogue", "text": "Третья фраза обычного бойца."},
            {"part_id": 4, "speaker": "Герой1", "voice": q1, "type": "dialogue", "text": "Четвертая кэшированная фраза."},
            {"part_id": 5, "speaker": "Пусто", "voice": q1, "type": "narration", "text": " ", "scene_start": True},
            {"part_id": 6, "speaker": "Герой1", "voice": q1, "type": "dialogue", "text": "Шестая фраза первого героя."},
            {"part_id": 7, "speaker": "Орк", "voice": r1, "type": "dialogue", "text": "Седьмая фраза орка снова."},
            {"part_id": 8, "speaker": "Герой2", "voice": q2, "type": "dialogue", "text": "Восьмая фраза второго героя."},
        ]

        # Записываем валидный wav в кэш для 4-й реплики
        cached_path = eng._cache_path(q1, "Четвертая кэшированная фраза.")
        sf.write(cached_path, np.zeros(4800, dtype=np.float32) + 0.05, 48000, subtype="PCM_16")

        call_order = []

        def fake_render(cleaned_text: str, voice: str):
            p = eng._cache_path(voice, cleaned_text)
            from_cache = eng._cache_ok(p)
            call_order.append((voice, eng._line_engine_key(voice)[0], from_cache, cleaned_text))
            if not from_cache:
                sf.write(p, np.zeros(4800, dtype=np.float32) + 0.05, 48000, subtype="PCM_16")
            return p, voice, from_cache

        eng.render_line = fake_render
        # Отключаем ASR guard для быстрого unit-теста
        orig_asr = getattr(config, "ASR_CHECK", False)
        config.ASR_CHECK = False
        try:
            out = eng.generate_audio_for_script(script, parts_dir=parts_dir)
        finally:
            config.ASR_CHECK = orig_asr

        # Проверяем порядок выполнения: сначала кэш, потом qwen (0), потом espeech (1), потом rvc (2)
        check(call_order[0][2] is True, f"первой обработана кэшированная реплика: {call_order[0]}")
        uncached_buckets = [b for _, b, fc, _ in call_order if not fc]
        check(uncached_buckets == sorted(uncached_buckets), f"движки идут строго группами 0->1->2: {uncached_buckets}")
        # Внутри qwen голоса тоже сгруппированы (не чередуются q2 -> q1 -> q2)
        qwen_seq = [v for v, b, fc, _ in call_order if not fc and b == 0]
        transitions = sum(1 for a, b in zip(qwen_seq, qwen_seq[1:]) if a != b)
        check(transitions <= 1, f"внутри Qwen голоса сгруппированы (переключений={transitions}, seq={qwen_seq})")

        # Проверяем, что итоговый список out строго в исходном порядке сценария и scene_start перенесен с пустой строки
        out_ids = [item["part_id"] for item in out]
        check(out_ids == [1, 2, 3, 4, 6, 7, 8], f"порядок generated_files сохранен: {out_ids}")
        part6 = [item for item in out if item["part_id"] == 6][0]
        check(part6["scene_start"] is True, "scene_pending корректно перенес scene_start с пустой строки на part_6")
    finally:
        TTSEngine._espeech_hello = orig_hello
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_prune_audio_cache() -> None:
    print("\n[4] LRU-очистка аудиокэша prune_audio_cache()")
    tmp_dir = tempfile.mkdtemp(prefix="lenin_v092_cache_")
    try:
        refs = os.path.join(tmp_dir, "espeech_refs")
        os.makedirs(refs, exist_ok=True)
        ref_file = os.path.join(refs, "voice.wav")
        with open(ref_file, "wb") as f:
            f.write(b"0" * 4096)

        # 1) Осиротевший .espeech.wav при наличии основного .wav
        main_w = os.path.join(tmp_dir, "aaa.wav")
        fb_w = os.path.join(tmp_dir, "aaa.espeech.wav")
        with open(main_w, "wb") as f:
            f.write(b"1" * 10000)
        with open(fb_w, "wb") as f:
            f.write(b"2" * 10000)

        # 2) Старый файл (90 дней назад) + .asr рядом
        old_w = os.path.join(tmp_dir, "old.wav")
        old_asr = old_w + ".asr"
        with open(old_w, "wb") as f:
            f.write(b"3" * 20000)
        with open(old_asr, "w", encoding="utf-8") as f:
            f.write("{}")
        old_ts = time.time() - 90 * 86400
        os.utime(old_w, (old_ts, old_ts))

        # 3) Свежий файл
        new_w = os.path.join(tmp_dir, "new.wav")
        with open(new_w, "wb") as f:
            f.write(b"4" * 10000)

        res = prune_audio_cache(tmp_dir, max_gb=1.0, max_days=60, dry_run=False)
        check(res["removed_fallback"] == 1 and not os.path.exists(fb_w), "удален устаревший .espeech.wav")
        check(res["removed_lru"] == 1 and not os.path.exists(old_w) and not os.path.exists(old_asr), "удален старый .wav и его .asr")
        check(os.path.exists(main_w) and os.path.exists(new_w), "свежие .wav сохранены")
        check(os.path.exists(ref_file), "папка espeech_refs не тронута")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_v093_fixes() -> None:
    print("\n[5] Проверки v0.9.3: настоящий LRU, ETA после кэша, удаление кастомного рассказчика")
    from src.progress import ProgressTracker

    # 1) Настоящий LRU: попадание в кэш в render_line обновляет mtime, и prune_audio_cache не удаляет этот файл
    orig_hello = TTSEngine._espeech_hello
    TTSEngine._espeech_hello = lambda self: None
    tmp_dir = tempfile.mkdtemp(prefix="lenin_v093_lru_")
    try:
        eng = TTSEngine(synth="espeech")
        eng.cache_dir = tmp_dir
        q_voice = next(v for v, i in config.VOICE_CATALOG.items() if i.get("qwen") and not i.get("fx_base"))
        hit_path = eng._cache_path(q_voice, "Часто используемая фраза.")
        sf.write(hit_path, np.zeros(4800, dtype=np.float32) + 0.05, 48000, subtype="PCM_16")
        old_ts = time.time() - 90 * 86400
        os.utime(hit_path, (old_ts, old_ts))
        _, _, from_cache = eng.render_line("Часто используемая фраза.", q_voice)
        check(from_cache is True, "render_line взял файл из кэша")
        check((time.time() - os.path.getmtime(hit_path)) < 10, "render_line обновил mtime при попадании в кэш (настоящий LRU)")
        res = prune_audio_cache(tmp_dir, max_gb=1.0, max_days=60, dry_run=False)
        check(os.path.exists(hit_path) and res["removed_lru"] == 0, "prune_audio_cache сохранил только что использованный файл")
    finally:
        TTSEngine._espeech_hello = orig_hello
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # 2) ProgressTracker: кэшированные реплики в начале не занижают ETA реального синтеза
    pt = ProgressTracker()
    pt.feed("ЭТАП 3: синтез речи")
    pt.feed("[TTS 0.4] Группировка синтеза по движку и голосу: кэш=500, qwen=500, espeech=0, rvc=0")
    pt.feed("  [500/1000] Рассказчик (wtc_narrator) | \"кэш\"")
    check(pt.tts_cache_done == 500 and pt.eta_seconds() is None, "во время копирования кэша ETA еще не занижается")
    pt.tts_synth_started = time.time() - 20.0  # имитация: 2 реальные реплики заняли 20 с (10 с/реплика -> 4980 с осталось)
    pt.feed("  [502/1000] Магнус (wh40k_magnus) | \"синтез\"")
    eta = pt.eta_seconds()
    check(eta is not None and eta > 3000, f"ETA после 2 реальных реплик реалистичен (eta={eta})")

    # 3) _on_custom_voice_deleted при live_qwen_only=True не откатывает рассказчика на Silero
    orig_state = {k: (set(v) if isinstance(v, set) else v) for k, v in web.state.items()}
    orig_save = web.save_state
    orig_save_script = web._save_script
    try:
        web.save_state = lambda: None
        web._save_script = lambda: None
        web.state["live_qwen_only"] = True
        web.state["disabled_subgroups"] = {"silero", "silero_cis"}
        web.state["narrator"] = "usr_deleted_test_voice"
        web.state["script"] = []
        web.state["characters"] = []
        web._on_custom_voice_deleted("usr_deleted_test_voice")
        check(not web._is_silero_voice(web.state["narrator"]),
              f"_on_custom_voice_deleted оставил живого рассказчика: {web.state['narrator']}")
    finally:
        web.save_state = orig_save
        web._save_script = orig_save_script
        web.state.clear()
        web.state.update(orig_state)


if __name__ == "__main__":
    test_version_and_ast()
    test_web_threadsafe_and_live_narrator()
    test_lazy_silero_and_batching()
    test_prune_audio_cache()
    test_v093_fixes()
    print(f"\nИТОГО: {ok_count} OK, {fail_count} FAIL")
    sys.exit(0 if fail_count == 0 else 1)

