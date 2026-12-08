"""
Lenin Audio Books 0.4: мульти-TTS движок.

Движки (поле "engine" в config.VOICE_CATALOG):
  silero      Silero v5_6_ru, 5 голосов, сам ставит ударения и решает омографы
  silero_cis  Silero v5_cis_base, 29 русских голосов ru_*, ударения ставит silero-stress
  edge        Microsoft Edge TTS (облако): повторы, таймаут, запасной голос Silero
  espeech     (режим всей книги, synth="espeech") ESpeech-TTS RL-V2 на видеокарте ноутбука: каждый голос
              каталога клонируется по образцу, который он сам прочитал; ударения: гибрид Silero + RUAccent

Принципы:
1. Строгий лимит потоков CPU (torch.set_num_threads), защита сервера Freeman.
2. Модели Silero грузятся из локальных файлов (models/silero), интернет не нужен.
3. Кэш сегментов по SHA-256 от (модель, голос, текст). Ошибки в кэш не попадают.
4. Если Edge не ответил, реплика озвучивается запасным голосом Silero и это видно в логе.
5. Единый формат аудио: 48000 Гц, моно, float32.
"""
import os
import shutil
import hashlib
import tempfile
import asyncio
import base64
import io
import json
import subprocess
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

# ─── Единый темп голосов (08.12.2026) ───────────────────────────────────
# Голоса каталога от природы читают с разной скоростью: одни и те же три абзаца eugene прочитывает за 20 с,
# рассказчик ru_alexandr за 25 с, ru_ramilia за 37 с. В ESpeech это расходилось дальше (образец eugene в 1,25
# раза быстрее рассказчика -> паузы, гудение, повторы). Владелец проекта: один «x1» для всех голосов,
# а скорость из веба (0,85, 1,25) одинаково ускоряет всю книгу при сборке. Поэтому каждый голос читает на
# той ступени скорости Silero (SSML prosody), которая ближе всего к темпу рассказчика, остаток (до 10%)
# в режиме Silero добирается ffmpeg atempo (высота голоса не меняется), у Edge скорость ставится точным
# процентом. Образец для ESpeech читается на той же ступени, остаток выравнивает калибровка сервера.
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

try:
    import edge_tts
    HAS_EDGE_TTS = True
except ImportError:
    HAS_EDGE_TTS = False

try:
    # NNPACK не поддерживается этим процессором и засоряет лог сотней предупреждений
    torch.backends.nnpack.set_flags(False)
except Exception:
    pass


class EdgeUnavailable(RuntimeError):
    """Edge TTS не вернул звук после всех попыток."""


class ESpeechUnavailable(RuntimeError):
    """Сервер ESpeech на ноутбуке не отвечает. Озвучка останавливается (голоса в книге не должны смешиваться),
    готовые реплики остаются в кэше: повторный запуск продолжит с того же места."""


class TTSEngine:
    """Синтез речи: Silero v5_6 + Silero CIS + Microsoft Edge TTS."""

    def __init__(self, synth: str = "silero"):
        self.synth = synth if synth in ("silero", "espeech") else "silero"
        self.cpu_threads = getattr(config, "CPU_THREADS", 4)
        torch.set_num_threads(self.cpu_threads)
        print(f"[TTS 0.4] Лимит CPU потоков: {self.cpu_threads}", flush=True)

        self.device = torch.device("cpu")
        self.sample_rate = config.SILERO_SAMPLE_RATE
        self._models: Dict[str, object] = {}
        self._accentor = None

        # Основная модель грузится сразу, чтобы ошибка была видна в начале
        self.model = self._get_model("silero")

        self.cache_dir = getattr(config, "CACHE_DIR", os.path.join(config.OUTPUT_DIR, "cache"))
        os.makedirs(self.cache_dir, exist_ok=True)

        self.available_speakers = list(config.VOICE_CATALOG.keys())
        self.edge_failed_streak = 0
        self.edge_disabled = False
        self.fallback_count = 0
        self._espeech_voices = set()
        self._espeech_server_voices = {}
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
        return config.VOICE_CATALOG.get(voice, {})

    def _cache_key(self, voice: str, text: str) -> str:
        if self.synth == "espeech":
            return hashlib.sha256(f"{config.ESPEECH_TAG}|{voice}|{text}".encode("utf-8")).hexdigest()
        info = self.voice_info(voice)
        engine = info.get("engine", "silero")
        if engine == "edge":
            model_tag = f"edge:{info.get('voice_id')}"
        else:
            model_tag = config.SILERO_MODEL_FILES.get(engine, ("?",))[0]
        content_key = f"{model_tag}|{voice}|{text}"
        vt = self.voice_tempo(voice)
        if vt.get("rate") not in (None, "medium", "+0%") or vt.get("stretch", 1.0) != 1.0:
            content_key += f"|tempo:{vt.get('rate')}:{vt.get('stretch', 1.0):.3f}"
        if len(text) > config.TTS_MAX_CHUNK_LENGTH:
            content_key += "|p2"  # стыки кусков с паузой как между предложениями (декабрь 2026)
        content_key = content_key.encode("utf-8")
        return hashlib.sha256(content_key).hexdigest()

    def _fallback_voice(self, voice: str) -> str:
        info = self.voice_info(voice)
        fb = info.get("fallback")
        if fb in config.VOICE_CATALOG and self.voice_info(fb).get("engine") != "edge":
            return fb
        return "eugene" if info.get("gender") != "female" else "xenia"

    # ─── Озвучка сценария ──────────────────────────────────────────────

    def _cache_path(self, voice: str, text: str) -> str:
        return os.path.join(self.cache_dir, f"{self._cache_key(voice, text)}.wav")

    @staticmethod
    def _cache_ok(path: str) -> bool:
        return os.path.exists(path) and os.path.getsize(path) > 400

    def _store(self, audio_tensor: torch.Tensor, cache_file: str) -> None:
        audio_data = self._cap_audio_peak(audio_tensor.squeeze().detach().cpu().numpy())
        tmp = cache_file + ".tmp.wav"
        sf.write(tmp, audio_data, self.sample_rate)
        os.replace(tmp, cache_file)  # атомарно: недописанный файл не попадёт в кэш

    def render_line(self, text: str, voice: str) -> Tuple[str, str, bool]:
        """Возвращает (путь к wav в кэше, фактический голос, взято ли из кэша)."""
        cache_file = self._cache_path(voice, text)
        if self._cache_ok(cache_file):
            return cache_file, voice, True
        if self.synth == "espeech":
            self._store(self._synthesize_espeech(text, voice), cache_file)
            return cache_file, voice, False
        info = self.voice_info(voice)
        if info.get("engine") == "edge":
            if not self.edge_disabled:
                try:
                    audio = self._synthesize(text, voice, precleaned=True)
                    self.edge_failed_streak = 0
                    self._store(audio, cache_file)
                    return cache_file, voice, False
                except EdgeUnavailable as e:
                    self.edge_failed_streak += 1
                    print(f"  [Edge] {e}", flush=True)
                    if self.edge_failed_streak >= getattr(config, "EDGE_MAX_FAILED_LINES", 3):
                        self.edge_disabled = True
                        print("  [Edge] Сервис не отвечает несколько реплик подряд: до конца книги используется запасной голос Silero.", flush=True)
            voice = self._fallback_voice(voice)
            self.fallback_count += 1
            cache_file = self._cache_path(voice, text)
            if self._cache_ok(cache_file):
                return cache_file, voice, True
        self._store(self._synthesize(text, voice, precleaned=True), cache_file)
        return cache_file, voice, False

    def generate_audio_for_script(
        self,
        script: List[Dict],
        progress_callback: Optional[Callable] = None,
        parts_dir: Optional[str] = None,
    ) -> List[Dict]:
        """
        Генерирует .wav файлы для каждой записи сценария с SHA-256 кэшированием.

        Args:
            parts_dir: папка для частей этого запуска (по умолчанию config.AUDIO_PARTS_DIR)

        Returns:
            список словарей {"part_id", "filepath", "type", "is_thought", "voice"}
        """
        parts_dir = parts_dir or config.AUDIO_PARTS_DIR
        os.makedirs(parts_dir, exist_ok=True)
        total = len(script)
        generated_files = []
        cache_hits = 0
        errors = 0
        scene_pending = False  # новая сцена началась с пропущенной (пустой) реплики: пауза уходит следующей

        # Номера глав («I. Сны», «II. Братство») читаем как «Глава первая», только если пронумерованных
        # заголовков в книге хотя бы два: одиночный «5. Ариман: Первый принц» это номер рассказа в цикле
        numbered_heads = sum(1 for e in script if e.get("type") == "chapter_title"
                             and spoken_heading(e.get("text", "")) != e.get("text", "")) >= 2
        # Пропуски слов: новые реплики ESpeech фоном распознаются, после прохода чинятся (src/asr_guard.py)
        guard = None
        if self.synth == "espeech":
            from src.asr_guard import Guard
            guard = Guard.start(config)
            if guard:
                print("[Проверка] реплики ESpeech проверяются распознаванием речи (пропуски слов)", flush=True)
        for i, entry in enumerate(script):
            part_id = entry["part_id"]
            voice = entry["voice"]
            text = entry["text"]
            speaker = entry["speaker"]
            is_thought = entry.get("is_thought", False)

            if voice not in config.VOICE_CATALOG:
                print(f"  ПРЕДУПРЕЖДЕНИЕ: голос '{voice}' не найден в каталоге, используем '{config.DEFAULT_NARRATOR_VOICE}'", flush=True)
                voice = config.DEFAULT_NARRATOR_VOICE

            filepath = os.path.join(parts_dir, f"part_{part_id:05d}.wav")
            # Заголовок «IV. Название» читается как «Глава четвёртая. Название», в оглавлении остаётся как есть
            cleaned_text = clean_for_tts(spoken_heading(text) if numbered_heads and entry["type"] == "chapter_title" else text,
                                         keep_ellipsis=self.synth == "espeech")

            if not cleaned_text or len(cleaned_text) < 2:
                print(f"  [{i+1}/{total}] ПРОПУСК (пустой текст): \"{text[:50]}\"", flush=True)
                scene_pending = scene_pending or bool(entry.get("scene_start"))
                continue
            scene_start = bool(entry.get("scene_start")) or scene_pending
            scene_pending = False

            text_preview = cleaned_text[:50] + "..." if len(cleaned_text) > 50 else cleaned_text
            if progress_callback:
                progress_callback(i + 1, total, speaker, voice, text_preview)
            else:
                print(f"  [{i+1}/{total}] {speaker} ({voice}) | \"{text_preview}\"", flush=True)

            try:
                # Запасной голос (если Edge не ответил) кэшируется под своим ключом,
                # поэтому в следующий раз Edge будет снова опробован
                cache_file, used_voice, from_cache = self.render_line(cleaned_text, voice)
                cache_hits += int(from_cache)
                shutil.copyfile(cache_file, filepath)
                self._ensure_wav_peak(filepath)
                if guard and not guard.done(cache_file):
                    guard.submit(dict(part_id=part_id, cache_file=cache_file, text=cleaned_text,
                                      voice=used_voice, filepath=filepath))
                generated_files.append({
                    "part_id": part_id, "filepath": filepath, "voice": used_voice,
                    "type": entry["type"], "is_thought": is_thought, "text": text, "pid": entry.get("pid"),
                    "scene_start": scene_start,
                })
            except Exception as e:
                if isinstance(e, ESpeechUnavailable):
                    raise  # без ноутбука книгу не продолжить: не вставляем тишину вместо реплик
                errors += 1
                print(f"  ОШИБКА при генерации part_{part_id}: {e}", flush=True)
                silence = np.zeros(self.sample_rate, dtype=np.float32)
                sf.write(filepath, silence, self.sample_rate)  # только в часть книги, НЕ в кэш
                generated_files.append({
                    "part_id": part_id, "filepath": filepath, "voice": voice,
                    "type": entry["type"], "is_thought": is_thought, "text": text, "pid": entry.get("pid"),
                    "scene_start": scene_start,
                })

        if guard:
            self._repair_drops(guard)
        print(f"\n[TTS 0.4] Сгенерировано {len(generated_files)} аудиофайлов (из кэша: {cache_hits}).", flush=True)
        if self.fallback_count:
            print(f"[TTS 0.4] Edge недоступен: {self.fallback_count} реплик озвучено запасным голосом Silero.", flush=True)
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
            for it in guard.suspects:
                best_drops, best_file = it["drops"], None
                print(f"  [Проверка] part_{it['part_id']}: пропало " + "; ".join(f"«{d[0]}» (слышно «{d[1]}»)" for d in it["drops"]), flush=True)
                for k in range(getattr(config, "ASR_MAX_RETRY", 2)):
                    tmp = it["cache_file"] + f".try{k}.wav"
                    try:
                        self._store(self._synthesize_espeech(it["text"], it["voice"]), tmp)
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
                    shutil.copyfile(it["cache_file"], it["filepath"])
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
        """Синтезирует текст выбранным голосом. Для Edge при неудаче бросает EdgeUnavailable.
        tempo: "full" темп рассказчика (ступень Silero и остаток atempo), "preset" только ступень
        (образец для ESpeech), "off" как голос читает сам (замер темпа)."""
        info = self.voice_info(voice)
        engine = info.get("engine", "silero")
        vt = self.voice_tempo(voice) if tempo != "off" else {}
        if rate and tempo != "off":  # своя ступень (образец ESpeech у ESPEECH_REF_SLOWER)
            vt = dict(vt, rate=rate)

        if engine == "edge":
            if not HAS_EDGE_TTS:
                raise EdgeUnavailable("пакет edge-tts не установлен")
            return self._synthesize_edge(
                text, info.get("voice_id", "ru-RU-DmitryNeural"),
                rate=vt.get("rate") or info.get("rate", "+0%"), pitch=info.get("pitch_shift", "+0Hz"),
            )
        audio = self._synthesize_silero(text, voice, precleaned, vt.get("rate") or "medium")
        stretch = vt.get("stretch", 1.0) if tempo == "full" else 1.0
        return self._atempo(audio, stretch) if stretch != 1.0 else audio

    def _synthesize_silero(self, text: str, voice: str, precleaned: bool, rate: str = "medium") -> torch.Tensor:
        info = self.voice_info(voice)
        engine = info.get("engine", "silero")

        if engine not in config.SILERO_MODEL_FILES:
            engine, voice = "silero", config.DEFAULT_NARRATOR_VOICE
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

    def _synthesize_edge(self, text: str, voice_id: str, rate: str = "+0%", pitch: str = "+0Hz") -> torch.Tensor:
        """Edge TTS с повторами и таймаутом, результат приводится к 48000 Гц моно."""
        clean_edge_text = text.replace("+", "")  # Edge ставит ударения сам

        async def _run():
            communicate = edge_tts.Communicate(clean_edge_text, voice_id, rate=rate, pitch=pitch)
            mp3_data = bytearray()
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    mp3_data.extend(chunk["data"])
            return bytes(mp3_data)

        retries = getattr(config, "EDGE_RETRIES", 3)
        timeout = getattr(config, "EDGE_TIMEOUT_SEC", 40)
        last_err = "нет звука"
        for attempt in range(1, retries + 1):
            try:
                mp3_bytes = asyncio.run(asyncio.wait_for(_run(), timeout=timeout))
                if mp3_bytes and len(mp3_bytes) >= 100:
                    return self._mp3_bytes_to_tensor(mp3_bytes)
                last_err = "пустой ответ"
            except asyncio.TimeoutError:
                last_err = f"таймаут {timeout} с"
            except Exception as e:
                last_err = f"{type(e).__name__}: {str(e)[:80]}"
            if attempt < retries:
                time.sleep(2 * attempt)
        raise EdgeUnavailable(f"{voice_id}: {retries} попытки без звука ({last_err})")

    def _mp3_bytes_to_tensor(self, mp3_bytes: bytes) -> torch.Tensor:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp.write(mp3_bytes)
            tmp_path = tmp.name
        try:
            seg = AudioSegment.from_file(tmp_path, format="mp3")
            seg = seg.set_frame_rate(self.sample_rate).set_channels(1)
            samples = np.array(seg.get_array_of_samples(), dtype=np.float32) / 32768.0
            return torch.from_numpy(samples)
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass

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
        """Образец для клонирования: эталонная фраза, прочитанная этим голосом каталога (Silero, СНГ или Edge)."""
        if voice in self._espeech_voices:
            return
        ref_dir = os.path.join(self.cache_dir, "espeech_refs")
        os.makedirs(ref_dir, exist_ok=True)
        path = os.path.join(ref_dir, f"{voice}.wav")
        text = clean_for_tts(config.ESPEECH_REF_TEXT)
        self._espeech_ref(path, text, voice)
        wav = open(path, "rb").read()
        h = hashlib.sha256(wav + text.encode("utf-8")).hexdigest()[:16]
        if self._espeech_server_voices.get(voice) != h:
            stressed = self._get_accentor()(text, stress_single_vowel=False)
            code, body, _ = self._espeech_request(
                "POST", "/voice", {"name": voice, "text": text, "stressed": stressed,
                                   "wav_b64": base64.b64encode(wav).decode("ascii")}, timeout=180)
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
        info = self.voice_info(voice)
        total = 0.0
        for text in TEMPO_TEXTS:
            if info.get("engine") == "edge":
                audio = self._synthesize_edge(clean_for_tts(text), info.get("voice_id", "ru-RU-DmitryNeural"),
                                              rate=rate, pitch=info.get("pitch_shift", "+0Hz"))
            else:
                audio = self._synthesize_silero(clean_for_tts(text), voice, True, rate)
            total += self._speech_span(audio, self.sample_rate)
        return total

    def voice_tempo(self, voice: str) -> Dict:
        """Темп голоса к рассказчику config.TEMPO_REFERENCE_VOICE: {"rate": ступень Silero или процент Edge,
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
        if engine != "edge" and engine not in config.SILERO_MODEL_FILES:
            return {}
        path = os.path.join(self.cache_dir, "voice_tempo.json")
        try:
            data = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        ref_voice = getattr(config, "TEMPO_REFERENCE_VOICE", "ru_alexandr")
        tag = (f"edge:{info.get('voice_id')}" if engine == "edge"
               else f"{config.SILERO_MODEL_FILES[engine][0]}:{info.get('speaker', voice)}")
        key = f"{TEMPO_VERSION}|{tag}|{ref_voice}"
        if data.get(voice, {}).get("key") == key:
            self._voice_tempo[voice] = data[voice]
            return data[voice]
        try:
            ref = data.get("_ref", {})
            if ref.get("key") != f"{TEMPO_VERSION}|{ref_voice}":
                ref = {"key": f"{TEMPO_VERSION}|{ref_voice}", "dur": self._tempo_duration(ref_voice, "medium")}
                data["_ref"] = ref
            tol = getattr(config, "VOICE_TEMPO_TOL", 0.03)
            if engine == "edge":
                t0 = ref["dur"] / self._tempo_duration(voice, "+0%")
                pct = int(round((t0 - 1) * -100 / t0))
                rate = f"{pct:+d}%"
                res = {"key": key, "rate": rate, "tempo": round(t0, 3), "natural": round(t0, 3), "stretch": 1.0}
            else:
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
        except EdgeUnavailable as e:  # Edge недоступен: голос читает как раньше, замер в другой раз
            print(f"[TTS] темп голоса {voice} не измерен: {e}", flush=True)
            self._voice_tempo[voice] = {}
            return {}
        data[voice] = res
        tmp = path + ".tmp"
        json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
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
        marker = path + ".tempo"
        try:
            note = json.load(open(marker, encoding="utf-8"))
        except (OSError, ValueError):
            note = {}
        if self._cache_ok(path) and note.get("rate") == rate and note.get("v") == TEMPO_VERSION:
            return
        try:
            audio = self._synthesize(text, voice, precleaned=True, tempo="preset", rate=rate)
        except EdgeUnavailable:
            audio = self._synthesize(text, self._fallback_voice(voice), precleaned=True, tempo="preset")
        self._store(audio, path)
        span = self._speech_span(audio, self.sample_rate)
        syl = sum(ch in "аеёиоуыэюяАЕЁИОУЫЭЮЯ" for ch in text)
        tempo = syl / span / config.ESPEECH_REF_RATE if span else 1.0
        json.dump({"v": TEMPO_VERSION, "rate": rate, "tempo": round(tempo, 3)},
                  open(marker, "w", encoding="utf-8"), ensure_ascii=False)
        print(f"[ESpeech] образец {voice}: ступень {rate}, темп {tempo:.2f} от рассказчика", flush=True)

    def _synthesize_espeech(self, text: str, voice: str) -> torch.Tensor:
        """Реплика голосом ESpeech. Ударения в многосложных словах ставит Silero (с учётом словарей и «вс+е»),
        какие односложные выделить, решает RUAccent на ноутбуке."""
        self._espeech_voice(voice)
        body = {"voice": voice, "text": text, "stressed": self._get_accentor()(text, stress_single_vowel=False)}
        for _ in range(3):
            code, data, _ = self._espeech_request("POST", "/tts", body, timeout=120 + len(text) * 0.5)
            if code == 200:
                x, sr = sf.read(io.BytesIO(data), dtype="float32")
                if sr != self.sample_rate:
                    raise RuntimeError(f"ESpeech вернул {sr} Гц вместо {self.sample_rate}")
                return self._trim_trailing_noise(torch.from_numpy(np.ascontiguousarray(x)))
            if code == 404:  # сервер перезапущен без образцов: передаём образец заново
                self._espeech_voices.discard(voice)
                self._espeech_server_voices.pop(voice, None)
                self._espeech_voice(voice)
                continue
            raise RuntimeError(f"ESpeech: {code} {data[:300].decode('utf-8', 'replace')}")
        raise RuntimeError(f"ESpeech не принимает образец голоса {voice}")

    # ─── Обработка звука ───────────────────────────────────────────────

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
    """Делает mp3-сэмпл голоса (без подмены на запасной голос). Возвращает путь."""
    info = config.VOICE_CATALOG[voice]
    text = (
        f"Здравствуйте! Меня зовут {info['name']}. Ты правда думаешь, что мы успеем до темноты? "
        "Конечно успеем! Только не отставай."
    )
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
