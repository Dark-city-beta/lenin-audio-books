"""
Lenin Audio Books 0.4: сборщик аудиокниги (AudioAssembler).

1. Линейная сборка: части пишутся подряд в WAV на диске (раньше pydub `+=` копировал всю
   книгу на каждом шаге, время росло квадратично, а книга целиком висела в памяти).
2. Громкость по голосам: для каждого голоса одно усиление до TARGET_LOUDNESS_LUFS
   (медиана громкости его фраз). Интонации внутри голоса сохраняются, голоса выровнены между собой.
3. Экспорт через ffmpeg прямо из WAV, без двойного сжатия:
   MP3 (моно, главы ID3 CHAP, обложка) и M4B (AAC, главы, обложка).
4. Файл глав <книга>_chapters.json для нарезки длинных книг под Telegram.
5. Фильтр внутренних мыслей: мягкий срез высоких частот и -1.5 дБ.
6. (декабрь 2026) Пики срезает плавный ограничитель (окно 10 мс), а не уменьшение всей фразы:
   раньше 6 фраз из 10 после выравнивания упирались в потолок и становились тише целиком,
   громкость прыгала от фразы к фразе, а книга выходила тише цели (-20.4 LUFS при цели -19).
   Края фраз сглажены (4 мс), чтобы не было щелчков; после разрыва сцены пауза длиннее.
"""
import json
import os
import re
import subprocess
import warnings
from typing import Dict, List, Optional

import numpy as np
import pyloudnorm as pyln
import soundfile as sf

import config

try:
    from scipy.signal import butter, fftconvolve, lfilter, resample_poly, sosfilt
    HAS_SCIPY = True
except ImportError:
    HAS_SCIPY = False
try:
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    HAS_NDIMAGE = True
except ImportError:
    HAS_NDIMAGE = False


class AudioAssembler:
    def __init__(self):
        self.target_loudness = config.TARGET_LOUDNESS_LUFS
        self.sample_rate = config.SILERO_SAMPLE_RATE
        self.max_peak = getattr(config, "ASSEMBLER_MAX_PEAK", 0.85)
        self.mp3_bitrate = getattr(config, "MP3_BITRATE", getattr(config, "EXPORT_BITRATE", "96k"))
        self.m4b_bitrate = getattr(config, "M4B_BITRATE", "64k")
        self._meter = pyln.Meter(self.sample_rate)
        self._hp75_sos = None
        self._thought_shelf_ba = None
        self._thought_ir = None
        self._thought_tail_samples = int(self.sample_rate * 0.85)
        self._tele_ir = None
        self._tele_tail_samples = int(self.sample_rate * 1.25)
        self._tele_dbl_hp_sos = None
        self._tele_dbl_lp_sos = None
        if HAS_SCIPY:
            sr = self.sample_rate
            self._hp75_sos = butter(2, 75, btype="highpass", fs=sr, output="sos")
            # Вариант A (обычная мысль): полный бас + high-shelf -2 дБ >6 кГц + темный реверб 1.0 с (wet 250-2500 Гц)
            self._thought_shelf_ba = self._high_shelf_ba(6000.0, -2.0, sr, q=0.707)
            self._thought_ir = self._make_dark_ir(sr, rt60=1.0, pre_ms=25, lo_hz=250, hi_hz=2500, seed=101)
            # Вариант B (телепатия +...+): полный бас + реверб 1.45 с (wet 250-2800 Гц) + микро-даблер 180-5500 Гц
            self._tele_ir = self._make_dark_ir(sr, rt60=1.45, pre_ms=35, lo_hz=250, hi_hz=2800, seed=202)
            self._tele_dbl_hp_sos = butter(2, 180, btype="highpass", fs=sr, output="sos")
            self._tele_dbl_lp_sos = butter(2, 5500, btype="lowpass", fs=sr, output="sos")

    # ─── Вспомогательное ───────────────────────────────────────────────

    def _read_mono(self, path: str) -> np.ndarray:
        data, rate = sf.read(path, dtype="float32", always_2d=False)
        if data.ndim > 1:
            data = data.mean(axis=1)
        if rate != self.sample_rate and HAS_SCIPY:
            g = np.gcd(rate, self.sample_rate)
            data = resample_poly(data, self.sample_rate // g, rate // g).astype(np.float32)
        return data

    def _loudness(self, data: np.ndarray) -> Optional[float]:
        if len(data) < self.sample_rate * 0.4:
            return None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                value = self._meter.integrated_loudness(data)
            return value if np.isfinite(value) and value > -70 else None
        except Exception:
            return None

    @staticmethod
    def _pause_for_part(e: Dict, nxt: Optional[Dict] = None) -> int:
        """Пауза после части. Реплика и ремарка из одного абзаца («— Пошли, — сказала она»)
        идут почти встык; между абзацами пауза длиннее, после авторского абзаца ещё длиннее.
        В сценариях без номера абзаца (размечены до декабря 2026) пауза по типу части, как раньше."""
        part_type = e.get("type", "narrator")
        if part_type == "chapter_title":
            return config.PAUSE_AFTER_CHAPTER_MS
        if nxt is not None and nxt.get("scene_start"):  # дальше новая сцена (в книге пустая строка)
            return getattr(config, "PAUSE_SCENE_BREAK_MS", 1600)
        if nxt is not None and e.get("pid") is not None and e.get("pid") == nxt.get("pid"):
            return config.PAUSE_SAME_PARAGRAPH_MS
        if part_type == "dialogue":
            return config.PAUSE_AFTER_DIALOGUE_MS
        if e.get("mood"):  # живое чтение: после боя пауза короче, после тихого и на спаде к спокойному длиннее
            from src.moods import pause_ms
            ms = pause_ms(e, nxt)
            if ms is not None:
                return ms
        return config.PAUSE_AFTER_NARRATOR_MS

    @staticmethod
    def _high_shelf_ba(f0: float, gain_db: float, sr: int, q: float = 0.707):
        A = 10.0 ** (gain_db / 40.0)
        w = 2.0 * np.pi * f0 / sr
        cw, sw = np.cos(w), np.sin(w)
        al = sw / (2.0 * q)
        sq = 2.0 * np.sqrt(A) * al
        b = np.array([
            A * ((A + 1.0) + (A - 1.0) * cw + sq),
            -2.0 * A * ((A - 1.0) + (A + 1.0) * cw),
            A * ((A + 1.0) + (A - 1.0) * cw - sq),
        ], dtype=np.float64)
        a = np.array([
            (A + 1.0) - (A - 1.0) * cw + sq,
            2.0 * ((A - 1.0) - (A + 1.0) * cw),
            (A + 1.0) - (A - 1.0) * cw - sq,
        ], dtype=np.float64)
        return b / a[0], a / a[0]

    @staticmethod
    def _make_dark_ir(sr: int, rt60: float, pre_ms: float, lo_hz: float, hi_hz: float, seed: int) -> np.ndarray:
        n = int(sr * min(rt60 * 1.15, 2.4))
        t = np.arange(n, dtype=np.float64) / sr
        ir = np.random.default_rng(seed).standard_normal(n) * np.exp(-6.91 * t / rt60)
        att = max(1, int(sr * 0.004))
        ir[:att] *= np.linspace(0.0, 1.0, att)
        ir = sosfilt(butter(2, lo_hz, btype="highpass", fs=sr, output="sos"), ir)
        ir = sosfilt(butter(2, hi_hz, btype="lowpass", fs=sr, output="sos"), ir)
        norm = float(np.sqrt(np.sum(ir ** 2))) or 1.0
        ir = ir / norm
        pre = np.zeros(int(sr * pre_ms / 1000.0), dtype=np.float64)
        return np.concatenate([pre, ir]).astype(np.float64)

    @staticmethod
    def _speech_rms(x: np.ndarray) -> float:
        if not x.size:
            return 1e-9
        p = np.abs(x)
        thr = float(p.max()) * 0.08
        m = p > thr
        return float(np.sqrt(np.mean(x[m] ** 2))) if np.any(m) else (float(np.sqrt(np.mean(x ** 2))) or 1e-9)

    def _micro_doubler(self, x: np.ndarray) -> np.ndarray:
        sr = self.sample_rate
        n = len(x)
        idx = np.arange(n, dtype=np.float64)
        t = idx / sr
        src = sosfilt(self._tele_dbl_hp_sos, x)
        src = sosfilt(self._tele_dbl_lp_sos, src)
        d1 = (14.0 + 1.3 * np.sin(2.0 * np.pi * 0.52 * t)) * sr / 1000.0
        d2 = (18.5 + 1.1 * np.sin(2.0 * np.pi * 0.38 * t + 1.9)) * sr / 1000.0
        y1 = np.interp(idx - d1, idx, src, left=0.0, right=0.0)
        y2 = np.interp(idx - d2, idx, src, left=0.0, right=0.0)
        out = 0.55 * y1 + 0.45 * y2
        return out * (self._speech_rms(x) / (self._speech_rms(out) or 1e-9))

    def _apply_thought_effect(self, data: np.ndarray, telepathy: bool = False) -> np.ndarray:
        """Мысль (Вариант A) или телепатия +...+ (Вариант B): полный бас + чистое пространство вокруг голоса.
        Возвращает массив длины len(data) + tail_samples, где [:len(data)] - основная фраза, а [len(data):] -
        мягко затухающий хвост реверба для бесшовного наложения в паузу."""
        if not data.size or self._hp75_sos is None:
            return (data * (10 ** (-0.5 / 20))).astype(np.float32)

        x = data.astype(np.float64, copy=True)
        # Мягкие края сухого голоса до свертки, чтобы исключить щелчки на стыках
        edge = min(int(self.sample_rate * 0.010), len(x) // 4)
        if edge > 1:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, edge)))
            x[:edge] *= ramp
            x[-edge:] *= ramp[::-1]

        ref_rms = self._speech_rms(x)
        dry = sosfilt(self._hp75_sos, x)

        if telepathy:
            ir = self._tele_ir
            tail_pad = self._tele_tail_samples
            wet_mix = 0.24
            gain_db = -0.3
            fade_tail_ms = 0.150
            dbl = self._micro_doubler(dry)
            dry_mix = dry + 0.14 * dbl
        else:
            b, a = self._thought_shelf_ba
            dry = lfilter(b, a, dry)
            ir = self._thought_ir
            tail_pad = self._thought_tail_samples
            wet_mix = 0.19
            gain_db = -0.5
            fade_tail_ms = 0.120
            dry_mix = dry

        wet = fftconvolve(dry, ir)[: len(x) + tail_pad]
        w_rms = self._speech_rms(wet[: len(x)]) or 1e-9
        wet = wet * (self._speech_rms(dry) / w_rms)

        out = np.zeros(len(wet), dtype=np.float64)
        out[: len(dry_mix)] += dry_mix
        out += wet_mix * wet

        # Подгонка речевой громкости на активном участке и плавный fade-out конца хвоста
        target_rms = ref_rms * (10.0 ** (gain_db / 20.0))
        out = out * (target_rms / (self._speech_rms(out[: len(x)]) or 1e-9))

        fo = min(int(self.sample_rate * fade_tail_ms), max(1, len(out) - len(x)))
        if fo > 1:
            out[-fo:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fo)))

        return out.astype(np.float32)

    def _limit(self, data: np.ndarray) -> np.ndarray:
        """Плавный ограничитель пиков: только там, где сигнал выше потолка, усиление на короткое время
        (рампа 10 мс до и после пика) опускается ровно настолько, чтобы пик лёг на потолок.
        Остальная фраза не тише. Без scipy.ndimage как раньше: вся фраза уменьшается до потолка."""
        if not data.size:
            return data
        a = np.abs(data)
        if float(a.max()) <= self.max_peak:
            return data
        if not HAS_NDIMAGE:
            return data * (self.max_peak / float(a.max()))
        g = np.minimum(1.0, self.max_peak / np.maximum(a, 1e-9)).astype(np.float32)
        w = max(1, int(self.sample_rate * 0.010))
        # минимум в окне ±w, затем среднее в окне ±w: усиление в каждой точке не выше нужного там
        g = minimum_filter1d(g, size=2 * w + 1, mode="nearest")
        g = uniform_filter1d(g, size=2 * w + 1, mode="nearest")
        return np.clip(data * g, -self.max_peak, self.max_peak).astype(np.float32)

    def _edge_fade(self, data: np.ndarray) -> np.ndarray:
        """Сглаживает 15 мс на краях фразы: убирает щелчки и резкий обрыв шума на стыках."""
        n = min(int(self.sample_rate * 0.015), len(data) // 4)
        if n > 1:
            ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
            data = data.copy()
            data[:n] *= ramp
            data[-n:] *= ramp[::-1]
        return data

    def _voice_gains(self, entries: List[Dict]) -> Dict[str, float]:
        """Проход 1: линейный коэффициент усиления для каждого голоса."""
        per_voice: Dict[str, List[float]] = {}
        peaks: Dict[str, float] = {}
        for e in entries:
            data = self._read_mono(e["filepath"])
            v = e.get("voice", "?")
            lu = self._loudness(data)
            if lu is not None:
                per_voice.setdefault(v, []).append(lu)
            if data.size:
                peaks[v] = max(peaks.get(v, 0.0), float(np.max(np.abs(data))))
        gains = {}
        for v in set(list(per_voice) + list(peaks)):
            if per_voice.get(v):
                gain_db = self.target_loudness - float(np.median(per_voice[v]))
                gain_db = float(np.clip(gain_db, -12.0, 18.0))
                gains[v] = 10 ** (gain_db / 20)
                print(f"  Громкость голоса {v}: {np.median(per_voice[v]):.1f} LUFS -> усиление {gain_db:+.1f} дБ", flush=True)
            else:  # только короткие фразы: выравниваем по пику, как раньше
                gains[v] = 0.7 / peaks[v] if peaks.get(v) else 1.0
        return gains

    # ─── Сборка ────────────────────────────────────────────────────────

    @staticmethod
    def output_base(base_output_path: str) -> str:
        """Путь книги без расширения. Отрезается только расширение звука: точки в названии книги
        («13.Джон Френч-Ариман.Неумирающий-2024») остаются. Раньше splitext отрезал всё после последней точки,
        книга сохранялась как «13.Джон Френч-Ариман.mp3», бот её не находил, а «Автор.Книга1» и «Автор.Книга2»
        перезаписывали друг друга (найдено 12.12.2026)."""
        root, ext = os.path.splitext(base_output_path)
        return root if ext.lower() in (".mp3", ".m4b", ".wav") else base_output_path

    def assemble(
        self,
        generated_files: List[Dict],
        base_output_path: str,
        export_format: str = "both",
        cover_image_path: Optional[str] = None,
        book_title: Optional[str] = None,
        author: Optional[str] = None,
        jingle_style: str = "none",
        speed: float = 1.0,
    ) -> Dict[str, Optional[str]]:
        """Собирает книгу. Возвращает {"mp3": путь|None, "m4b": путь|None, "chapters": путь, "duration_sec": float}.

        speed: скорость чтения. Книга собирается в обычном темпе, а ffmpeg (atempo) меняет темп при экспорте,
        не трогая высоту голоса; время глав пересчитывается, отбивки заранее растягиваются обратно и звучат как есть."""
        speed = config.normalize_speed(speed)
        base_no_ext = self.output_base(base_output_path)
        mp3_path, m4b_path = f"{base_no_ext}.mp3", f"{base_no_ext}.m4b"
        wav_path = f"{base_no_ext}.assembling.wav"
        chapters_path = f"{base_no_ext}_chapters.json"
        book_title = book_title or os.path.basename(base_no_ext)
        author = author or "Lenin Audio Books"

        print(f"\n[СБОРКА 0.4] Начало сборки: {book_title}", flush=True)
        print(f"  Формат: {export_format.upper()}", flush=True)

        entries = []
        for e in sorted(generated_files, key=lambda item: item["part_id"]):
            if os.path.exists(e["filepath"]):
                entries.append(e)
            else:
                print(f"  ПРОПУСК: {e['filepath']} не найден", flush=True)
        total = len(entries)

        gains = self._voice_gains(entries)

        jingle = None
        if jingle_style and jingle_style != "none":
            config.load_custom_jingles()
            jpath = config.jingle_wav_path(jingle_style)
            if os.path.exists(jpath):
                jingle = self._read_mono(jpath)
                fade = min(int(self.sample_rate * 0.4), len(jingle))
                jingle[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
                jingle = np.concatenate([jingle, np.zeros(int(self.sample_rate * 0.5), dtype=np.float32)])
                if speed != 1.0:
                    # общий atempo при экспорте ускорит всё, поэтому отбивку заранее замедляем на столько же
                    jingle = self._stretch(jingle, 1.0 / speed, base_no_ext)

        sr = self.sample_rate
        written = 0  # сэмплов
        last_jingle_end = -10**12
        chapters = []
        current_title, chapter_start = "Начало", 0
        step = max(1, total // 40)

        carry_tail = np.zeros(0, dtype=np.float32)

        def _flush_tail(out_file) -> None:
            nonlocal carry_tail, written
            if carry_tail.size == 0:
                return
            buf = self._limit(carry_tail)
            fo = min(int(sr * 0.040), len(buf) // 2)
            if fo > 1:
                buf = buf.copy()
                buf[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
            out_file.write(np.clip(buf, -1.0, 1.0))
            written += len(buf)
            carry_tail = np.zeros(0, dtype=np.float32)

        with sf.SoundFile(wav_path, "w", samplerate=sr, channels=1, subtype="PCM_16") as out:
            for index, e in enumerate(entries):
                part_type = e.get("type", "narrator")
                if part_type == "chapter_title":
                    _flush_tail(out)
                    if written > chapter_start:
                        chapters.append({"title": current_title, "start_ms": chapter_start * 1000 // sr, "end_ms": written * 1000 // sr})
                    current_title = re.sub(r"\s+", " ", (e.get("text") or "").replace("+", "").strip(" *\t\n")) or f"Глава {len(chapters) + 1}"
                    chapter_start = written  # глава начинается со своей отбивки: главы идут встык, без «ничьих» кусков
                    prev_was_title = index > 0 and entries[index - 1].get("type") == "chapter_title"
                    if jingle is not None and not prev_was_title and (written - last_jingle_end >= int(sr * 8.0)):
                        out.write(jingle)
                        written += len(jingle)
                        last_jingle_end = written

                data = self._read_mono(e["filepath"]) * gains.get(e.get("voice", "?"), 1.0)
                dry_len = len(data)
                is_tele = bool(e.get("is_telepathy") or e.get("mind"))
                is_th = bool(e.get("is_thought") or is_tele)
                if is_th and getattr(config, "ENABLE_THOUGHT_EFFECT", True):
                    processed = self._apply_thought_effect(data, telepathy=is_tele)
                    main_part = processed[:dry_len]
                    new_tail = processed[dry_len:]
                else:
                    main_part = self._edge_fade(data)
                    new_tail = np.zeros(0, dtype=np.float32)

                if carry_tail.size > 0 and main_part.size > 0:
                    ov = min(len(carry_tail), len(main_part))
                    main_part = main_part.copy()
                    main_part[:ov] += carry_tail[:ov]
                    carry_tail = carry_tail[ov:]

                main_part = self._limit(main_part)
                out.write(np.clip(main_part, -1.0, 1.0))
                written += len(main_part)

                # Складываем остаток старого хвоста и хвост текущей реплики, накладываем в паузу
                if carry_tail.size > 0 and new_tail.size > 0:
                    tlen = max(len(carry_tail), len(new_tail))
                    tail_mix = np.zeros(tlen, dtype=np.float32)
                    tail_mix[: len(carry_tail)] += carry_tail
                    tail_mix[: len(new_tail)] += new_tail
                elif new_tail.size > 0:
                    tail_mix = new_tail
                else:
                    tail_mix = carry_tail

                nxt = entries[index + 1] if index + 1 < total else None
                pause = int(sr * self._pause_for_part(e, nxt) / 1000)
                pause_buf = np.zeros(pause, dtype=np.float32)
                if tail_mix.size > 0:
                    ov_p = min(len(tail_mix), pause)
                    if ov_p > 0:
                        pause_buf[:ov_p] += tail_mix[:ov_p]
                    carry_tail = tail_mix[ov_p:]
                else:
                    carry_tail = np.zeros(0, dtype=np.float32)

                if pause > 0:
                    out.write(np.clip(self._limit(pause_buf), -1.0, 1.0))
                    written += pause

                if nxt is None or nxt.get("type") == "chapter_title":
                    _flush_tail(out)

                if (index + 1) % step == 0 or index == total - 1:
                    print(f"  Собрано {index + 1}/{total} частей...", flush=True)
            _flush_tail(out)

        total_ms = written * 1000 // sr
        if total_ms > chapter_start * 1000 // sr:
            chapters.append({"title": current_title, "start_ms": chapter_start * 1000 // sr, "end_ms": total_ms})
        if not chapters:
            chapters.append({"title": book_title, "start_ms": 0, "end_ms": total_ms})
        chapters = self._merge_heading_only(chapters)
        if speed != 1.0:  # время глав и длительность в готовом файле, уже после смены темпа
            chapters = [dict(ch, start_ms=round(ch["start_ms"] / speed), end_ms=round(ch["end_ms"] / speed)) for ch in chapters]
            total_ms = round(total_ms / speed)
            chapters[-1]["end_ms"] = total_ms
            print(f"  Скорость чтения: {config.speed_label(speed)}", flush=True)

        with open(chapters_path, "w", encoding="utf-8") as f:
            json.dump({"title": book_title, "author": author, "duration_ms": total_ms, "chapters": chapters}, f, ensure_ascii=False, indent=1)

        duration_sec = total_ms / 1000
        print(f"  Длительность: {int(duration_sec // 3600)}:{int(duration_sec % 3600 // 60):02d}:{int(duration_sec % 60):02d}, глав: {len(chapters)}", flush=True)

        meta_file = f"{base_no_ext}.ffmetadata.txt"
        self._write_ffmetadata(meta_file, chapters, book_title, author)
        has_cover = bool(cover_image_path and os.path.exists(cover_image_path) and os.path.getsize(cover_image_path) > 100)
        results = {"mp3": None, "m4b": None, "chapters": chapters_path, "duration_sec": duration_sec}
        try:
            if export_format in ("mp3", "both"):
                print(f"  Экспорт MP3 ({self.mp3_bitrate}, моно): {mp3_path}", flush=True)
                if self._ffmpeg_export(wav_path, mp3_path, meta_file, cover_image_path if has_cover else None, "mp3", speed):
                    results["mp3"] = mp3_path
                    print(f"  [MP3 ГОТОВ] {os.path.getsize(mp3_path) / 1048576:.1f} МБ", flush=True)
            if export_format in ("m4b", "both"):
                print(f"  Формирование M4B с оглавлением ({len(chapters)} глав)...", flush=True)
                if self._ffmpeg_export(wav_path, m4b_path, meta_file, cover_image_path if has_cover else None, "m4b", speed):
                    results["m4b"] = m4b_path
                    print(f"  [M4B ГОТОВ] Аудиокнига M4B собрана: {m4b_path} ({os.path.getsize(m4b_path) / 1048576:.1f} МБ)", flush=True)
        finally:
            for tmp in (meta_file, wav_path):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        return results

    @staticmethod
    def _merge_heading_only(chapters: List[Dict], min_ms: int = 15000) -> List[Dict]:
        """Глава из одного заголовка («ЧАСТЬ ПЕРВАЯ» сразу перед «Глава первая») сливается со следующей."""
        merged: List[Dict] = []
        carry = None
        for ch in chapters:
            if carry:
                ch = {"title": f"{carry['title']}. {ch['title']}", "start_ms": carry["start_ms"], "end_ms": ch["end_ms"]}
                carry = None
            if ch["end_ms"] - ch["start_ms"] < min_ms and ch is not chapters[-1]:
                carry = ch
                continue
            merged.append(ch)
        if carry:
            merged.append(carry)
        return merged

    # ─── Экспорт ───────────────────────────────────────────────────────

    def _stretch(self, data: np.ndarray, tempo: float, tmp_base: str) -> np.ndarray:
        """Меняет темп звука в tempo раз без смены высоты (ffmpeg atempo). При сбое возвращает звук как был."""
        src, dst = f"{tmp_base}.stretch_in.wav", f"{tmp_base}.stretch_out.wav"
        try:
            sf.write(src, data, self.sample_rate, subtype="PCM_16")
            proc = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-af", f"atempo={tempo:.6f}", dst],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
            if proc.returncode == 0 and os.path.exists(dst):
                return self._read_mono(dst)
            print(f"  [ПРЕДУПРЕЖДЕНИЕ] не удалось поменять темп отбивки: {proc.stderr[-200:]}", flush=True)
            return data
        finally:
            for p in (src, dst):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def _ffmpeg_export(self, wav_path: str, out_path: str, meta_file: str, cover: Optional[str], kind: str,
                       speed: float = 1.0) -> bool:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", wav_path, "-i", meta_file]
        if cover:
            cmd += ["-i", cover]
        cmd += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
        if speed != 1.0:
            cmd += ["-af", f"atempo={speed:.4f}"]
        if cover:
            cmd += ["-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
        if kind == "mp3":
            cmd += ["-c:a", "libmp3lame", "-b:a", self.mp3_bitrate, "-ac", "1", "-id3v2_version", "3"]
        else:
            cmd += ["-c:a", "aac", "-b:a", self.m4b_bitrate, "-ac", "1", "-movflags", "+faststart", "-f", "mp4"]
        cmd.append(out_path)
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=3600)
        if proc.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) < 1000:
            print(f"  [ПРЕДУПРЕЖДЕНИЕ] ffmpeg не собрал {kind.upper()}: {proc.stderr[-400:]}", flush=True)
            return False
        return True

    def _write_ffmetadata(self, filepath: str, chapters: List[Dict], title: str, author: str):
        """Оглавление в формате FFMETADATA1 (спецсимволы экранируются по правилам ffmpeg)."""
        def esc(text: str) -> str:
            text = re.sub(r"\s+", " ", text).strip()[:120]
            return re.sub(r"([=;#\\])", r"\\\1", text)

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(";FFMETADATA1\n")
            f.write(f"title={esc(title)}\nartist={esc(author)}\nalbum={esc(title)}\ngenre=Audiobook\n\n")
            for ch in chapters:
                end_ms = ch["end_ms"] if ch["end_ms"] > ch["start_ms"] else ch["start_ms"] + 1000
                f.write(f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={ch['start_ms']}\nEND={end_ms}\ntitle={esc(ch['title'])}\n\n")
