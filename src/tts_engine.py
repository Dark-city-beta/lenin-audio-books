"""
Lenin Audio Books 0.4: мульти-TTS движок.

Движки (поле "engine" в config.VOICE_CATALOG):
  silero      Silero v5_6_ru, 5 голосов, сам ставит ударения и решает омографы
  silero_cis  Silero v5_cis_base, 29 русских голосов ru_*, ударения ставит silero-stress
  espeech     (режим всей книги, synth="espeech") ESpeech-TTS RL-V2 на видеокарте ноутбука: каждый голос
              каталога клонируется по образцу, который он сам прочитал; ударения: гибрид Silero + RUAccent

Принципы:
1. Строгий лимит потоков CPU (torch.set_num_threads), защита сервера Freeman.
2. Всё работает офлайн: модели Silero грузятся из локальных файлов (models/silero), ESpeech на ноутбуке
   в своей сети. Облачный Edge TTS убран 09.12.2026: интернет через VPN бывает недоступен.
3. Кэш сегментов по SHA-256 от (модель, голос, текст). Ошибки в кэш не попадают.
4. Единый формат аудио: 48000 Гц, моно, float32.
"""
import os
import shutil
import hashlib
import base64
import concurrent.futures
import io
import json
import re
import atexit
import subprocess
import tempfile
import time
from xml.sax.saxutils import escape as xml_escape
from typing import List, Dict, Callable, Optional, Tuple

import torch
import soundfile as sf
import numpy as np
from pydub import AudioSegment

import config
from src.text_utils import split_into_chunks, clean_for_tts
from src.text_normalizer import spoken_heading
from src import qwen_text

# ─── Единый темп голосов (08.12.2026) ───────────────────────────────────
# Голоса каталога от природы читают с разной скоростью: одни и те же три абзаца eugene прочитывает за 20 с,
# рассказчик ru_alexandr за 25 с, ru_ramilia за 37 с. В ESpeech это расходилось дальше (образец eugene в 1,25
# раза быстрее рассказчика -> паузы, гудение, повторы). Владелец проекта: один «x1» для всех голосов,
# а скорость из веба (0,85, 1,25) одинаково ускоряет всю книгу при сборке. Поэтому каждый голос читает на
# той ступени скорости Silero (SSML prosody), которая ближе всего к темпу рассказчика, остаток (до 10%)
# в режиме Silero добирается ffmpeg atempo (высота голоса не меняется). Образец для ESpeech читается на
# той же ступени, остаток выравнивает калибровка сервера.
# Замер раз на голос, итог в <кэш>/voice_tempo.json.
TEMPO_TEXTS = (
    "Он поднял руки и потёр глаза. Осколки серебра в груди сместились ближе к стучащим сердцам.",
    "Навигатор оглянулся. В комнате было темно. Светосферы не горели. Даже те, что парили на суспензорных "
    "полях и работали от собственных батарей, погасли.",
    "Павел оглянулся на коренастого чекиста. Работая руками, плечами и кое-где кулаками, взбираясь на чужие "
    "плечи, Павел всё же пробрался в середину вагона.",
)
SILERO_RATES = ("x-slow", "slow", "medium", "fast", "x-fast")
TEMPO_VERSION = "1"
_HEAD_GLAVA = re.compile(r"^(\s*)(глава)(?![а-яё+])", re.I)

try:
    # NNPACK не поддерживается этим процессором и засоряет лог сотней предупреждений
    torch.backends.nnpack.set_flags(False)
except Exception:
    pass


class ESpeechUnavailable(RuntimeError):
    """Сервер ESpeech на ноутбуке не отвечает. Озвучка останавливается (голоса в книге не должны смешиваться),
    готовые реплики остаются в кэше: повторный запуск продолжит с того же места."""


class TTSEngine:
    """Синтез речи: Silero v5_6 + Silero CIS на процессоре или ESpeech на видеокарте ноутбука."""

    last_engine = ""  # чем на ноутбуке озвучена последняя реплика: espeech, qwen, espeech-fallback
    qwen_fallback = 0  # реплик голосов Qwen, прочитанных запасным ESpeech-клоном

    def __init__(self, synth: str = "silero"):
        config.load_custom_voices()
        self.synth = synth if synth in ("silero", "espeech") else "silero"
        self.cpu_threads = getattr(config, "CPU_THREADS", 4)
        torch.set_num_threads(self.cpu_threads)
        print(f"[TTS 0.4] Лимит CPU потоков: {self.cpu_threads}", flush=True)

        self.device = torch.device("cpu")
        self.sample_rate = config.SILERO_SAMPLE_RATE
        self._models: Dict[str, object] = {}
        self._accentor = None

        # В режиме ESpeech/Qwen модель Silero не нужна: грузим её лениво только при реальном обращении
        self.model = self._get_model("silero") if self.synth != "espeech" else None

        self.cache_dir = getattr(config, "CACHE_DIR", os.path.join(config.OUTPUT_DIR, "cache"))
        os.makedirs(self.cache_dir, exist_ok=True)

        self.available_speakers = list(config.VOICE_CATALOG.keys())
        self._espeech_voices = set()
        self._espeech_server_voices = {}
        self._fallback_noted = set()
        self._silero_plan = {}  # голос ESpeech -> голос Silero для текущей книги (plan_silero_voices)
        self._ref_tags = {}
        self._ref_f0s = {}  # голос -> медиана высоты его образца (проверка дубля Qwen, _ref_f0)
        if self.synth == "espeech":
            self._espeech_hello()

        print(f"[TTS 0.4] Готово. Голосов в каталоге: {len(self.available_speakers)}", flush=True)

    # ─── Загрузка моделей ──────────────────────────────────────────────

    def _get_model(self, engine: str):
        if engine in self._models:
            return self._models[engine]
        model_id, path = config.SILERO_MODEL_FILES[engine]
        t = time.time()
        if os.path.exists(path):
            print(f"[TTS 0.4] Загрузка Silero {model_id} из {path}...", flush=True)
            model = torch.package.PackageImporter(path).load_pickle("tts_models", "model")
        else:
            print(f"[TTS 0.4] Файл {path} не найден, загрузка {model_id} через torch.hub...", flush=True)
            model, _ = torch.hub.load(
                repo_or_dir="snakers4/silero-models", model="silero_tts",
                language="ru", speaker=model_id, trust_repo=True,
            )
        model.to(self.device)
        torch.set_num_threads(self.cpu_threads)
        self._models[engine] = model
        print(f"[TTS 0.4] Silero {model_id} загружена за {time.time() - t:.1f} с", flush=True)
        return model

    def _get_accentor(self):
        if self._accentor is None:
            from silero_stress import load_accentor
            self._accentor = load_accentor()
            # silero_stress при импорте ставит torch.set_num_threads(1): возвращаем свой лимит
            torch.set_num_threads(self.cpu_threads)
            print("[TTS 0.4] Модуль ударений silero-stress загружен", flush=True)
        return self._accentor

    # ─── Вспомогательное ───────────────────────────────────────────────

    @staticmethod
    def voice_info(voice: str) -> Dict:
        """Голос каталога или его образец под настроение («wh_commissar.calm», config.MOOD_VOICES)."""
        return config.VOICE_CATALOG.get(voice) or getattr(config, "MOOD_VOICES", {}).get(voice, {})

    def silero_voice(self, voice: str) -> str:
        """Голос для режима Silero. Голоса ESpeech по записи (фэнтези) звучат своим запасным голосом Silero."""
        info = self.voice_info(voice)
        if not info:
            return voice
        native = info.get("engine") in config.SILERO_MODEL_FILES
        declared = voice if native else self._declared_fallback(voice)
        pick = self._silero_plan.get(voice, declared)
        if pick != voice and voice not in self._fallback_noted:
            self._fallback_noted.add(voice)
            why = f" ({declared} в этой книге уже у более частого голоса)" if pick != declared else ""
            head = f"голос {voice}" if native else f"голос {voice} есть только в ESpeech,"
            print(f"[TTS] {head} в режиме Silero звучит {pick}{why}", flush=True)
        return pick

    def _declared_fallback(self, voice: str) -> str:
        fallback = self.voice_info(voice).get("fallback")
        return fallback if fallback in config.VOICE_CATALOG else config.DEFAULT_NARRATOR_VOICE

    def plan_silero_voices(self, script: List[Dict], exclude=()) -> Dict[str, str]:
        """Режим Silero: голоса ESpeech звучат запасными голосами Silero, а запасной у многих один
        (у девяти готовых голосов это eugene). Без плана Архаон, Шрек и рассказчик Стэнли прозвучали бы одним
        голосом. План: голоса книги по числу реплик (рассказчик первый) берут свой голос Silero (у голоса ESpeech
        это заявленный запасной); если его уже взял более частый голос, берётся свободный голос Silero того же
        пола с ближайшей высотой, не исключённый и не занятый другим голосом книги. Свободных нет: свой."""
        counts, first = {}, {}
        for i, e in enumerate(script):
            v = e.get("voice")
            if v in config.VOICE_CATALOG and not config.VOICE_CATALOG[v].get("fx_base"):
                counts[v] = counts.get(v, 0) + 1
                first.setdefault(v, i)
        native = {v for v in counts if self.voice_info(v).get("engine") in config.SILERO_MODEL_FILES}
        wanted = {v if v in native else self._declared_fallback(v) for v in counts}  # свои голоса книги
        taken, plan = set(), {}
        for v in sorted(counts, key=lambda v: (-counts[v], first[v])):
            info = self.voice_info(v)
            pick = v if v in native else self._declared_fallback(v)
            if pick in taken:
                free = [c for c, ci in config.VOICE_CATALOG.items()
                        if ci.get("engine") in config.SILERO_MODEL_FILES and ci.get("auto_cast", True)
                        and ci.get("gender") == info.get("gender") and c not in taken and c not in exclude]
                # сначала голоса, которые в книге никому не нужны, чтобы не сдвигать запасные других голосов
                free = [c for c in free if c not in wanted] or [c for c in free if c not in native]
                if free:
                    f0 = info.get("f0") or 0
                    pick = min(free, key=lambda c: (abs((config.VOICE_CATALOG[c].get("f0") or 0) - f0), c))
            plan[v] = pick
            taken.add(pick)
        return plan

    def _ref_tag(self, voice: str) -> str:
        """Для голоса по записи: отпечаток образца в ключе кэша (новый образец = новые реплики)."""
        ref = self.voice_info(voice).get("ref_wav")
        if not ref:
            return ""
        if voice not in self._ref_tags:
            info = self.voice_info(voice)
            with open(ref, "rb") as _rf:
                ref_bytes = _rf.read()
            h = hashlib.sha256(ref_bytes + info["ref_text"].encode("utf-8"))
            extra = {k: info[k] for k in ("pause", "rvc", "qwen", "fx") if info.get(k)}
            if extra:  # другая модель RVC, паузы, Qwen или эффект = другие реплики; у голосов без них ключ прежний
                h.update(json.dumps(extra, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            if info.get("qwen"):  # модель Qwen и поправка темпа голоса = другие реплики
                h.update(f"|{config.QWEN_TAG}|k:{self._qwen_k(voice):.3f}|{qwen_text.RULES_TAG}".encode("utf-8"))
            tag = getattr(config, "ESPEECH_REF_TEMPO_TAG", "")
            if tag:  # новая калибровка темпа голосов по записи = новые реплики (у остальных голосов кэш прежний)
                h.update(("|tempo:" + tag).encode("utf-8"))
            lufs = getattr(config, "REF_VOICE_LUFS", None)
            if lufs is not None:  # другой уровень громкости = новые реплики
                h.update(f"|lufs:{lufs}|both".encode("utf-8"))  # both: тихие реплики тоже поднимаются (10.12.2026)
            self._ref_tags[voice] = "@" + h.hexdigest()[:12]
        return self._ref_tags[voice]

    def _cache_key(self, voice: str, text: str) -> str:
        if self.synth == "espeech":
            key = f"{config.ESPEECH_TAG}|{voice}{self._ref_tag(voice)}|{text}"
            if self.voice_info(voice).get("qwen") and len(text) > config.QWEN_SERVER_CHUNK:
                key += f"|whole:{config.QWEN_WHOLE_MAX}:{config.QWEN_LONG_CHUNK}"  # абзац целиком (16.12.2026)
            return hashlib.sha256(key.encode("utf-8")).hexdigest()
        info = self.voice_info(voice)
        engine = info.get("engine", "silero")
        model_tag = config.SILERO_MODEL_FILES.get(engine, ("?",))[0]
        content_key = f"{model_tag}|{voice}|{text}"
        vt = self.voice_tempo(voice)
        if vt.get("rate") not in (None, "medium") or vt.get("stretch", 1.0) != 1.0:
            content_key += f"|tempo:{vt.get('rate')}:{vt.get('stretch', 1.0):.3f}"
        if len(text) > config.TTS_MAX_CHUNK_LENGTH:
            content_key += "|p2"  # стыки кусков с паузой как между предложениями (декабрь 2026)
        content_key = content_key.encode("utf-8")
        return hashlib.sha256(content_key).hexdigest()

    # ─── Озвучка сценария ──────────────────────────────────────────────

    def _cache_path(self, voice: str, text: str) -> str:
        return os.path.join(self.cache_dir, f"{self._cache_key(voice, text)}.wav")

    @staticmethod
    def _cache_ok(path: str) -> bool:
        if not os.path.exists(path):
            return False
        try:
            if os.path.getsize(path) <= 44:
                os.remove(path)
                return False
            with open(path, "rb") as _fh:
                hdr = _fh.read(12)
            if len(hdr) < 12 or hdr[:4] != b"RIFF" or hdr[8:12] != b"WAVE":
                os.remove(path)
                return False
            info = sf.info(path)
            if info.frames <= 0 or info.samplerate <= 0:
                os.remove(path)
                return False
            return True
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            return False

    @staticmethod
    def _touch_cache(path: str) -> None:
        """Обновляет mtime файла при попадании в кэш, чтобы prune_audio_cache работал как настоящий LRU."""
        try:
            os.utime(path, None)
        except OSError:
            pass

    def _store(self, audio_tensor: torch.Tensor, cache_file: str) -> None:
        audio_data = self._cap_audio_peak(audio_tensor.squeeze().detach().cpu().numpy())
        tmp = cache_file + ".tmp.wav"
        sf.write(tmp, audio_data, self.sample_rate)
        os.replace(tmp, cache_file)  # атомарно: недописанный файл не попадёт в кэш

    def render_line(self, text: str, voice: str, is_title: bool = False) -> Tuple[str, str, bool]:
        """Возвращает (путь к wav в кэше, фактический голос, взято ли из кэша)."""
        info = self.voice_info(voice)
        fx = info.get("fx")
        # Эффект поверх другого голоса: голос каталога (техножрец = ru_kejilgan + magos3b) или, в режиме Silero,
        # запасной голос Silero у голоса по записи с эффектом (демон). Основа берётся своим путём и из своего кэша.
        base = info.get("fx_base") or (self.silero_voice(voice) if fx and self.synth != "espeech" else None)
        if fx and base:
            base_file, _, _ = self.render_line(text, base)
            key = hashlib.sha256(f"fx:{self._fx_cache_tag(fx)}|{os.path.basename(base_file)}".encode("utf-8")).hexdigest()
            cache_file = os.path.join(self.cache_dir, f"{key}.wav")
            if self._cache_ok(cache_file):
                self._touch_cache(cache_file)
                return cache_file, voice, True
            x, _ = sf.read(base_file, dtype="float32")
            self._store(self._apply_fx(torch.from_numpy(x), fx), cache_file)
            return cache_file, voice, False
        if self.synth != "espeech":
            voice = self.silero_voice(voice)
        cache_file = self._cache_path(voice, text)
        if self._cache_ok(cache_file):
            self._touch_cache(cache_file)
            return cache_file, voice, True
        if self.synth == "espeech":
            audio = self._synthesize_espeech(text, voice, is_title=True) if is_title else self._synthesize_espeech(text, voice)
            if info.get("qwen") and self.last_engine != "qwen":
                # Qwen не ответил, реплику прочитал запасной ESpeech-клон: кладём её рядом, а не в основной ключ,
                # чтобы при следующем запуске реплика снова пошла в Qwen
                self.qwen_fallback += 1
                cache_file = cache_file[:-4] + ".espeech.wav"
                self._store(audio, cache_file)
                return cache_file, voice, False
            self._store(audio, cache_file)
            if info.get("qwen") and self.last_engine == "qwen":
                stale_fb = cache_file[:-4] + ".espeech.wav"
                if os.path.exists(stale_fb):
                    try:
                        os.remove(stale_fb)
                    except OSError:
                        pass
        else:
            self._store(self._synthesize(text, voice, precleaned=True), cache_file)
        return cache_file, voice, False

    def _line_engine_key(self, voice: str):
        """Ключ группировки реплик для минимизации переключений VRAM (0: qwen, 1: espeech, 2: rvc)."""
        info = self.voice_info(voice)
        base = info.get("fx_base") or voice
        binfo = self.voice_info(base)
        if binfo.get("qwen"):
            return (0, base)
        if binfo.get("rvc"):
            rvc_cfg = binfo.get("rvc") or {}
            model_name = rvc_cfg.get("model", "") if isinstance(rvc_cfg, dict) else str(rvc_cfg)
            return (2, f"{model_name}|{base}")
        return (1, base)

    def _is_line_cached(self, cleaned_text: str, voice: str) -> bool:
        """Быстрая проверка, готова ли реплика уже в кэше (без обращения к ноутбуку)."""
        info = self.voice_info(voice)
        fx = info.get("fx")
        base = info.get("fx_base") or (self.silero_voice(voice) if fx and self.synth != "espeech" else None)
        if fx and base:
            base_cache = self._cache_path(base, cleaned_text)
            if not self._cache_ok(base_cache):
                return False
            key = hashlib.sha256(f"fx:{self._fx_cache_tag(fx)}|{os.path.basename(base_cache)}".encode("utf-8")).hexdigest()
            return self._cache_ok(os.path.join(self.cache_dir, f"{key}.wav"))
        eff_voice = voice if self.synth == "espeech" else self.silero_voice(voice)
        return self._cache_ok(self._cache_path(eff_voice, cleaned_text))

    def generate_audio_for_script(
        self,
        script: List[Dict],
        progress_callback: Optional[Callable] = None,
        parts_dir: Optional[str] = None,
        exclude=(),
        moods: bool = False,
    ) -> List[Dict]:
        """
        Генерирует .wav файлы для каждой записи сценария с SHA-256 кэшированием.

        Args:
            parts_dir: папка для частей этого запуска (по умолчанию config.AUDIO_PARTS_DIR)
            moods: живое чтение (только ESpeech): голос читает образцом под настроение части (entry["mood"])

        Returns:
            список словарей {"part_id", "filepath", "type", "is_thought", "voice", "mood"}
        """
        from src import moods as moods_mod
        moods = moods and self.synth == "espeech"
        parts_dir = parts_dir or config.AUDIO_PARTS_DIR
        # exclude: голоса, исключённые пользователем, в замену не идут
        self._silero_plan = self.plan_silero_voices(script, exclude) if self.synth != "espeech" else {}
        self._fallback_noted = set()
        os.makedirs(parts_dir, exist_ok=True)
        total = len(script)
        generated_files = []
        cache_hits = 0
        errors = 0
        scene_pending = False  # новая сцена началась с пропущенной (пустой) реплики: пауза уходит следующей

        # Голые номера глав («I. Сны», «II. Братство») читаем как «Глава первая», только если таких заголовков
        # в книге хотя бы два: одиночный «5. Ариман: Первый принц» это номер рассказа в цикле.
        # «Глава 1», «Часть 2» читаются порядковым числом всегда («Глава первая», «Часть вторая»)
        numbered_heads = sum(1 for e in script if e.get("type") == "chapter_title"
                             and spoken_heading(e.get("text", "")) != spoken_heading(e.get("text", ""), bare=False)) >= 2
        # Пропуски слов: новые реплики ESpeech фоном распознаются, после прохода чинятся (src/asr_guard.py)
        guard = None
        if self.synth == "espeech":
            from src.asr_guard import Guard
            guard = Guard.start(config)
            if guard:
                print("[Проверка] реплики ESpeech проверяются распознаванием речи (пропуски слов)", flush=True)
        self.qwen_fallback = 0  # счёт запасных клонов за эту книгу
        # Подготовка списка задач в исходном порядке сценария (сохраняем scene_pending и пропуски)
        tasks = []
        for i, entry in enumerate(script):
            part_id = entry["part_id"]
            voice = entry["voice"]
            text = entry["text"]
            speaker = entry["speaker"]
            is_telepathy = bool(entry.get("is_telepathy") or entry.get("mind"))
            is_thought = bool(entry.get("is_thought", False) or is_telepathy)

            if voice not in config.VOICE_CATALOG:
                # Убранные голоса (облачный Edge) в старых сценариях: их прежний запасной голос
                new = getattr(config, "RETIRED_VOICES", {}).get(voice, config.DEFAULT_NARRATOR_VOICE)
                print(f"  ПРЕДУПРЕЖДЕНИЕ: голоса '{voice}' нет в каталоге, используем '{new}'", flush=True)
                voice = new
            mood = entry.get("mood") if moods and entry["type"] != "chapter_title" else None
            if mood:  # образец голоса под настроение сцены, если он у голоса есть
                voice = moods_mod.voice_for(voice, mood)

            filepath = os.path.join(parts_dir, f"part_{part_id:05d}.wav")
            # Заголовок «IV. Название» читается как «Глава четвёртая. Название», в оглавлении остаётся как есть
            head = spoken_heading(text, bare=numbered_heads) if entry["type"] == "chapter_title" else text
            cleaned_text = clean_for_tts(head, keep_ellipsis=self.synth == "espeech")
            if entry["type"] == "chapter_title":  # Silero ставит «глав+а» (как «глава́ семьи»): «Гл+ава первая»
                cleaned_text = _HEAD_GLAVA.sub(lambda m: m.group(1) + m.group(2)[:2] + "+" + m.group(2)[2:], cleaned_text)

            if not cleaned_text or len(cleaned_text) < 2:
                print(f"  [{i+1}/{total}] ПРОПУСК (пустой текст): \"{text[:50]}\"", flush=True)
                scene_pending = scene_pending or bool(entry.get("scene_start"))
                continue
            scene_start = bool(entry.get("scene_start")) or scene_pending
            scene_pending = False
            tasks.append({
                "orig_idx": len(tasks),
                "script_idx": i,
                "part_id": part_id,
                "voice": voice,
                "text": text,
                "cleaned_text": cleaned_text,
                "speaker": speaker,
                "is_thought": is_thought,
                "is_telepathy": is_telepathy,
                "filepath": filepath,
                "entry_type": entry["type"],
                "pid": entry.get("pid"),
                "scene_start": scene_start,
                "mood": mood,
            })

        # В режиме ESpeech/Qwen группируем некэшированные реплики по движку и голосу:
        # убирает перезагрузки VRAM между Qwen / ESpeech / RVC и позволяет слать безопасные батчи 2-3 на GPU.
        exec_order = list(range(len(tasks)))
        cached_flags = [False] * len(tasks)
        if self.synth == "espeech" and len(tasks) > 1:
            cached_flags = [self._is_line_cached(t["cleaned_text"], t["voice"]) for t in tasks]
            eng_keys = [self._line_engine_key(t["voice"]) for t in tasks]
            uncached_idxs = [idx for idx, c in enumerate(cached_flags) if not c]
            if len(uncached_idxs) > 1:
                distinct_keys = {eng_keys[idx] for idx in uncached_idxs}
                if len(distinct_keys) > 1:
                    first_seen = {}
                    for idx in uncached_idxs:
                        vk = eng_keys[idx]
                        if vk not in first_seen:
                            first_seen[vk] = idx
                    exec_order.sort(key=lambda idx: (
                        0 if cached_flags[idx] else 1,
                        (0, 0) if cached_flags[idx] else (eng_keys[idx][0], first_seen[eng_keys[idx]]),
                        idx,
                    ))
                    by_bucket = {0: 0, 1: 0, 2: 0}
                    for idx in uncached_idxs:
                        by_bucket[eng_keys[idx][0]] = by_bucket.get(eng_keys[idx][0], 0) + 1
                    print(
                        f"[TTS 0.4] Группировка синтеза по движку и голосу: "
                        f"кэш={len(tasks) - len(uncached_idxs)}, qwen={by_bucket[0]}, "
                        f"espeech={by_bucket[1]}, rvc={by_bucket[2]}",
                        flush=True,
                    )

        generated_slots: List[Optional[Dict]] = [None] * len(tasks)
        work_total = len(tasks)
        step_num = 0

        def _report_step(t: Dict) -> None:
            nonlocal step_num
            step_num += 1
            tp = t["cleaned_text"][:50] + "..." if len(t["cleaned_text"]) > 50 else t["cleaned_text"]
            if progress_callback:
                progress_callback(step_num, work_total, t["speaker"], t["voice"], tp)
            else:
                print(f"  [{step_num}/{work_total}] {t['speaker']} ({t['voice']}) | \"{tp}\"", flush=True)

        def _finalize_file(tidx: int, cache_file: str, used_voice: str, from_cache: bool) -> None:
            nonlocal cache_hits
            t = tasks[tidx]
            cache_hits += int(from_cache)
            shutil.copyfile(cache_file, t["filepath"])
            self._ensure_wav_peak(t["filepath"])
            fx_base = self.voice_info(used_voice).get("fx_base")
            check = self._cache_path(fx_base, t["cleaned_text"]) if fx_base else cache_file
            if guard and not guard.done(check):
                guard.submit(dict(part_id=t["part_id"], cache_file=check, text=t["cleaned_text"],
                                  voice=fx_base or used_voice, filepath=t["filepath"],
                                  fx_voice=used_voice if fx_base else None, fx_file=cache_file))
            generated_slots[tidx] = {
                "part_id": t["part_id"], "filepath": t["filepath"], "voice": moods_mod.base_voice(used_voice),
                "type": t["entry_type"], "is_thought": t["is_thought"], "is_telepathy": t["is_telepathy"], "mind": t["is_telepathy"], "text": t["text"], "pid": t["pid"],
                "scene_start": t["scene_start"], "mood": t["mood"],
            }

        def _record_error(tidx: int, exc: Exception) -> None:
            nonlocal errors
            if isinstance(exc, ESpeechUnavailable):
                raise exc
            t = tasks[tidx]
            errors += 1
            print(f"  ОШИБКА при генерации part_{t['part_id']}: {exc}", flush=True)
            silence = np.zeros(self.sample_rate, dtype=np.float32)
            sf.write(t["filepath"], silence, self.sample_rate)
            generated_slots[tidx] = {
                "part_id": t["part_id"], "filepath": t["filepath"], "voice": moods_mod.base_voice(t["voice"]),
                "type": t["entry_type"], "is_thought": t["is_thought"], "is_telepathy": t["is_telepathy"], "mind": t["is_telepathy"], "text": t["text"], "pid": t["pid"],
                "scene_start": t["scene_start"], "mood": t["mood"],
            }

        failed_tasks: List[Tuple[int, Exception]] = []
        self.last_errors = 0

        def _call_render(t: Dict):
            is_t = t["entry_type"] == "chapter_title"
            if "render_line" in self.__dict__:
                return self.render_line(t["cleaned_text"], t["voice"])
            return self.render_line(t["cleaned_text"], t["voice"], is_title=is_t)

        def _run_single(tidx: int, already_reported: bool = False) -> None:
            t = tasks[tidx]
            if not already_reported:
                _report_step(t)
            max_retries = max(0, int(getattr(config, "LINE_RETRY_COUNT", 2)))
            real_remote = self.synth == "espeech" and "render_line" not in self.__dict__
            last_exc: Optional[Exception] = None
            for attempt in range(max_retries + 1):
                try:
                    cache_file, used_voice, from_cache = _call_render(t)
                    _finalize_file(tidx, cache_file, used_voice, from_cache)
                    return
                except Exception as e:
                    if isinstance(e, ESpeechUnavailable):
                        raise
                    last_exc = e
                    if attempt < max_retries:
                        print(
                            f"  [TTS] Временный сбой part_{t['part_id']} "
                            f"(попытка {attempt + 1}/{max_retries + 1}): {e} - повторяю...",
                            flush=True,
                        )
                        if real_remote:
                            time.sleep(min(2.0 * (attempt + 1), 4.0))
            failed_tasks.append((tidx, last_exc))

        def _fmt_probs_short(probs):
            return "; ".join(
                f"{p} {v:.2f}" if any(w in p for w in ("тембр", "дрейф", "смена")) else f"{p} {v:+.1f}"
                for p, v in probs
            )

        # Пакетный GPU-режим активен для реального ESpeech/Qwen (и не мешает мокам render_line в юнит-тестах)
        use_qwen_batch = (
            self.synth == "espeech"
            and getattr(config, "QWEN_BATCH_MAX", 3) > 1
            and "render_line" not in self.__dict__
        )
        units = self._build_exec_units(tasks, exec_order, cached_flags) if use_qwen_batch else [("single", [idx]) for idx in exec_order]
        n_batches = sum(1 for k, _ in units if k == "qwen_batch")
        if n_batches:
            print(f"[Qwen] Пакетный режим GPU + пайплайн CPU/GPU: {n_batches} пачек (по 2-3 реплики одного голоса)", flush=True)

        # Конвейер: пока Freeman проверяет тембр ECAPA и сохраняет пачку N, ноутбук уже считает пачку N+1
        with concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu_pipe") as gpu_pool:
            prefetched = None  # (unit_idx, voice, prep_list, future)
            deferred_retries: List[Tuple[int, str, dict, np.ndarray, list]] = []

            def _submit_batch(u_idx: int):
                b_tidxs = units[u_idx][1]
                v = tasks[b_tidxs[0]]["voice"]
                prep = [self._prepare_qwen_req(tasks[ti]["cleaned_text"], v) for ti in b_tidxs]
                reqs = [b for _, b in prep]
                fut = gpu_pool.submit(self._espeech_batch_call, reqs, v)
                return (u_idx, v, prep, fut)

            def _drain_retries() -> None:
                nonlocal deferred_retries
                if not deferred_retries:
                    return
                items = deferred_retries
                deferred_retries = []
                states = []
                for tidx, label, req_body, best_x, best_bad in items:
                    is_short = (len(best_x) / max(self.sample_rate, 1) < 2.3) or (len(label.split()) <= 4)
                    mt = 1 if (is_short and not any(p in ("обрыв конца", "высота", "высота базы") for p, _ in best_bad)) else config.QWEN_CHECK_TRIES
                    states.append([tidx, label, req_body, best_x, best_bad, mt])
                for k in range(1, config.QWEN_CHECK_TRIES + 1):
                    active = [st for st in states if st[4] and k <= st[5]]
                    if not active:
                        break
                    by_v = {}
                    for st in active:
                        by_v.setdefault(tasks[st[0]]["voice"], []).append(st)
                    for voice, v_states in by_v.items():
                        anchor = self.__dict__.get("_qwen_book_anchors", {}).get(voice)
                        bf0 = anchor["f0"] if anchor else None
                        bwav = anchor["wav"] if anchor else None
                        batch_cand = [st for st in v_states if len(st[1]) <= 260]
                        single_cand = [st for st in v_states if len(st[1]) > 260]
                        idx_b = 0
                        while idx_b < len(batch_cand):
                            grp = [batch_cand[idx_b]]
                            idx_b += 1
                            while idx_b < len(batch_cand) and len(grp) < 3:
                                nxt_st = batch_cand[idx_b]
                                sum_c = sum(len(s[1]) for s in grp) + len(nxt_st[1])
                                if sum_c <= 520 and max(len(s[1]) for s in grp + [nxt_st]) <= 240:
                                    grp.append(nxt_st)
                                    idx_b += 1
                                else:
                                    break
                            if len(grp) >= 2:
                                try:
                                    reqs = [dict(st[2], seed=1000 + k) for st in grp]
                                    bres = self._espeech_batch_call(reqs, voice)
                                    if bres and len(bres) == len(grp):
                                        for st, (y, eng2) in zip(grp, bres):
                                            if eng2 != "qwen":
                                                st[5] = 0
                                                continue
                                            self._qwen_current_text = st[1]
                                            try:
                                                bad2 = self._qwen_problems(y, voice, book_f0=bf0, book_wav=bwav)
                                            finally:
                                                self._qwen_current_text = None
                                            print(f"  [Qwen] {voice}: {_fmt_probs_short(st[4])}, дубль {k + 1}: {_fmt_probs_short(bad2) or 'чисто'} | {st[1][:60]}", flush=True)
                                            if self._badness(bad2) < self._badness(st[4]):
                                                st[3], st[4] = y, bad2
                                        continue
                                except ESpeechUnavailable:
                                    raise
                                except Exception:
                                    pass
                            single_cand.extend(grp)
                        for st in single_cand:
                            try:
                                y, eng2 = self._espeech_call(dict(st[2], seed=1000 + k), voice)
                                if eng2 != "qwen":
                                    st[5] = 0
                                    continue
                                self._qwen_current_text = st[1]
                                try:
                                    bad2 = self._qwen_problems(y, voice, book_f0=bf0, book_wav=bwav)
                                finally:
                                    self._qwen_current_text = None
                                print(f"  [Qwen] {voice}: {_fmt_probs_short(st[4])}, дубль {k + 1}: {_fmt_probs_short(bad2) or 'чисто'} | {st[1][:60]}", flush=True)
                                if self._badness(bad2) < self._badness(st[4]):
                                    st[3], st[4] = y, bad2
                            except Exception as e:
                                if isinstance(e, ESpeechUnavailable):
                                    raise
                                failed_tasks.append((st[0], e))
                                st[5] = 0
                for tidx, label, req_body, x, bad, _ in states:
                    t = tasks[tidx]
                    voice = t["voice"]
                    try:
                        if not bad:
                            self._save_book_anchor(voice, x, is_title=(t["entry_type"] == "chapter_title"))
                        self.last_engine = "qwen"
                        audio = self._post_ref(torch.from_numpy(np.ascontiguousarray(x)), voice, "qwen")
                        cache_file = self._cache_path(voice, t["cleaned_text"])
                        self._store(audio, cache_file)
                        stale_fb = cache_file[:-4] + ".espeech.wav"
                        if os.path.exists(stale_fb):
                            try:
                                os.remove(stale_fb)
                            except OSError:
                                pass
                        _finalize_file(tidx, cache_file, voice, False)
                    except Exception as e:
                        if isinstance(e, ESpeechUnavailable):
                            raise
                        failed_tasks.append((tidx, e))

            for ui, (ukind, uidxs) in enumerate(units):
                if ukind == "single":
                    _drain_retries()
                    _run_single(uidxs[0])
                    continue

                if prefetched and prefetched[0] == ui:
                    _, voice, prep, fut = prefetched
                    prefetched = None
                else:
                    _drain_retries()
                    _, voice, prep, fut = _submit_batch(ui)

                try:
                    batch_res = fut.result()
                except Exception as e:
                    if isinstance(e, ESpeechUnavailable):
                        raise
                    batch_res = None

                # Если следующая единица тоже qwen_batch того же голоса и якорь уже есть - запускаем её на GPU сразу!
                has_anchor = voice in self.__dict__.get("_qwen_book_anchors", {})
                if (
                    batch_res is not None
                    and has_anchor
                    and not deferred_retries
                    and ui + 1 < len(units)
                    and units[ui + 1][0] == "qwen_batch"
                    and tasks[units[ui + 1][1][0]]["voice"] == voice
                ):
                    prefetched = _submit_batch(ui + 1)

                if batch_res is None:
                    for tidx in uidxs:
                        _run_single(tidx)
                    continue

                for tidx, (label, req_body), (x, eng) in zip(uidxs, prep, batch_res):
                    t = tasks[tidx]
                    _report_step(t)
                    try:
                        if eng == "qwen" and config.QWEN_CHECK_TRIES:
                            anchor = self.__dict__.get("_qwen_book_anchors", {}).get(voice)
                            bf0 = anchor["f0"] if anchor else None
                            bwav = anchor["wav"] if anchor else None
                            self._qwen_current_text = label
                            try:
                                bad = self._qwen_problems(x, voice, book_f0=bf0, book_wav=bwav)
                            finally:
                                self._qwen_current_text = None
                            if bad:
                                deferred_retries.append((tidx, label, req_body, x, bad))
                                continue
                            self._save_book_anchor(voice, x, is_title=(t["entry_type"] == "chapter_title"))
                        self.last_engine = eng
                        audio = self._post_ref(torch.from_numpy(np.ascontiguousarray(x)), voice, eng)
                        cache_file = self._cache_path(voice, t["cleaned_text"])
                        self._store(audio, cache_file)
                        if eng == "qwen":
                            stale_fb = cache_file[:-4] + ".espeech.wav"
                            if os.path.exists(stale_fb):
                                try:
                                    os.remove(stale_fb)
                                except OSError:
                                    pass
                        _finalize_file(tidx, cache_file, voice, False)
                    except Exception as e:
                        if isinstance(e, ESpeechUnavailable):
                            raise
                        failed_tasks.append((tidx, e))

                if prefetched is None:
                    _drain_retries()
            _drain_retries()

        # Финальный проход доозвучки по всем репликам, которые упали с временной ошибкой
        if failed_tasks:
            seen_failed = set()
            retry_items = []
            for tidx, exc in failed_tasks:
                if tidx not in seen_failed and generated_slots[tidx] is None:
                    seen_failed.add(tidx)
                    retry_items.append((tidx, exc))
            if retry_items:
                real_remote = self.synth == "espeech" and "render_line" not in self.__dict__
                print(
                    f"\n[TTS 0.4] Финальный проход доозвучки: {len(retry_items)} реплик после временных сбоев...",
                    flush=True,
                )
                for tidx, _prev_exc in retry_items:
                    t = tasks[tidx]
                    if real_remote:
                        time.sleep(2.0)
                    try:
                        cache_file, used_voice, from_cache = _call_render(t)
                        _finalize_file(tidx, cache_file, used_voice, from_cache)
                        print(f"  [TTS] Доозвучено part_{t['part_id']} успешно", flush=True)
                    except Exception as e:
                        _record_error(tidx, e)

        self.last_errors = errors
        generated_files = [g for g in generated_slots if g is not None]

        if guard:
            self._repair_drops(guard)
        print(f"\n[TTS 0.4] Сгенерировано {len(generated_files)} аудиофайлов (из кэша: {cache_hits}).", flush=True)
        if self.qwen_fallback:
            print(f"[Qwen] ВНИМАНИЕ: {self.qwen_fallback} реплик типажей прочитаны запасным ESpeech-клоном (Qwen не "
                  "отвечал); при следующем запуске они снова пойдут в Qwen", flush=True)
        if errors:
            print(f"[TTS 0.4] ВНИМАНИЕ: {errors} реплик не удалось озвучить (вставлена тишина 1 с).", flush=True)
        return generated_files

    def _repair_drops(self, guard) -> None:
        """После основного прохода: реплики, где в распознанном не хватает куска текста, переозвучиваются
        (до ASR_MAX_RETRY раз); в кэш и в книгу идёт вариант с наименьшей потерей."""
        from src.asr_guard import lost
        try:
            if not guard.q.empty():
                print("[Проверка] жду распознавание последних реплик...", flush=True)
            guard.finish()
            fixed, left = 0, []
            suspects = sorted(guard.suspects, key=lambda it: self._line_engine_key(it["voice"]))
            for it in suspects:
                best_drops, best_file = it["drops"], None
                print(f"  [Проверка] part_{it['part_id']}: пропало " + "; ".join(f"«{d[0]}» (слышно «{d[1]}»)" for d in it["drops"]), flush=True)
                for k in range(getattr(config, "ASR_MAX_RETRY", 2)):
                    tmp = it["cache_file"] + f".try{k}.wav"
                    try:
                        audio = self._synthesize_espeech(it["text"], it["voice"], attempt=k + 1)
                        if self.voice_info(it["voice"]).get("qwen") and self.last_engine != "qwen":
                            print(f"  [Проверка] part_{it['part_id']}: Qwen не отвечает, переозвучка отложена", flush=True)
                            break
                        self._store(audio, tmp)
                        _, drops = guard.check(tmp, it["text"])
                    except Exception as e:
                        print(f"  [Проверка] part_{it['part_id']}: переозвучка не удалась ({type(e).__name__}: {e})", flush=True)
                        break
                    if lost(drops) < lost(best_drops):
                        if best_file:
                            os.remove(best_file)
                        best_drops, best_file = drops, tmp
                    else:
                        os.remove(tmp)
                    if not drops:
                        break
                if best_file:
                    os.replace(best_file, it["cache_file"])
                    out = it["cache_file"]
                    if it.get("fx_voice"):  # основа переозвучена: эффект заново поверх неё
                        if os.path.exists(it["fx_file"]):
                            os.remove(it["fx_file"])
                        out, _, _ = self.render_line(it["text"], it["fx_voice"])
                    shutil.copyfile(out, it["filepath"])
                    self._ensure_wav_peak(it["filepath"])
                if best_drops:
                    left.append(it["part_id"])
                else:
                    fixed += 1
                guard.mark(it["cache_file"], "", best_drops)
            tail = f", осталось {len(left)} (part {', '.join(map(str, left))})" if left else ""
            print(f"[Проверка] распознано реплик: {guard.checked}, с пропусками слов: {len(guard.suspects)}, "
                  f"исправлено переозвучкой: {fixed}{tail}", flush=True)
        finally:
            guard.close()

    # ─── Синтез одной реплики ──────────────────────────────────────────

    def _synthesize(self, text: str, voice: str, precleaned: bool = False, tempo: str = "full",
                    rate: str = None) -> torch.Tensor:
        """Синтезирует текст выбранным голосом Silero.
        tempo: "full" темп рассказчика (ступень Silero и остаток atempo), "preset" только ступень
        (образец для ESpeech), "off" как голос читает сам (замер темпа)."""
        vt = self.voice_tempo(voice) if tempo != "off" else {}
        if rate and tempo != "off":  # своя ступень (образец ESpeech у ESPEECH_REF_SLOWER)
            vt = dict(vt, rate=rate)
        audio = self._synthesize_silero(text, voice, precleaned, vt.get("rate") or "medium")
        stretch = vt.get("stretch", 1.0) if tempo == "full" else 1.0
        return self._atempo(audio, stretch) if stretch != 1.0 else audio

    def _synthesize_silero(self, text: str, voice: str, precleaned: bool, rate: str = "medium") -> torch.Tensor:
        info = self.voice_info(voice)
        engine = info.get("engine", "silero")

        if engine not in config.SILERO_MODEL_FILES:
            voice = self.silero_voice(voice) if info else config.DEFAULT_NARRATOR_VOICE
            info = self.voice_info(voice)
            engine = info.get("engine", "silero")
        model = self._get_model(engine)
        speaker = info.get("speaker", voice)
        if speaker not in model.speakers:
            speaker = "eugene" if "eugene" in model.speakers else model.speakers[0]

        chunks = split_into_chunks(text, config.TTS_MAX_CHUNK_LENGTH, precleaned=precleaned)
        audio_parts, chunk_ends = [], []
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            if engine == "silero_cis":
                # v5_cis_base не ставит ударения сама: размечаем каждое слово (ручные '+' сохраняются)
                chunk = self._get_accentor()(chunk)
            if rate == "medium":
                audio_parts.append(self._get_model(engine).apply_tts(
                    text=chunk, speaker=speaker, sample_rate=self.sample_rate,
                ))
            else:
                ssml = f'<speak><prosody rate="{rate}">{xml_escape(chunk)}</prosody></speak>'
                audio_parts.append(self._get_model(engine).apply_tts(
                    ssml_text=ssml, speaker=speaker, sample_rate=self.sample_rate,
                ))
            chunk_ends.append(chunk[-1:])

        if not audio_parts:
            return torch.zeros(self.sample_rate)

        # Длинный абзац синтезируется кусками. Внутри куска Silero сам держит паузу ~0,4 с
        # между предложениями и ~0,1 с на запятой; на стыке кусков даём столько же, иначе
        # в длинных абзацах предложение на стыке набегает на следующее.
        result_parts = []
        for j, part in enumerate(audio_parts):
            result_parts.append(self._trim_trailing_noise(part))
            if j < len(audio_parts) - 1:
                sec = config.CHUNK_PAUSE_SENTENCE_S if chunk_ends[j] in ".!?" else config.CHUNK_PAUSE_COMMA_S
                result_parts.append(torch.zeros(int(self.sample_rate * sec)))
        return torch.cat(result_parts)

    # ─── ESpeech на ноутбуке ───────────────────────────────────────────

    def _espeech_request(self, method: str, path: str, body: Optional[dict] = None, timeout: float = 30.0):
        """(код, тело, заголовки). Если ноутбук не отвечает дольше ESPEECH_WAIT_S, ESpeechUnavailable."""
        import urllib.error
        import urllib.request
        from src import espeech_link
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json; charset=utf-8"} if data else {}
        start, warned = time.time(), False
        while True:
            try:
                if not getattr(self, "_espeech_base", None):
                    self._espeech_base = espeech_link.find()[0]
                    if not self._espeech_base:
                        raise ConnectionError("туннель с ноутбука не найден")
                url = self._espeech_base + path
                with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=headers),
                                            timeout=timeout) as r:
                    if warned:
                        print("[ESpeech] ноутбук снова на связи", flush=True)
                    return r.status, r.read(), dict(r.headers)
            except urllib.error.HTTPError as e:
                return e.code, e.read(), dict(e.headers or {})
            except OSError as e:  # нет туннеля, ноутбук спит или выключен, обрыв
                self._espeech_base = None  # в следующий раз ищем заново: туннель мог переехать на другой порт
                waited = time.time() - start
                if waited > config.ESPEECH_WAIT_S:
                    raise ESpeechUnavailable(
                        f"сервер ESpeech на ноутбуке не отвечает {waited / 60:.0f} мин ({type(e).__name__}). "
                        "Запустите на ноутбуке D:\\tts_lab\\start_espeech.cmd и повторите задание: готовые реплики сохранены")
                if not warned:
                    print(f"[ESpeech] ноутбук не отвечает ({type(e).__name__}), жду до {config.ESPEECH_WAIT_S // 60} мин...", flush=True)
                    warned = True
                time.sleep(15)

    def _espeech_hello(self) -> None:
        code, body, _ = self._espeech_request("GET", "/health", timeout=15)
        info = json.loads(body.decode("utf-8")) if code == 200 else {}
        self._espeech_server_voices = dict(info.get("voices") or {})
        print(f"[TTS] ESpeech на ноутбуке: {info.get('model', '?')}, шагов {info.get('nfe_step', '?')}, "
              f"образцов голосов {len(self._espeech_server_voices)}", flush=True)

    def _espeech_voice(self, voice: str) -> None:
        """Образец для клонирования: эталонная фраза, прочитанная этим голосом каталога (Silero или СНГ),
        а у голосов по записи (фэнтези) сама запись ref_wav с её текстом ref_text."""
        if voice in self._espeech_voices:
            return
        info = self.voice_info(voice)
        if info.get("ref_wav"):
            path, text = info["ref_wav"], info["ref_text"]
        else:
            ref_dir = os.path.join(self.cache_dir, "espeech_refs")
            os.makedirs(ref_dir, exist_ok=True)
            path = os.path.join(ref_dir, f"{voice}.wav")
            text = clean_for_tts(config.ESPEECH_REF_TEXT)
            self._espeech_ref(path, text, voice)
        with open(path, "rb") as _wf:
            wav = _wf.read()
        # Настройки голоса по записи (config._FANTASY_EXTRA): pause и модель RVC. Входят в хэш, только если
        # заданы, так что у остальных голосов хэш прежний; та же формула на ноутбуке (espeech_server.voice_hash)
        extra = {k: info[k] for k in ("pause", "rvc", "qwen") if info.get(k)}
        tail = json.dumps(extra, ensure_ascii=False, sort_keys=True) if extra else ""
        h = hashlib.sha256(wav + text.encode("utf-8") + tail.encode("utf-8")).hexdigest()[:16]
        if self._espeech_server_voices.get(voice) != h:
            stressed = self._get_accentor()(text, stress_single_vowel=False)
            code, body, _ = self._espeech_request(
                "POST", "/voice", dict({"name": voice, "text": text, "stressed": stressed,
                                        "wav_b64": base64.b64encode(wav).decode("ascii")}, **extra), timeout=180)
            if code != 200:
                raise RuntimeError(f"ESpeech не принял образец голоса {voice}: {code} {body[:200]!r}")
            self._espeech_server_voices[voice] = h
            print(f"[ESpeech] образец голоса {voice} передан на ноутбук", flush=True)
        self._espeech_voices.add(voice)

    @staticmethod
    def _speech_span(audio, sample_rate: int) -> float:
        """От первого до последнего звука, с паузами внутри (окна 10 мс громче 2,5% пика), с."""
        x = np.asarray(audio.squeeze().detach().cpu().numpy() if torch.is_tensor(audio) else audio, dtype=np.float32)
        hop = int(sample_rate * 0.01)
        m = len(x) // hop
        if m < 3:
            return 0.0
        en = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(axis=1))
        idx = np.nonzero(en > max(0.004, en.max() * 0.025))[0]
        return (idx[-1] - idx[0] + 1) * 0.01 if len(idx) else 0.0

    def _atempo(self, audio: torch.Tensor, factor: float) -> torch.Tensor:
        """Темп звука в factor раз без смены высоты (ffmpeg atempo). При сбое звук как был."""
        x = np.ascontiguousarray(audio.squeeze().detach().cpu().numpy(), dtype=np.float32)
        try:
            out = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "f32le", "-ar", str(self.sample_rate), "-ac", "1",
                                  "-i", "pipe:0", "-af", f"atempo={factor:.4f}", "-f", "f32le", "pipe:1"],
                                 input=x.tobytes(), capture_output=True, check=True, timeout=120).stdout
            return torch.from_numpy(np.frombuffer(out, dtype=np.float32).copy())
        except Exception as e:
            print(f"[TTS] atempo не сработал ({e}), реплика в темпе голоса", flush=True)
            return audio

    def _tempo_duration(self, voice: str, rate: str) -> float:
        total = 0.0
        for text in TEMPO_TEXTS:
            audio = self._synthesize_silero(clean_for_tts(text), voice, True, rate)
            total += self._speech_span(audio, self.sample_rate)
        return total

    def voice_tempo(self, voice: str) -> Dict:
        """Темп голоса к рассказчику config.TEMPO_REFERENCE_VOICE: {"rate": ступень Silero,
        "tempo": темп на этой ступени (больше 1 = быстрее), "stretch": остаток для atempo в режиме Silero}.
        Считается раз на голос по трём абзацам TEMPO_TEXTS, хранится в <кэш>/voice_tempo.json."""
        if not getattr(config, "VOICE_TEMPO_SYNC", True):
            return {}
        cached = self._voice_tempo.get(voice) if hasattr(self, "_voice_tempo") else None
        if cached is not None:
            return cached
        if not hasattr(self, "_voice_tempo"):
            self._voice_tempo = {}
        info = self.voice_info(voice)
        engine = info.get("engine", "silero")
        if engine not in config.SILERO_MODEL_FILES:
            return {}
        path = os.path.join(self.cache_dir, "voice_tempo.json")
        try:
            with open(path, encoding="utf-8") as _tf:
                data = json.load(_tf)
        except (OSError, ValueError):
            data = {}
        ref_voice = getattr(config, "TEMPO_REFERENCE_VOICE", "ru_alexandr")
        tag = f"{config.SILERO_MODEL_FILES[engine][0]}:{info.get('speaker', voice)}"
        key = f"{TEMPO_VERSION}|{tag}|{ref_voice}"
        if data.get(voice, {}).get("key") == key:
            self._voice_tempo[voice] = data[voice]
            return data[voice]
        ref = data.get("_ref", {})
        if ref.get("key") != f"{TEMPO_VERSION}|{ref_voice}":
            ref = {"key": f"{TEMPO_VERSION}|{ref_voice}", "dur": self._tempo_duration(ref_voice, "medium")}
            data["_ref"] = ref
        tol = getattr(config, "VOICE_TEMPO_TOL", 0.03)
        tempos = {}
        i = SILERO_RATES.index("medium")
        tempos[i] = ref["dur"] / self._tempo_duration(voice, "medium")
        step = -1 if tempos[i] > 1 else 1  # быстрее рассказчика -> медленнее ступень
        while abs(tempos[i] - 1) > tol and 0 <= i + step < len(SILERO_RATES):
            tempos[i + step] = ref["dur"] / self._tempo_duration(voice, SILERO_RATES[i + step])
            if abs(tempos[i + step] - 1) >= abs(tempos[i] - 1):
                break
            i += step
        tm = tempos[i]
        res = {"key": key, "rate": SILERO_RATES[i], "tempo": round(tm, 3),
               "natural": round(tempos[SILERO_RATES.index("medium")], 3),
               "stretch": round(1 / tm, 3) if abs(tm - 1) > tol else 1.0}
        data[voice] = res
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as _tf:
            json.dump(data, _tf, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        print(f"[TTS] темп голоса {voice}: сам {res['natural']:.2f} от рассказчика, ступень {res['rate']}"
              f" -> {res['tempo']:.2f}" + (f", остаток atempo x{res['stretch']:.3f}" if res["stretch"] != 1.0 else ""),
              flush=True)
        self._voice_tempo[voice] = res
        return res

    def _espeech_ref(self, path: str, text: str, voice: str) -> None:
        """Образец голоса для клонирования ESpeech на той же ступени скорости Silero, что и голос в режиме
        Silero (voice_tempo): F5 копирует темп образца, а время на реплику сервер задаёт по слогам в темпе
        рассказчика. Образец быстрее или медленнее рассказчика давал паузы, гудение и повторы
        (08.12.2026, eugene: «Через минуту, умввв», «Работая руками, работая руками»). Остаток до 10%
        выравнивает калибровка сервера (tempo_cal.json). Ступень записана рядом (<образец>.tempo)."""
        rate = self.voice_tempo(voice).get("rate") or "medium"
        if voice in getattr(config, "ESPEECH_REF_SLOWER", ()) and rate in SILERO_RATES[1:]:
            rate = SILERO_RATES[SILERO_RATES.index(rate) - 1]
        elif voice in getattr(config, "ESPEECH_REF_FASTER", ()) and rate in SILERO_RATES[:-1]:
            rate = SILERO_RATES[SILERO_RATES.index(rate) + 1]
        marker = path + ".tempo"
        try:
            with open(marker, encoding="utf-8") as _mf:
                note = json.load(_mf)
        except (OSError, ValueError):
            note = {}
        if self._cache_ok(path) and note.get("rate") == rate and note.get("v") == TEMPO_VERSION:
            return
        audio = self._synthesize(text, voice, precleaned=True, tempo="preset", rate=rate)
        self._store(audio, path)
        span = self._speech_span(audio, self.sample_rate)
        syl = sum(ch in "аеёиоуыэюяАЕЁИОУЫЭЮЯ" for ch in text)
        tempo = syl / span / config.ESPEECH_REF_RATE if span else 1.0
        with open(marker + ".tmp", "w", encoding="utf-8") as _mf:
            json.dump({"v": TEMPO_VERSION, "rate": rate, "tempo": round(tempo, 3)}, _mf, ensure_ascii=False)
        os.replace(marker + ".tmp", marker)
        print(f"[ESpeech] образец {voice}: ступень {rate}, темп {tempo:.2f} от рассказчика", flush=True)

    def _synthesize_espeech(self, text: str, voice: str, attempt: int = 0, is_title: bool = False) -> torch.Tensor:
        """Реплика голосом ESpeech. Ударения в многосложных словах ставит Silero (с учётом словарей и «вс+е»),
        какие односложные выделить, решает RUAccent на ноутбуке. Голос Qwen ноутбук отдаёт серверу Qwen (та же
        разметка, «+» там становится знаком ударения); attempt > 0 у переозвучки: Qwen берёт другое зерно."""
        self._espeech_voice(voice)
        qwen = bool(self.voice_info(voice).get("qwen"))
        if qwen:
            # Правила только для Qwen (src/qwen_text.py): междометия, аббревиатуры, растянутые слова. Односложные
            # без знаков и «все/всё» как решил Silero: так Qwen звучит лучше гибрида ESpeech (ответы 14.12.2026)
            text = qwen_text.prepare(text)
            stressed = qwen_text.fix_stressed(text, self._get_accentor()(text, stress_single_vowel=False))
        else:
            stressed = self._get_accentor()(text, stress_single_vowel=False)
        def _fmt_probs(probs):
            return "; ".join(
                f"{p} {v:.2f}" if any(w in p for w in ("тембр", "дрейф", "смена")) else f"{p} {v:+.1f}"
                for p, v in probs
            )

        book_anchor = self.__dict__.get("_qwen_book_anchors", {}).get(voice)
        book_f0 = book_anchor["f0"] if book_anchor else None
        book_wav = book_anchor["wav"] if book_anchor else None

        def _synth_checked(req_body: dict, label: str, base_seed: int, prev_f0=None, prev_wav=None):
            x, eng = self._espeech_call(req_body, voice)
            bad = []
            if eng == "qwen" and config.QWEN_CHECK_TRIES:
                self._qwen_current_text = label
                try:
                    bad = self._qwen_problems(x, voice, prev_f0=prev_f0, prev_wav=prev_wav,
                                              book_f0=book_f0, book_wav=book_wav)
                finally:
                    self._qwen_current_text = None
                is_short = (len(x) / max(self.sample_rate, 1) < 2.3) or (len(label.split()) <= 4)
                max_tries = 1 if (is_short and not any(p in ("обрыв конца", "высота", "высота базы") for p, _ in bad)) else config.QWEN_CHECK_TRIES
                for k in range(1, max_tries + 1):
                    if not bad:
                        break
                    y, eng2 = self._espeech_call(dict(req_body, seed=base_seed + k), voice)
                    if eng2 != "qwen":
                        break
                    self._qwen_current_text = label
                    try:
                        bad2 = self._qwen_problems(y, voice, prev_f0=prev_f0, prev_wav=prev_wav,
                                                   book_f0=book_f0, book_wav=book_wav)
                    finally:
                        self._qwen_current_text = None
                    print(f"  [Qwen] {voice}: {_fmt_probs(bad)}, дубль {k + 1}: {_fmt_probs(bad2) or 'чисто'} | {label[:60]}", flush=True)
                    if self._badness(bad2) < self._badness(bad):
                        x, bad = y, bad2
            return x, eng, bad

        if qwen and len(text) > config.QWEN_WHOLE_MAX:
            chunks = self._split_qwen_chunks(stressed, config.QWEN_LONG_CHUNK)
            if len(chunks) > 1:
                pieces, engines = [], []
                anchor_f0, anchor_wav = None, None
                gap = np.zeros(int(self.sample_rate * getattr(config, "QWEN_CHUNK_PAUSE_S", 0.35)), dtype=np.float32)
                try:
                    for ci, ch_stressed in enumerate(chunks):
                        ch_plain = ch_stressed.replace("+", "")
                        req = {"voice": voice, "text": ch_plain, "stressed": ch_stressed, "chunk": 0}
                        if attempt or ci > 0:
                            req["seed"] = attempt * 100 + ci
                        cx, ceng, _ = _synth_checked(
                            req, ch_plain, 1000 * (attempt + 1) + ci * 10,
                            prev_f0=anchor_f0, prev_wav=anchor_wav,
                        )
                        cx = self._trim_chunk_edges(cx, self.sample_rate)
                        engines.append(ceng)
                        if ci == 0 and ceng == "qwen":
                            anchor_f0 = self._median_f0(cx, self.sample_rate, voice)
                            fd, anchor_wav = tempfile.mkstemp(suffix=".wav")
                            os.close(fd)
                            sf.write(anchor_wav, np.asarray(cx, dtype=np.float32), self.sample_rate)
                        if ci > 0:
                            pieces.append(gap)
                        pieces.append(cx)
                finally:
                    if anchor_wav and os.path.exists(anchor_wav):
                        try:
                            os.remove(anchor_wav)
                        except OSError:
                            pass
                x = np.concatenate(pieces)
                engine = "qwen" if all(e == "qwen" for e in engines) else engines[-1]
                self.last_engine = engine
                return self._post_ref(torch.from_numpy(np.ascontiguousarray(x)), voice, engine)

        body = {"voice": voice, "text": text, "stressed": stressed}
        if qwen and len(text) > config.QWEN_SERVER_CHUNK:
            body["chunk"] = 0
        if attempt:
            body["seed"] = attempt
        x, engine, bad = _synth_checked(body, text, 1000 * (attempt + 1))
        if qwen and engine == "qwen" and not bad:
            self._save_book_anchor(voice, x, is_title=is_title)
        self.last_engine = engine
        return self._post_ref(torch.from_numpy(np.ascontiguousarray(x)), voice, engine)

    def _prepare_qwen_req(self, cleaned_text: str, voice: str) -> Tuple[str, dict]:
        text = qwen_text.prepare(cleaned_text)
        stressed = qwen_text.fix_stressed(text, self._get_accentor()(text, stress_single_vowel=False))
        body = {"voice": voice, "text": text, "stressed": stressed}
        if len(text) > config.QWEN_SERVER_CHUNK:
            body["chunk"] = 0
        return text, body

    def _espeech_batch_call(self, req_items: List[dict], voice: str) -> Optional[List[Tuple[np.ndarray, str]]]:
        """Пакетный запрос POST /tts_batch к ноутбуку -> [(wav_48k, engine), ...] или None при откате на одиночный /tts."""
        self._espeech_voice(voice)
        max_len = max((len(it.get("text", "")) for it in req_items), default=100)
        timeout = 180 + max_len * 0.9 * len(req_items)
        for _ in range(2):
            try:
                code, data, _ = self._espeech_request("POST", "/tts_batch", {"items": req_items}, timeout=timeout)
            except ESpeechUnavailable:
                # Если ноутбук на связи (/health ок), но одна пачка словила таймаут - откатываемся на одиночный /tts
                from src import espeech_link
                if espeech_link.online():
                    print(f"  [Qwen] пачка {voice} не уложилась в таймаут: доделываю реплики по одной", flush=True)
                    return None
                raise
            if code == 200:
                payload = json.loads(data.decode("utf-8"))
                out = []
                for it in payload.get("items") or []:
                    raw = base64.b64decode(it["wav_b64"])
                    x, sr = sf.read(io.BytesIO(raw), dtype="float32")
                    if sr != self.sample_rate:
                        raise RuntimeError(f"ESpeech batch вернул {sr} Гц вместо {self.sample_rate}")
                    out.append((x, it.get("engine") or "qwen"))
                if len(out) == len(req_items):
                    return out
                return None
            if code == 404:
                try:
                    err = json.loads(data.decode("utf-8", "replace"))
                except Exception:
                    return None
                if "missing" not in err and "нет образца" not in str(err.get("error", "")):
                    return None  # старый сервер без /tts_batch
                self._espeech_voices.discard(voice)
                self._espeech_server_voices.pop(voice, None)
                self._espeech_voice(voice)
                continue
            return None
        return None

    def _build_exec_units(self, tasks: List[Dict], exec_order: List[int], cached_flags: List[bool]) -> List[Tuple[str, List[int]]]:
        """Пакует некэшированные Qwen-реплики одного голоса близкой длины в батчи 2-3 для GPU."""
        bmax = getattr(config, "QWEN_BATCH_MAX", 3)
        b3_max = getattr(config, "QWEN_BATCH_MAX_CHARS_B3", 200)
        b2_max = getattr(config, "QWEN_BATCH_MAX_CHARS_B2", 260)
        sum_max = getattr(config, "QWEN_BATCH_SUM_CHARS", 520)
        whole_max = b2_max

        def _batchable(tidx: int) -> bool:
            if cached_flags[tidx]:
                return False
            t = tasks[tidx]
            if t["entry_type"] == "chapter_title":
                return False
            info = self.voice_info(t["voice"])
            if not info.get("qwen") or info.get("fx") or info.get("fx_base") or info.get("rvc"):
                return False
            return 2 <= len(t["cleaned_text"]) <= whole_max

        units: List[Tuple[str, List[int]]] = []
        i = 0
        n = len(exec_order)
        while i < n:
            tidx = exec_order[i]
            if bmax <= 1 or not _batchable(tidx):
                units.append(("single", [tidx]))
                i += 1
                continue
            voice = tasks[tidx]["voice"]
            # Собираем окно до 18 подряд идущих реплик того же голоса и пакуем близкие по длине
            run = []
            while i < n and len(run) < 36 and _batchable(exec_order[i]) and tasks[exec_order[i]]["voice"] == voice:
                run.append(exec_order[i])
                i += 1
            if len(run) == 1:
                units.append(("single", run))
                continue
            run.sort(key=lambda idx: len(tasks[idx]["cleaned_text"]))
            cur: List[int] = []
            for ridx in run:
                rlen = len(tasks[ridx]["cleaned_text"])
                if not cur:
                    cur = [ridx]
                    continue
                min_l = max(1, len(tasks[cur[0]]["cleaned_text"]))
                max_l = max(len(tasks[x]["cleaned_text"]) for x in cur + [ridx])
                sum_l = sum(len(tasks[x]["cleaned_text"]) for x in cur) + rlen
                eff_lim = min(bmax, 3 if max_l <= b3_max else 2)
                if len(cur) < eff_lim and (max_l / min_l) <= 1.75 and sum_l <= sum_max:
                    cur.append(ridx)
                else:
                    units.append(("qwen_batch" if len(cur) > 1 else "single", cur))
                    cur = [ridx]
            if cur:
                units.append(("qwen_batch" if len(cur) > 1 else "single", cur))
        return units

    def _espeech_call(self, body: dict, voice: str) -> Tuple[np.ndarray, str]:
        """Запрос /tts к ноутбуку -> (звук 48 кГц, чем озвучено: espeech, qwen, espeech-fallback)."""
        for _ in range(3):
            code, data, hdrs = self._espeech_request("POST", "/tts", body, timeout=120 + len(body["text"]) * 0.5)
            if code == 200:
                x, sr = sf.read(io.BytesIO(data), dtype="float32")
                if sr != self.sample_rate:
                    raise RuntimeError(f"ESpeech вернул {sr} Гц вместо {self.sample_rate}")
                return x, hdrs.get("X-Engine", "espeech")
            if code == 404:  # сервер перезапущен без образцов: передаём образец заново
                self._espeech_voices.discard(voice)
                self._espeech_server_voices.pop(voice, None)
                self._espeech_voice(voice)
                continue
            raise RuntimeError(f"ESpeech: {code} {data[:300].decode('utf-8', 'replace')}")
        raise RuntimeError(f"ESpeech не принимает образец голоса {voice}")

    # ─── Проверка дубля Qwen (16.12.2026) ──────────────────────────────

    def _median_f0(self, x: np.ndarray, sr: int, voice: str) -> Optional[float]:
        """Медиана высоты голоса (Praat). None, если звонкой речи меньше 0,4 с: по короткому «Да» высоту не судим."""
        import parselmouth  # грузится только для голосов Qwen
        lo, hi = (100, 600) if self.voice_info(voice).get("gender") == "female" else (60, 400)
        p = parselmouth.Sound(np.asarray(x, dtype=np.float64), sampling_frequency=sr) \
            .to_pitch(time_step=0.01, pitch_floor=lo, pitch_ceiling=hi).selected_array["frequency"]
        v = p[p > 0]
        return float(np.median(v)) if len(v) >= 40 else None

    def _ref_f0(self, voice: str) -> Optional[float]:
        known = self.__dict__.setdefault("_ref_f0s", {})
        if voice not in known:
            ref = self.voice_info(voice).get("ref_wav")
            f0 = None
            if ref and os.path.exists(ref):
                x, sr = sf.read(ref, dtype="float32", always_2d=False)
                f0 = self._median_f0(x.mean(axis=1) if x.ndim > 1 else x, sr, voice)
            known[voice] = f0
        return known[voice]

    def _get_timbre_worker(self):
        proc = self.__dict__.get("_timbre_proc")
        if proc is not None and proc.poll() is None:
            return proc
        py = getattr(config, "TIMBRE_PYTHON", "")
        mdir = getattr(config, "TIMBRE_MODEL_DIR", "")
        worker = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "timbre_worker.py")
        if not py or not mdir or not os.path.exists(py) or not os.path.exists(mdir) or not os.path.exists(worker):
            return None
        env = dict(os.environ, HF_HUB_OFFLINE="1", PYTHONIOENCODING="utf-8")
        try:
            proc = subprocess.Popen(
                [py, worker, mdir, str(getattr(config, "TIMBRE_THREADS", 4))],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                env=env,
            )
            line = proc.stdout.readline()
            ready = json.loads(line) if line else {}
            if not ready.get("ready"):
                proc.kill()
                return None
            self._timbre_proc = proc
            if not self.__dict__.get("_timbre_atexit"):
                self._timbre_atexit = True
                atexit.register(self._close_timbre_worker)
            return proc
        except Exception:
            return None

    def _cleanup_book_anchors(self) -> None:
        anchors = self.__dict__.pop("_qwen_book_anchors", None) or {}
        for info in anchors.values():
            p = info.get("wav")
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def _save_book_anchor(self, voice: str, x: np.ndarray, is_title: bool = False) -> None:
        if is_title:
            return
        anchors = self.__dict__.setdefault("_qwen_book_anchors", {})
        if voice in anchors:
            return
        arr = np.asarray(x, dtype=np.float32)
        min_sec = getattr(config, "QWEN_BOOK_ANCHOR_MIN_SEC", 3.5)
        if len(arr) < self.sample_rate * min_sec:
            return
        f0 = self._median_f0(arr, self.sample_rate, voice)
        fd, path = tempfile.mkstemp(prefix="lenin_book_anchor_", suffix=".wav")
        os.close(fd)
        try:
            sf.write(path, arr, self.sample_rate)
            anchors[voice] = {"f0": f0, "wav": path}
            if not self.__dict__.get("_book_anchor_atexit"):
                self._book_anchor_atexit = True
                atexit.register(self._cleanup_book_anchors)
        except Exception:
            if os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _close_timbre_worker(self) -> None:
        self._cleanup_book_anchors()
        proc = self.__dict__.pop("_timbre_proc", None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    @staticmethod
    def _split_qwen_chunks(text: str, max_chars: int) -> List[str]:
        """Режет длинный абзац по предложениям на сбалансированные куски <= max_chars (без коротких хвостов)."""
        s = text.strip()
        if len(s) <= max_chars:
            return [s]
        raw_sents = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", s) if p.strip()]
        units = []
        for sent in raw_sents:
            if len(sent) <= max_chars:
                units.append(sent)
                continue
            cur = sent
            while len(cur) > max_chars:
                mid = min(max_chars, len(cur) // 2)
                cands = [m.end() for m in re.finditer(r"[,;:]\s+|\s+[-–]\s+", cur) if m.end() <= max_chars and m.end() >= max_chars // 3]
                cut = min(cands, key=lambda c: abs(c - mid)) if cands else max_chars
                units.append(cur[:cut].strip())
                cur = cur[cut:].strip()
            if cur:
                units.append(cur)
        if len(units) <= 1:
            return units
        groups, cur = [], ""
        for u in units:
            nxt = (cur + " " + u) if cur else u
            if cur and len(nxt) > max_chars:
                groups.append(cur)
                cur = u
            else:
                cur = nxt
        if cur:
            groups.append(cur)
        n = len(groups)
        if n <= 1:
            return groups
        target = len(s) / n
        bal, i = [], 0
        for g in range(n):
            left_groups = n - g - 1
            cur = units[i]
            i += 1
            while i < len(units) - left_groups:
                nxt = cur + " " + units[i]
                if len(nxt) > max_chars:
                    break
                if abs(len(nxt) - target) <= abs(len(cur) - target):
                    cur = nxt
                    i += 1
                else:
                    break
            bal.append(cur)
        while i < len(units):
            bal[-1] = bal[-1] + " " + units[i]
            i += 1
        return bal

    @staticmethod
    def _trim_chunk_edges(x: np.ndarray, sr: int, max_pad_s: float = 0.04, thr: float = 0.015,
                          min_run_ms: int = 40) -> np.ndarray:
        """Подрезает тишину и короткие стартовые/финальные щелчки по краям куска, плавный Hann-фейд 25 мс."""
        arr = np.asarray(x, dtype=np.float32)
        if arr.size < sr * 0.2:
            return arr
        win = int(sr * 0.01)
        n = arr.size // win
        if n < 5:
            return arr
        rms = np.sqrt(np.mean(arr[:n * win].reshape(n, win) ** 2, axis=1))
        min_run = max(1, min_run_ms // 10)
        mask = rms > thr
        hits, run = [], 0
        for i, v in enumerate(mask):
            if v:
                run += 1
                if run >= min_run:
                    hits.append(i)
            else:
                run = 0
        if hits:
            first_idx = hits[0] - min_run + 1
            last_idx = hits[-1]
        else:
            idx = np.where(rms > 0.005)[0]
            if idx.size == 0:
                return arr
            first_idx, last_idx = int(idx[0]), int(idx[-1])
        pad_lead = int(0.03 * sr)
        pad_tail = int(max_pad_s * sr)
        a = max(0, first_idx * win - pad_lead)
        b = min(arr.size, (last_idx + 1) * win + pad_tail)
        out = arr[a:b].copy()
        fade = min(int(sr * 0.025), out.size // 4)
        if fade > 0:
            ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, fade, dtype=np.float32))
            out[:fade] *= ramp
            out[-fade:] *= ramp[::-1]
        return out

    @staticmethod
    def _clean_pause_clicks(x: np.ndarray, sr: int, max_blip_ms: int = 95, max_blip_rms: float = 0.022,
                            sil_thr: float = 0.0015, min_sil_ms: int = 55) -> np.ndarray:
        """Глушит короткие изолированные щелчки/призвуки (<=95 мс, тихие) внутри пауз Qwen."""
        arr = np.asarray(x, dtype=np.float32).copy()
        win = int(sr * 0.01)
        n = arr.size // win
        if n < 10:
            return arr
        rms = np.sqrt(np.mean(arr[:n * win].reshape(n, win) ** 2, axis=1))
        active = rms > sil_thr
        max_len = max(1, max_blip_ms // 10)
        min_sil = max(1, min_sil_ms // 10)
        fade = max(1, int(sr * 0.015))
        i = 0
        while i < n:
            if not active[i]:
                i += 1
                continue
            j = i
            while j < n and active[j]:
                j += 1
            dur = j - i
            peak_rms = float(np.max(rms[i:j]))
            left_sil = (i == 0) or (not np.any(active[max(0, i - min_sil):i]))
            right_sil = (j == n) or (not np.any(active[j:min(n, j + min_sil)]))
            if dur <= max_len and peak_rms < max_blip_rms and left_sil and right_sil:
                s0 = max(0, i * win)
                s1 = min(arr.size, j * win)
                if s1 > s0:
                    f = min(fade, s0, arr.size - s1)
                    if f > 0:
                        ramp = 0.5 + 0.5 * np.cos(np.linspace(0.0, np.pi, f, dtype=np.float32))
                        arr[s0 - f:s0] *= ramp
                        arr[s1:s1 + f] *= ramp[::-1]
                    arr[s0:s1] = 0.0
            i = j
        return arr

    def _timbre_sims(self, x: np.ndarray, voice: str, prev_wav: Optional[str] = None,
                     book_wav: Optional[str] = None) -> Tuple[Dict[str, float], Dict[str, float]]:
        if len(x) < self.sample_rate * getattr(config, "QWEN_TIMBRE_MIN_SEC", 1.5):
            return {}, {}
        info = self.voice_info(voice)
        ref_wav = info.get("ref_wav") or ""
        base_id = info.get("mood_of")
        base_wav = self.voice_info(base_id).get("ref_wav") if base_id else ""
        refs = {}
        if ref_wav and os.path.exists(ref_wav):
            refs["ref"] = ref_wav
        if base_wav and os.path.exists(base_wav) and base_wav != ref_wav:
            refs["base"] = base_wav
        if prev_wav and os.path.exists(prev_wav):
            refs["prev"] = prev_wav
        if book_wav and os.path.exists(book_wav) and book_wav != prev_wav:
            refs["book"] = book_wav
        if not refs:
            return {}, {}
        proc = self._get_timbre_worker()
        if proc is None:
            return {}, {}
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            sf.write(tmp_path, np.asarray(x, dtype=np.float32), self.sample_rate)
            proc.stdin.write(json.dumps({
                "wav": tmp_path, "refs": refs, "window_sec": 5.0, "step_sec": 3.0,
            }, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            resp = json.loads(proc.stdout.readline() or "{}")
            sims = resp.get("sims") if isinstance(resp.get("sims"), dict) else {}
            min_sims = resp.get("min_sims") if isinstance(resp.get("min_sims"), dict) else {}
            return sims, min_sims
        except Exception:
            self._close_timbre_worker()
            return {}, {}
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def _qwen_problems(self, x: np.ndarray, voice: str, prev_f0: Optional[float] = None,
                       prev_wav: Optional[str] = None, book_f0: Optional[float] = None,
                       book_wav: Optional[str] = None, text: Optional[str] = None) -> List[Tuple[str, float]]:
        """Беды дубля Qwen: обрыв, высота (образец/база/стык), тембр (общий/оконный/стык); пусто: чисто.
        v0.9.23: для ультракоротких ремарок (<1.35 с или <=4 слов и <2.3 с) метрики F0/ECAPA статистически шумны,
        поэтому обрыв конца проверяется всегда строго, а пороги F0/тембра аккуратно адаптируются."""
        sr, out = self.sample_rate, []
        dur = len(x) / max(sr, 1)
        eff_text = text if text is not None else getattr(self, "_qwen_current_text", None)
        wc = len(eff_text.split()) if eff_text else 0
        ultra_short = bool(eff_text) and (dur < 1.35 or (0 < wc <= 2 and dur < 1.8))
        short_remark = bool(eff_text) and (not ultra_short) and (dur < 2.3 or (0 < wc <= 4 and dur < 2.6))

        if len(x) > sr * 0.3:
            tail = x[-int(sr * 0.05):]
            db = 20 * np.log10(np.sqrt(np.mean(tail * tail)) + 1e-12)
            tail_max = config.QWEN_TAIL_MAX_DB + (4.0 if (ultra_short and dur < 0.75) else 0.0)
            if db > tail_max:
                out.append(("обрыв конца", float(db)))

        f0_relax = 1.5 if (ultra_short or short_remark) else 0.0
        ref, f0 = self._ref_f0(voice), self._median_f0(x, sr, voice)
        if ref and f0:
            st = 12 * np.log2(f0 / ref)
            if st > config.QWEN_F0_UP_ST or st < -config.QWEN_F0_DOWN_ST:
                out.append(("высота", float(st)))
        info = self.voice_info(voice)
        base_id = info.get("mood_of")
        if base_id and f0 and not ultra_short:
            base_f0 = self._ref_f0(base_id)
            if base_f0:
                st_base = 12 * np.log2(f0 / base_f0)
                if st_base > (config.QWEN_BASE_F0_UP_ST + f0_relax) or st_base < -(config.QWEN_BASE_F0_DOWN_ST + f0_relax):
                    out.append(("высота базы", float(st_base)))
        if prev_f0 and f0 and not ultra_short:
            st_prev = 12 * np.log2(f0 / prev_f0)
            if abs(st_prev) > (getattr(config, "QWEN_CHUNK_F0_MAX_ST", 2.5) + f0_relax):
                out.append(("стык высота", float(st_prev)))
        if book_f0 and f0:
            st_book = 12 * np.log2(f0 / book_f0)
            if abs(st_book) > (getattr(config, "QWEN_BOOK_F0_MAX_ST", 3.5) + f0_relax):
                out.append(("якорь высота", float(st_book)))

        # На ультракоротких клипах (<1.35 с / 1-2 слова) ECAPA-TDNN даёт случайный шум и тратит CPU впустую
        if ultra_short:
            return out

        timbre_relax = 0.10 if short_remark else 0.0
        sims, min_sims = self._timbre_sims(x, voice, prev_wav=prev_wav, book_wav=book_wav)
        if "ref" in sims and sims["ref"] < (getattr(config, "QWEN_TIMBRE_MIN_REF", 0.60) - timbre_relax):
            out.append(("тембр", float(sims["ref"])))
        if "base" in sims and sims["base"] < (getattr(config, "QWEN_TIMBRE_MIN_BASE", 0.52) - timbre_relax):
            out.append(("тембр базы", float(sims["base"])))
        if "prev" in sims and sims["prev"] < (getattr(config, "QWEN_CHUNK_TIMBRE_MIN", 0.70) - timbre_relax):
            out.append(("стык тембр", float(sims["prev"])))
        if "book" in sims and sims["book"] < (getattr(config, "QWEN_BOOK_TIMBRE_MIN", 0.62) - timbre_relax):
            out.append(("якорь тембр", float(sims["book"])))
        if "ref" in min_sims and min_sims["ref"] < getattr(config, "QWEN_TIMBRE_WIN_MIN_REF", 0.56):
            out.append(("дрейф тембра", float(min_sims["ref"])))
        if "base" in min_sims and min_sims["base"] < getattr(config, "QWEN_TIMBRE_WIN_MIN_BASE", 0.48):
            out.append(("дрейф базы", float(min_sims["base"])))
        if "head" in min_sims and min_sims["head"] < getattr(config, "QWEN_TIMBRE_WIN_MIN_HEAD", 0.65):
            out.append(("смена голоса", float(min_sims["head"])))
        return out

    @staticmethod
    def _badness(problems: List[Tuple[str, float]]) -> float:
        """Чем больше, тем хуже: обрыв хуже любой высоты/тембра."""
        total = 0.0
        for p, v in problems:
            if p == "обрыв конца":
                total += 100.0
            elif p == "стык тембр":
                total += max(0.0, 0.80 - v) * 25.0
            elif p in ("тембр", "тембр базы", "дрейф тембра", "дрейф базы", "смена голоса", "якорь тембр"):
                total += max(0.0, 0.72 - v) * 20.0
            else:
                total += abs(v)
        return total

    def _qwen_k(self, voice: str) -> float:
        info = self.voice_info(voice)
        return float(getattr(config, "QWEN_TEMPO", {}).get(info.get("mood_of", voice), 1.0))

    def _post_ref(self, audio: torch.Tensor, voice: str, engine: str = "espeech") -> torch.Tensor:
        """Реплика с ноутбука: очистка щелчков в паузах Qwen, хвост, темп голоса Qwen, эффект, громкость."""
        if engine == "qwen" and audio.numel() > self.sample_rate // 5:
            cleaned = self._clean_pause_clicks(audio.detach().cpu().numpy(), self.sample_rate)
            audio = torch.from_numpy(np.ascontiguousarray(cleaned, dtype=np.float32))
        audio = self._trim_trailing_noise(audio)
        if engine == "qwen":
            k = self._qwen_k(voice)
            if abs(k - 1.0) > 0.005:
                audio = self._atempo(audio, k)
        fx = self.voice_info(voice).get("fx")
        if fx:
            audio = self._apply_fx(audio, fx)
        return self._match_loudness(audio, voice)

    _FX_CACHE_VERSIONS = {"psy3b": "v3"}

    @classmethod
    def _fx_cache_tag(cls, fx: str) -> str:
        ver = cls._FX_CACHE_VERSIONS.get(fx)
        return f"{fx}:{ver}" if ver else fx

    def _apply_fx(self, audio: torch.Tensor, chain: str) -> torch.Tensor:
        from src import voice_fx  # parselmouth и pyworld грузятся только когда нужен эффект
        x = audio.squeeze().detach().cpu().numpy()
        return torch.from_numpy(voice_fx.apply(x, chain, self.sample_rate))

    # ─── Обработка звука ───────────────────────────────────────────────

    # K-взвешивание ITU-R BS.1770-4 для 48 кГц: полка +4 дБ выше ~1,5 кГц и срез ниже ~38 Гц
    _K_SHELF = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585])
    _K_HIGHPASS = ([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])

    @classmethod
    def _lufs(cls, x, sample_rate: int) -> float:
        """Громкость моно-звука по ITU-R BS.1770-4, LUFS: блоки 400 мс через 100 мс, пороги -70 LUFS и -10 LU.
        Только 48 кГц (частота комплекса), иначе и для звука короче блока nan. Свой расчёт на scipy:
        torchaudio.functional.loudness на процессоре Freeman (без AVX2) иногда падал с «Illegal instruction»."""
        from scipy.signal import lfilter
        y = np.asarray(x, dtype=np.float64).reshape(-1)
        blk, hop = int(0.4 * sample_rate), int(0.1 * sample_rate)
        if sample_rate != 48000 or len(y) < blk:
            return float("nan")
        y = lfilter(*cls._K_HIGHPASS, lfilter(*cls._K_SHELF, y))
        c = np.concatenate([[0.0], np.cumsum(y * y)])
        starts = np.arange(1 + (len(y) - blk) // hop) * hop
        z = (c[starts + blk] - c[starts]) / blk
        z = z[-0.691 + 10 * np.log10(np.maximum(z, 1e-20)) > -70]
        if not len(z):
            return float("nan")
        z = z[-0.691 + 10 * np.log10(z) > -0.691 + 10 * np.log10(z.mean()) - 10]
        return float(-0.691 + 10 * np.log10(z.mean()))

    def _match_loudness(self, audio: torch.Tensor, voice: str) -> torch.Tensor:
        """Голос по записи (гретчины, орки, готовые голоса RVC) повторяет громкость образца или модели: записи друга
        громче рассказчика на 5-8 LU, часть моделей RVC тише на 3-6 LU. Реплику приводим к config.REF_VOICE_LUFS
        (ITU-R BS.1770): громкую опускаем, тихую поднимаем не больше чем на REF_VOICE_MAX_BOOST дБ (почти
        беззвучную не раздуваем), а пики выше TTS_RAW_MAX_PEAK срезает ограничитель ffmpeg alimiter.
        Реплики короче 0,5 с не меряются: окно измерения 0,4 с."""
        target = getattr(config, "REF_VOICE_LUFS", None)
        if target is None or not self.voice_info(voice).get("ref_wav") or audio.numel() < self.sample_rate // 2:
            return audio
        try:
            lufs = self._lufs(audio.detach().cpu().numpy(), self.sample_rate)
        except Exception:  # noqa: BLE001 - без замера реплика остаётся как есть
            return audio
        if not np.isfinite(lufs):
            return audio
        if lufs > target:
            return audio * float(10 ** ((target - lufs) / 20))
        boost = min(target - lufs, float(getattr(config, "REF_VOICE_MAX_BOOST", 10.0)))
        if boost < 0.5:
            return audio
        gain = float(10 ** (boost / 20))
        max_peak = float(getattr(config, "TTS_RAW_MAX_PEAK", 0.92))
        if float(audio.abs().max()) * gain <= max_peak:
            return audio * gain
        x = np.ascontiguousarray(audio.squeeze().detach().cpu().numpy(), dtype=np.float32)

        def limited(db: float) -> np.ndarray:  # усиление + ограничитель пиков (latency=1: без сдвига, длина та же)
            out = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "f32le", "-ar", str(self.sample_rate), "-ac", "1",
                                  "-i", "pipe:0", "-af", f"volume={db:.2f}dB,alimiter=limit={max_peak}:attack=5:"
                                  "release=50:level=0:latency=1", "-f", "f32le", "pipe:1"],
                                 input=x.tobytes(), capture_output=True, check=True, timeout=120).stdout
            y = np.frombuffer(out, dtype=np.float32).copy()
            if abs(y.size - x.size) > self.sample_rate // 100:
                raise RuntimeError(f"длина {y.size} вместо {x.size}")
            return y[: x.size] if y.size >= x.size else np.pad(y, (0, x.size - y.size))
        try:
            y = limited(boost)
            # ограничитель отнимает 1-2 дБ и там, где срезает редкие пики: второй проход добирает недостающее
            short = target - self._lufs(y, self.sample_rate)
            if np.isfinite(short) and short > 0.5:
                y = limited(min(boost + short, float(getattr(config, "REF_VOICE_MAX_BOOST", 10.0)) + 3.0))
            return torch.from_numpy(y)
        except Exception as e:  # noqa: BLE001 - без ffmpeg поднимаем только до пика
            print(f"[TTS] ограничитель не сработал ({e}), реплика поднята только до пика", flush=True)
            return audio * (max_peak / float(audio.abs().max()))

    def _cap_audio_peak(self, audio_data):
        """Ограничивает пик сырого TTS-сегмента до безопасного уровня."""
        arr = np.asarray(audio_data, dtype=np.float32)
        if arr.size == 0:
            return arr
        peak = float(np.max(np.abs(arr)))
        max_peak = float(getattr(config, "TTS_RAW_MAX_PEAK", 0.92))
        if peak > max_peak and peak > 0:
            arr = arr * (max_peak / peak)
        return arr

    def _ensure_wav_peak(self, filepath: str) -> None:
        """Мягко снижает пик WAV-файла, если он выше TTS_RAW_MAX_PEAK."""
        try:
            data, rate = sf.read(filepath)
            arr = self._cap_audio_peak(data)
            if np.max(np.abs(np.asarray(data))) > np.max(np.abs(arr)) + 1e-6:
                sf.write(filepath, arr, rate)
        except Exception:
            pass

    def _trim_trailing_noise(self, audio: torch.Tensor, threshold: float = 0.01) -> torch.Tensor:
        """Обрезает тихий шум/артефакт в конце аудио."""
        if len(audio) < self.sample_rate // 10:
            return audio
        above = (torch.abs(audio) > threshold).nonzero(as_tuple=True)[0]
        if len(above) == 0:
            return audio
        cut_point = min(above[-1].item() + int(self.sample_rate * 0.05), len(audio))
        trimmed = audio[:cut_point]
        fade_len = min(int(self.sample_rate * 0.02), len(trimmed))
        if fade_len > 0:
            trimmed[-fade_len:] *= torch.linspace(1.0, 0.0, fade_len)
        return trimmed


def save_voice_sample(engine: "TTSEngine", voice: str, path: str) -> str:
    """Делает mp3-сэмпл голоса (без подмены на запасной голос). Возвращает путь.
    Голос по записи (фэнтези) озвучивается ESpeech: нужен ноутбук, в любом режиме движка."""
    info = config.VOICE_CATALOG[voice]
    text = info.get("sample_text") or (
        f"Здравствуйте! Меня зовут {info['name']}. Ты правда думаешь, что мы успеем до темноты? "
        "Конечно успеем! Только не отставай."
    )
    if info.get("fx_base"):
        wav_path, _, _ = engine.render_line(clean_for_tts(text, keep_ellipsis=engine.synth == "espeech"), voice)
        audio = torch.from_numpy(sf.read(wav_path, dtype="float32")[0])
    elif info.get("ref_wav"):
        audio = engine._synthesize_espeech(clean_for_tts(text, keep_ellipsis=True), voice)
    else:
        audio = engine._synthesize(clean_for_tts(text), voice, precleaned=True)
    data = engine._cap_audio_peak(audio.squeeze().detach().cpu().numpy())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wav = path + ".tmp.wav"
    sf.write(wav, data, engine.sample_rate)
    try:
        AudioSegment.from_wav(wav).set_channels(1).export(path, format="mp3", bitrate="64k")
    finally:
        os.remove(wav)
    return path


def prune_audio_cache(
    cache_dir: str,
    max_gb: float = 30.0,
    max_days: int = 60,
    dry_run: bool = False,
) -> Dict[str, object]:
    """LRU-очистка аудиокэша: удаляет устаревшие .espeech.wav при наличии основного .wav,
    файлы старше max_days и самые старые .wav сверх лимита max_gb (вместе с их .asr).
    Папка espeech_refs/ и json-метаданные не трогаются."""
    res = {"removed_fallback": 0, "removed_lru": 0, "freed_bytes": 0, "remaining_bytes": 0}
    if not cache_dir or not os.path.isdir(cache_dir):
        return res
    now = time.time()
    max_age_sec = max(0, int(max_days)) * 86400 if max_days else 0
    max_bytes = int(max(0.0, float(max_gb)) * (1024 ** 3)) if max_gb else 0

    wavs = []
    for entry in os.scandir(cache_dir):
        if not entry.is_file():
            continue
        name = entry.name
        if not name.endswith(".wav"):
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if name.endswith(".espeech.wav"):
            main_wav = os.path.join(cache_dir, name[:-len(".espeech.wav")] + ".wav")
            if os.path.exists(main_wav):
                res["removed_fallback"] += 1
                res["freed_bytes"] += st.st_size
                if not dry_run:
                    try:
                        os.remove(entry.path)
                    except OSError:
                        pass
                continue
        wavs.append((st.st_mtime, st.st_size, entry.path))

    wavs.sort(key=lambda x: x[0])  # от самых старых к новым
    total_bytes = sum(x[1] for x in wavs)

    def _drop_wav(path: str, size: int) -> None:
        nonlocal total_bytes
        res["removed_lru"] += 1
        res["freed_bytes"] += size
        total_bytes -= size
        if not dry_run:
            for p in (path, path + ".asr"):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass

    for mtime, size, path in wavs:
        too_old = bool(max_age_sec and (now - mtime) > max_age_sec)
        over_limit = bool(max_bytes and total_bytes > max_bytes)
        if too_old or over_limit:
            _drop_wav(path, size)

    res["remaining_bytes"] = max(0, total_bytes)
    return res
