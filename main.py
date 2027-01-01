"""
Lenin Audio Books 0.4 (AudioBook Director v0.4)
Генератор аудиокниг из FB2 и TXT файлов.
Silero v5_6 + Silero СНГ + ESpeech (ноутбук), офлайн | Многоголосая озвучка | CPU-оптимизация | M4B + MP3

Алиасы персонажей конкретной книги (необязательно): файл рядом с книгой
<имя книги>.aliases.json, например {"Павлушка": "Павка", "Корчагин": "Павка"}

Использование:
    python main.py input.fb2
    python main.py input.fb2 --format m4b
    python main.py input.txt --format mp3 --narrator eugene
    python main.py input.fb2 --format both --review
    python main.py input.fb2 --from-script output/script.json

Параметры:
    --format {both,mp3,m4b}  Выходной формат (по умолчанию: both)
    --narrator VOICE         Голос рассказчика (по умолчанию: eugene)
    --exclude V1,V2          Исключить голоса персонажей (через запятую)
    --review                 Остановиться после создания script.json
    --from-script FILE       Продолжить синтез из сохранённого script.json
    --no-thought-fx          Отключить фильтр внутренних мыслей
    --clear-cache            Очистить кэш сегментов перед генерацией
"""
import sys
import os
import json
import re
import time
import shutil
import signal
import argparse
import config
from src.parser_fb2 import parse_fb2, extract_fb2_metadata, extract_fb2_cover
from src.parser_txt import parse_txt
from src.role_assigner import assign_roles, save_script, load_script
from src.tts_engine import TTSEngine
from src.assembler import AudioAssembler
from src.book_import import import_book, text_problem, BookImportError


class PipelineError(Exception):
    """Задание нельзя выполнить: main() печатает причину и завершается с кодом 1."""


_RUN_DIRS = []  # папки частей этого процесса: main() удаляет их при любом выходе, в том числе по отмене


def _annotate_moods(script: list, base_name: str, report, stage: str) -> None:
    """Настроение сцены у каждой части (src/moods.py). Ответы модели в кэше по книге: переразметка и повторный
    запуск без правок текста модель не спрашивают. Ошибка шага не останавливает книгу: она читается обычными образцами."""
    from src import moods as moods_mod
    report(stage, "  Живое чтение: модель разметки определяет настроение сцен")
    safe = re.sub(r"[^0-9A-Za-zА-Яа-яЁё_.-]", "_", base_name)[:60]
    try:
        moods_mod.annotate(script, lambda _st, msg: report(stage, msg),
                           cache_path=os.path.join(config.CACHE_DIR, "moods", f"{safe}.json"))
    except Exception as e:
        report(stage, f"  [Настроение] шаг пропущен ({type(e).__name__}: {e}), книга читается обычными образцами")


def print_banner(synth: str = "silero"):
    engine = ("ESpeech на видеокарте ноутбука (Silero: ударения и образцы голосов)" if synth == "espeech"
              else f"Silero TTS {config.SILERO_MODEL_ID}")
    banner = f"""
======================================================================
  {config.PROJECT_NAME} (AudioBook Director v{config.VERSION})
  Движок: {engine} | CPU: {config.CPU_THREADS} потока(ов)
  Форматы: MP3 (совместимость) / M4B (главы + обложка)
======================================================================
"""
    print(banner, flush=True)


def load_book_aliases(input_file: str) -> dict:
    """Алиасы персонажей книги из <книга>.aliases.json (если файл есть)."""
    path = os.path.splitext(input_file)[0] + ".aliases.json"
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        print(f"  Алиасы персонажей: {path} ({len(data)})", flush=True)
        return {str(k): str(v) for k, v in data.items()}
    except Exception as e:
        print(f"  [ПРЕДУПРЕЖДЕНИЕ] Не удалось прочитать {path}: {e}", flush=True)
        return {}


def run_pipeline(
    input_file: str,
    narrator_voice: str = None,
    excluded_voices: list = None,
    disabled_subgroups: list = None,
    review_mode: bool = False,
    from_script: str = None,
    export_format: str = None,
    jingle_style: str = "none",
    analysis_mode: str = "hybrid",
    progress_callback=None,
    speed: float = 1.0,
    series_name: str = "",
    synth: str = "silero",
    universe: str = "",
    moods: bool = False,
):
    """
    Основной пайплайн генерации аудиокниги Lenin Audio Books 0.3.
    """
    if narrator_voice is None:
        narrator_voice = config.DEFAULT_NARRATOR_VOICE
    if excluded_voices is None:
        excluded_voices = []
    config.load_custom_voices()
    config.load_custom_jingles()
    if export_format is None:
        export_format = getattr(config, "DEFAULT_EXPORT_FORMAT", "both")
    speed = config.normalize_speed(speed)

    def report(stage, msg):
        print(msg, flush=True)
        if progress_callback:
            progress_callback(stage, msg)

    print_banner(synth)

    def fail(msg):
        report("error", f"ОШИБКА: {msg}")
        raise PipelineError(msg)

    # Книги не в FB2/TXT (EPUB, DOC, RTF, HTML, ZIP) сначала переводим в FB2; бот и веб делают это при загрузке
    if os.path.splitext(input_file)[1].lower() not in (".fb2", ".txt"):
        try:
            imported = import_book(input_file, config.INPUT_DIR, config.OUTPUT_DIR)
        except BookImportError as e:
            fail(f"книгу нельзя озвучить: {e}")
        report("parse", f"  Книга подготовлена: {imported['path']} ({'; '.join(imported['notes'])})")
        input_file = imported["path"]

    base_name = os.path.splitext(os.path.basename(input_file))[0]
    base_output = os.path.join(config.OUTPUT_DIR, base_name)
    cover_image_path = os.path.join(config.OUTPUT_DIR, f"{base_name}_cover.jpg")

    book_title = base_name
    author = "Lenin Audio Books"

    if from_script:
        report("parse", f"Загрузка сценария из {from_script}")
        script = load_script(from_script)
        report("parse", f"Загружено {len(script)} частей из сценария")
        if os.path.splitext(input_file)[1].lower() == ".fb2" and os.path.exists(input_file):
            meta = extract_fb2_metadata(input_file)
            book_title = meta.get("title") or book_title
            author = meta.get("author") or author
            if not os.path.exists(cover_image_path):
                extract_fb2_cover(input_file, cover_image_path)
    else:
        # ─── Шаг 1: Парсинг ───
        report("parse", f"ЭТАП 1: Парсинг файла: {input_file}")

        ext = os.path.splitext(input_file)[1].lower()
        meta = {}
        if ext == ".fb2":
            paragraphs = parse_fb2(input_file)
            # Извлекаем метаданные и обложку
            meta = extract_fb2_metadata(input_file)
            if meta.get("title"):
                book_title = meta["title"]
            if meta.get("author"):
                author = meta["author"]
            extract_fb2_cover(input_file, cover_image_path)
        elif ext == ".txt":
            paragraphs = parse_txt(input_file)
        else:
            fail(f"неподдерживаемый формат: {ext}")

        report("parse", f"  Книга: «{book_title}» | Автор: {author}")
        report("parse", f"  Извлечено параграфов: {len(paragraphs)}")
        problem = text_problem("\n".join(p.get("text", "") for p in paragraphs))
        if problem:
            fail(f"книгу нельзя озвучить: {problem}")

        # ─── Шаг 2: Назначение ролей ───
        report("roles", f"ЭТАП 2: Назначение ролей и голосов ({config.PROJECT_NAME})")

        # Серия: один состав персонажей и голосов на все книги цикла
        from src import series as series_db
        series_name = series_db.detect(book_title, author, meta.get("sequences"), series_name)
        series_chars = series_db.known_characters(series_name)
        if series_name:
            report("roles", f"  Серия: «{series_name}», известных персонажей: {len(series_chars)}")

        book_aliases = load_book_aliases(input_file)
        script = assign_roles(
            paragraphs,
            narrator_voice=narrator_voice,
            excluded_voices=excluded_voices,
            aliases=book_aliases,
        )

        roster = None
        if analysis_mode == "hybrid":
            try:
                from src.llm_dialog_tagger import refine_dialogues, suggest_stresses
                script, roster = refine_dialogues(script, mode="hybrid", progress_callback=report,
                                                  book_aliases=book_aliases, series_chars=series_chars)
            except Exception as e:
                report("roles", f"  [LLM] Не удалось уточнить разметку: {e}")

        # Типажи и теги характера персонажей для автокастинга (правила + 1 запрос к LLM в hybrid)
        char_roles = {}
        char_traits = {}
        try:
            from src.archetypes import profile_characters
            char_roles, char_traits = profile_characters(
                script, roster=roster, use_llm=(analysis_mode == "hybrid"), progress_callback=report
            )
            if roster:
                for _spk, _role in char_roles.items():
                    if _spk in roster:
                        roster[_spk]["role"] = _role
                for _spk, _tr in char_traits.items():
                    if _spk in roster and _tr:
                        roster[_spk]["traits"] = _tr
        except Exception as e:
            report("roles", f"  [Типажи] Не удалось определить роли персонажей: {e}")

        # Голоса: персонажи серии со своими прежними голосами, канон вселенной, затем роли, теги и LLM-режиссёр
        from src import stress as _stress_u
        resolved_universe = _stress_u.resolve_universe(universe, input_file, series_name)
        from src.casting import cast_voices
        cast_voices(
            script, narrator_voice, excluded_voices,
            fixed=series_db.fixed_voices(series_name),
            char_roles=char_roles,
            disabled_subgroups=disabled_subgroups,
            prefer_qwen=(synth == "espeech"),
            char_traits=char_traits,
            use_llm_director=(analysis_mode == "hybrid"),
            roster=roster,
            universe=resolved_universe,
        )
        if series_name:
            new = series_db.update(series_name, input_file, script, roster)
            report("roles", f"  Серия «{series_name}»: новых персонажей {new}, файл {series_db.path(series_name)}")
        series_db.save_book_series(input_file, series_name)

        # 0.9: имена и термины книги сразу получают одно ударение во всех падежах. Без LLM (ударения
        # ставит Silero), поэтому в любом режиме разметки и даже если модель не ответила
        try:
            from src import stress as stress_dict
            auto_names = [n for n in (roster or {}) if n not in ("Собеседник", "Собеседница", "Второй собеседник")]
            p_auto, n_auto = stress_dict.auto_terms(input_file, [e.get("text", "") for e in script],
                                                    auto_names, book_title, series_name,
                                                    universe=stress_dict.resolve_universe(universe, input_file, series_name))
            if n_auto:
                report("roles", f"  Ударения имён и терминов: {n_auto} новых слов закреплены, {p_auto}")
        except Exception as e:
            report("roles", f"  [Ударения] Не удалось закрепить ударения терминов: {e}")

        if analysis_mode == "hybrid":
            if roster:
                _rp = os.path.join(config.OUTPUT_DIR, f"{base_name}_characters.json")
                with open(_rp + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(roster, f, ensure_ascii=False, indent=1)
                os.replace(_rp + ".tmp", _rp)
                try:
                    from src import stress as stress_dict
                    names = [n for n in roster if n not in ("Собеседник", "Собеседница", "Второй собеседник")]
                    disputed = stress_dict.review_names(input_file, names, book_title, suggest_stresses(names))
                    report("roles", f"  Ударения в именах: {stress_dict.stress_path(input_file)}"
                                    + (f" (спорных: {disputed})" if disputed else ""))
                except Exception as e:
                    report("roles", f"  [Ударения] Не удалось подготовить подсказки: {e}")

        # Живое чтение: настроение сцены у каждой части (модель разметки); видно и правится в редакторе реплик
        if moods:
            _annotate_moods(script, base_name, report, "roles")

        # Сохраняем сценарий как глобально, так и персонально для книги
        save_script(script, config.SCRIPT_JSON_PATH)
        book_script_path = os.path.join(config.OUTPUT_DIR, f"{base_name}_script.json")
        save_script(script, book_script_path)

        narrators = sum(1 for s in script if s["type"] == "narrator")
        dialogues = sum(1 for s in script if s["type"] == "dialogue")
        chapters = sum(1 for s in script if s["type"] == "chapter_title")
        thoughts = sum(1 for s in script if s.get("is_thought"))
        speakers = {}
        for s in script:
            if s["type"] == "dialogue":
                name = s["speaker"]
                if name not in speakers:
                    speakers[name] = {"voice": s["voice"], "gender": s.get("gender", "?")}

        report("roles", f"  Глав: {chapters}")
        report("roles", f"  Авторских блоков: {narrators}")
        report("roles", f"  Реплик вслух: {dialogues - thoughts}")
        report("roles", f"  Внутренних мыслей: {thoughts}")
        report("roles", f"  Рассказчик: {narrator_voice}")
        report("roles", f"  Персонажей: {len(speakers)}")
        for name, info in speakers.items():
            report("roles", f"    {name} -> голос: {info['voice']} ({info['gender']})")

        if review_mode:
            report("review", f"РЕЖИМ РЕВЬЮ: Сценарий сохранён в {config.SCRIPT_JSON_PATH}")
            report("review", "Отредактируй поля 'speaker' и 'voice', затем запусти:")
            report("review", f"  python main.py \"{input_file}\" --from-script \"{config.SCRIPT_JSON_PATH}\"")
            return None

    # Старый сценарий мог быть сделан из испорченного файла: не тратим время на озвучку «�»
    problem = text_problem("\n".join(e.get("text", "") for e in script))
    if problem:
        fail(f"сценарий нельзя озвучить: {problem}")

    # ─── Шаг 3: Синтез речи на CPU ───
    if synth == "espeech":
        report("tts", "ЭТАП 3: Синтез речи (ESpeech на видеокарте ноутбука, голоса клонируются по образцам Silero)")
    else:
        report("tts", f"ЭТАП 3: Синтез речи (Silero {config.SILERO_MODEL_ID} + СНГ, {config.CPU_THREADS} потока CPU)")

    # Живое чтение: образцы под настроение есть только у голосов ноутбука. Настроение ставится до правок текста
    # ниже, чтобы ответы модели брались из того же кэша, что и при разметке
    if moods and synth != "espeech":
        report("tts", "  Живое чтение работает только с ESpeech: книга читается без настроения сцены")
        moods = False
    if moods and any(e.get("type") != "chapter_title" and "mood" not in e for e in script):
        _annotate_moods(script, base_name, report, "tts")

    # Словари ударений (общий + серии + книги): подставляем в текст для озвучки (сохранённый сценарий не меняется)
    from src import stress as stress_dict
    stress_series = series_name or stress_dict.book_series_name(input_file)
    # Вселенная: выбрана в вебе («warhammer40k», «none» = без неё) или определяется по книге
    stress_universe = stress_dict.resolve_universe(universe, input_file, stress_series or "")
    if universe:
        report("tts", f"  Вселенная выбрана вручную: {stress_dict.universe_title(stress_universe) if stress_universe else 'без вселенной'}")
    stress_forms = stress_dict.load_forms(input_file, stress_series, universe=stress_universe)
    # Апостроф и латинские буквы среди русских, до словарей: «шас'уи» = «шас’уи», «IХ легион» = «IX легион»
    from src.text_normalizer import fix_glyphs, fix_he_she
    script = [dict(e, text=fix_glyphs(e.get("text", ""))) for e in script]
    # «Он грохнула» -> «Она грохнула» (опечатка перевода), если по соседним абзацам речь не о мужчине
    he_she, recent = 0, []
    for k, e in enumerate(script):
        if e.get("type") == "chapter_title":
            recent = []
            continue
        t = e.get("text", "")
        new = fix_he_she(t, " ".join(recent[-2:]))
        if new != t:
            script[k] = dict(e, text=new)
            he_she += 1
        recent.append(t)
    if he_she:
        report("tts", f"  Опечатка «Он» при женском глаголе исправлена на «Она»: {he_she} мест")
    # «Как читать» (слово => как читать): раньше ударений, «Ваааа!» орков звучит «Вааах!»
    sayings = stress_dict.load_sayings(input_file, stress_series, universe=stress_universe)
    if sayings:
        script = [dict(e, text=stress_dict.apply_sayings(e.get("text", ""), sayings)) for e in script]
        report("tts", "  Как читать: " + ", ".join(f"{w} → {s}" for w, s in sayings))
    u_flags = stress_dict.detect_universe_book_flags(" ".join(e.get("text", "") for e in script), stress_universe)
    if any(u_flags.values()):
        script = [dict(e, text=stress_dict.apply_universe_contextual(e.get("text", ""), stress_universe, u_flags)) for e in script]
        active_f = [k for k, v in u_flags.items() if v]
        report("tts", "  Контекстные правила вселенной: " + ", ".join(active_f))
    # Правила вселенной (шапка словаря «# правила:»): номер мира числом, «на Истваане V» -> «на Истваане пять»
    if "номер-название" in stress_dict.universe_rules(stress_universe):
        from src.text_normalizer import roman_after_names
        script = [dict(e, text=roman_after_names(e.get("text", ""))) for e in script]
        report("tts", "  Номера миров числом: «Истваан V» → «Истваан пять»")
    if stress_forms:
        script = [dict(e, text=stress_dict.apply(e.get("text", ""), stress_forms)) for e in script]
        n_common = len(stress_dict.parse(stress_dict.read_common()))
        n_universe = len(stress_dict.parse(stress_dict.read_universe(stress_universe)))
        n_series = len(stress_dict.parse(stress_dict.read_series(stress_series)))
        n_book = len(stress_dict.parse(stress_dict.read_text(input_file)))
        universe_part = f" + вселенной «{stress_universe}» {n_universe}" if stress_universe else ""
        report("tts", f"  Словари ударений: общий {n_common}{universe_part} + серии {n_series} + книги {n_book} записей"
                      f" ({len(stress_forms)} форм)")
    # «все/всё» там, где соседние слова подсказывают однозначно (Silero сам часто ошибается: «Всё засмеялись»)
    from src import yoficator as _yo
    script = [dict(e, text=stress_dict.mark_vse(_yo.yoficate(e.get("text", ""), mark_vse_pl=True))) for e in script]
    # Составные цвета: т+ёмно-синий, ч+ёрно-белый (обе модели читают первую часть как наречие «темн+о»),
    # смысловые омографы по подсказкам в тексте: «зам+ок на двери», «з+амок короля», «горячие г+убы»
    from src import homographs
    script = [dict(e, text=homographs.mark_context(homographs.mark_compounds(e.get("text", "")))) for e in script]

    from src.tts_engine import ESpeechUnavailable
    try:
        engine = TTSEngine(synth=synth)
    except ESpeechUnavailable as e:
        fail(str(e))

    # Просторечное написание («диталями», «сиводня»): ударение как в настоящем слове («дит+алями», «сив+одня»),
    # только у тех, кто так говорит (орки, деревенские). Ударятор грузится, только если такие слова нашлись
    script, dialect = stress_dict.mark_dialect(script, lambda t: engine._get_accentor()(t))
    if dialect:
        top = sorted(dialect.items(), key=lambda kv: -kv[1])[:8]
        report("tts", f"  Просторечие: {sum(dialect.values())} слов ({len(dialect)} разных), например "
                      + ", ".join(w for w, _ in top))

    # Омографы: где Silero и RUAccent (ноутбук) расходятся, решает правило по части речи (src/homographs.py)
    if synth == "espeech" and getattr(config, "HOMOGRAPH_VOTE", True):
        t_h = time.time()
        last_h = [t_h]

        # Шаг идёт до первой реплики, на книгу 15-20 минут: без этих строк журнал и веб стоят на 10%,
        # а worker видит отмену только по новой строке вывода
        def homograph_progress(done, total):
            now = time.time()
            if now - last_h[0] >= 30 or done == total:
                last_h[0] = now
                report("tts", f"  Омографы: {done} из {total} реплик сверено с RUAccent на ноутбуке "
                              f"({(now - t_h) / 60:.0f} мин), потом начнётся синтез")

        report("tts", "  Омографы: сверяю ударения с RUAccent на ноутбуке (около 4 мин на 1000 новых реплик)")
        try:
            script, hs = homographs.resolve(script, engine._get_accentor(), cache_path=os.path.join(
                config.CACHE_DIR, "homographs", f"{re.sub(r'[^0-9A-Za-zА-Яа-яЁё_.-]', '_', base_name)[:60]}.json"),
                progress=homograph_progress)
            if hs["skipped"]:
                report("tts", "  Омографы: ноутбук недоступен, ударения в омографах ставит только Silero")
            else:
                report("tts", f"  Омографы: спорных {hs['disputes']}, по правилу взято у RUAccent {hs['rua']}, "
                              f"у Silero {hs['disputes'] - hs['rua']} ({time.time() - t_h:.0f} с)")
        except Exception as e:  # второе мнение не должно останавливать озвучку
            report("tts", f"  Омографы: шаг пропущен ({type(e).__name__}: {e})")

    def tts_progress(current, total, speaker, voice, text_preview):
        report("tts", f"  [{current}/{total}] {speaker} ({voice}) | \"{text_preview}\"")

    # У каждого запуска своя папка частей: два одновременных запуска (бот и веб) не портят друг другу книгу
    run_dir = os.path.join(config.AUDIO_PARTS_DIR, f"run_{base_name[:40]}_{os.getpid()}_{int(time.time())}")
    _RUN_DIRS.append(run_dir)  # при отмене задачи (SIGTERM от worker) main() уберёт папку сам
    try:
        generated_files = engine.generate_audio_for_script(script, progress_callback=tts_progress, parts_dir=run_dir,
                                                           exclude=set(excluded_voices), moods=moods)
    except ESpeechUnavailable as e:
        shutil.rmtree(run_dir, ignore_errors=True)
        fail(str(e))

    try:
        from src.tts_engine import prune_audio_cache
        pruned = prune_audio_cache(
            engine.cache_dir,
            max_gb=getattr(config, "AUDIO_CACHE_MAX_GB", 30.0),
            max_days=getattr(config, "AUDIO_CACHE_MAX_DAYS", 60),
        )
        if pruned["removed_fallback"] or pruned["removed_lru"]:
            freed_mb = pruned["freed_bytes"] / (1024 ** 2)
            print(
                f"[Кэш] Очистка LRU: убрано fallback={pruned['removed_fallback']}, "
                f"старых={pruned['removed_lru']} (освобождено {freed_mb:.1f} МБ)",
                flush=True,
            )
    except Exception:
        pass

    # Если после очистки текста озвучивать почти нечего, это сломанная книга, а не готовая аудиокнига
    speakable = sum(1 for e in script if e.get("text", "").strip() and e.get("type") != "chapter_title")
    if speakable >= 10 and len(generated_files) < 0.5 * speakable:
        shutil.rmtree(run_dir, ignore_errors=True)
        fail(f"озвучено только {len(generated_files)} фрагментов из {speakable}: "
             "текст после очистки пустой, проверь кодировку и содержимое книги")

    # ─── Шаг 4: Сборка аудиокниги ───
    report("assemble", f"ЭТАП 4: Сборка аудиокниги (Формат: {export_format.upper()}, скорость: {config.speed_label(speed)})")

    cover_to_use = cover_image_path if os.path.exists(cover_image_path) else None

    assembler = AudioAssembler()
    results = assembler.assemble(
        generated_files=generated_files,
        base_output_path=base_output,
        export_format=export_format,
        cover_image_path=cover_to_use,
        book_title=book_title,
        author=author,
        jingle_style=jingle_style,
        speed=speed,
    )

    if not (results.get("mp3") or results.get("m4b")):
        report("error", f"ОШИБКА: аудиофайлы не собраны, части сохранены в {run_dir}")
        _RUN_DIRS.remove(run_dir)
        return None
    shutil.rmtree(run_dir, ignore_errors=True)

    report("done", "=" * 60)
    report("done", "ГОТОВО! Результаты генерации:")
    if results.get("mp3"):
        report("done", f"  🎵 MP3: {results['mp3']}")
    if results.get("m4b"):
        report("done", f"  📚 M4B: {results['m4b']}")
    report("done", "=" * 60)

    return results


def main():
    config.load_custom_jingles()
    parser = argparse.ArgumentParser(
        description=f"{config.PROJECT_NAME} — генератор многоголосых аудиокниг"
    )
    parser.add_argument("input_file", help="Входной файл книги (.fb2, .txt, .epub, .doc, .docx, .rtf, .html, .zip)")
    parser.add_argument(
        "--format",
        choices=["both", "mp3", "m4b"],
        default=config.DEFAULT_EXPORT_FORMAT,
        help="Выходной формат: mp3, m4b или both (по умолчанию: both)",
    )
    parser.add_argument(
        "--narrator",
        default=config.DEFAULT_NARRATOR_VOICE,
        help=f"Голос рассказчика (по умолчанию: {config.DEFAULT_NARRATOR_VOICE})",
    )
    parser.add_argument(
        "--exclude",
        default="",
        help="Исключить голоса (через запятую, напр.: baya,xenia)",
    )
    parser.add_argument(
        "--exclude-subgroups",
        default="",
        help="Отключённые подгруппы голосов (через запятую)",
    )
    parser.add_argument(
        "--review",
        action="store_true",
        help="Остановиться после создания script.json для ручной правки",
    )
    parser.add_argument(
        "--from-script",
        default=None,
        help="Продолжить синтез из готового script.json",
    )
    parser.add_argument(
        "--no-thought-fx",
        action="store_true",
        help="Отключить акустический фильтр для мыслей персонажей",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Очистить кэш аудиосегментов перед стартом",
    )

    parser.add_argument(
        "--jingle",
        choices=list(getattr(config, "JINGLE_STYLES", {"none": {}})),
        default=getattr(config, "DEFAULT_JINGLE_STYLE", "none"),
        help="Стиль музыкальных отбивок между главами (по умолчанию: none)",
    )
    parser.add_argument(
        "--mode",
        choices=["heuristic", "hybrid"],
        default=getattr(config, "DEFAULT_ANALYSIS_MODE", "hybrid"),
        help="Режим анализа: heuristic (парсер) или hybrid (парсер + CPU LLM)",
    )

    parser.add_argument(
        "--series",
        default="",
        help="Серия книг: персонажи и их голоса общие для всех книг серии (по умолчанию из FB2 или названия «Серия: книга»)",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=getattr(config, "DEFAULT_SPEED", 1.0),
        help=f"Скорость чтения, {config.SPEED_MIN}-{config.SPEED_MAX} (1.0 обычная, 1.2 на 20%% быстрее); высота голоса не меняется",
    )

    parser.add_argument(
        "--synth",
        default="silero",
        choices=["silero", "espeech"],
        help="Синтез: silero (процессор Freeman) или espeech (видеокарта ноутбука через ssh-туннель)",
    )

    parser.add_argument(
        "--universe",
        default="",
        help="Вселенная для словаря ударений и правил чтения: имя словаря из universes/ (warhammer40k), "
             "none = без вселенной; по умолчанию определяется по книге",
    )
    parser.add_argument(
        "--moods",
        action="store_true",
        help="Живое чтение: модель разметки ставит настроение сцены, голоса с образцами под настроение читают ими "
             "(только --synth espeech)",
    )

    args = parser.parse_args()

    if not os.path.exists(args.input_file):
        print(f"ОШИБКА: Файл не найден: {args.input_file}", flush=True)
        sys.exit(1)

    if args.no_thought_fx:
        config.ENABLE_THOUGHT_EFFECT = False

    if args.clear_cache and os.path.exists(config.CACHE_DIR):
        print(f"[КЭШ] Очистка кэша: {config.CACHE_DIR}", flush=True)
        shutil.rmtree(config.CACHE_DIR, ignore_errors=True)
        os.makedirs(config.CACHE_DIR, exist_ok=True)

    excluded = [v.strip() for v in args.exclude.split(",") if v.strip()]
    excluded_subgroups = [s.strip() for s in args.exclude_subgroups.split(",") if s.strip()]

    # Отмена задачи в боте/вебе: worker шлёт SIGTERM. По умолчанию процесс умирает сразу и папка частей
    # (сотни МБ) остаётся навсегда; через SystemExit срабатывает finally ниже
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(143))
    try:
        result = run_pipeline(
            input_file=args.input_file,
            narrator_voice=args.narrator,
            excluded_voices=excluded,
            disabled_subgroups=excluded_subgroups,
            review_mode=args.review,
            from_script=args.from_script,
            export_format=args.format,
            jingle_style=args.jingle,
            analysis_mode=args.mode,
            speed=args.speed,
            series_name=args.series,
            synth=args.synth,
            universe=args.universe,
            moods=args.moods,
        )
    except PipelineError:
        sys.exit(1)
    finally:
        for d in _RUN_DIRS:
            shutil.rmtree(d, ignore_errors=True)

    if result is None and not args.review:
        sys.exit(1)


if __name__ == "__main__":
    main()
