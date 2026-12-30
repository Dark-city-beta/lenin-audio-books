"""Проверка v0.9.15: Вариант A (мысли), Вариант B (телепатия +...+), overlap-add хвоста и чистый fx_psy3b."""
import os
import sys
import tempfile
import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from src.assembler import AudioAssembler
from src import voice_fx
from src.tts_engine import TTSEngine
from src.parser_txt import segment_paragraph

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


print("=== 1. Вариант A (мысль) и Вариант B (телепатия): сохранение баса и длина хвоста ===")
asm = AudioAssembler()
sr = asm.sample_rate
t = np.arange(int(sr * 1.2), dtype=np.float32) / sr
# Смесь баса Магнуса (110 Гц), середины (800 Гц) и верха (7500 Гц)
sig = (0.35 * np.sin(2 * np.pi * 110 * t)
       + 0.25 * np.sin(2 * np.pi * 800 * t)
       + 0.15 * np.sin(2 * np.pi * 7500 * t)).astype(np.float32)

out_a = asm._apply_thought_effect(sig, telepathy=False)
out_b = asm._apply_thought_effect(sig, telepathy=True)

check("Вариант A добавляет хвост ~0.85 с", len(out_a) == len(sig) + int(sr * 0.85), f"len={len(out_a)}")
check("Вариант B добавляет хвост ~1.25 с", len(out_b) == len(sig) + int(sr * 1.25), f"len={len(out_b)}")
check("Вариант A и B отличаются по сигналу", float(np.max(np.abs(out_a[:len(sig)] - out_b[:len(sig)]))) > 0.02)

# Проверка сохранения баса 110 Гц (раньше bandpass 220 Гц убивал его в >4 раза!)
def band_energy(x, f_lo, f_hi):
    spec = np.abs(np.fft.rfft(x[:len(sig)]))
    freqs = np.fft.rfftfreq(len(sig), 1.0 / sr)
    m = (freqs >= f_lo) & (freqs <= f_hi)
    return float(np.sqrt(np.mean(spec[m] ** 2)))

e_dry_bass = band_energy(sig, 95, 125)
e_a_bass = band_energy(out_a, 95, 125)
e_b_bass = band_energy(out_b, 95, 125)
check("Вариант A сохраняет бас 110 Гц (>70% от сухого)", e_a_bass / e_dry_bass > 0.70, f"ratio={e_a_bass/e_dry_bass:.3f}")
check("Вариант B сохраняет бас 110 Гц (>70% от сухого)", e_b_bass / e_dry_bass > 0.70, f"ratio={e_b_bass/e_dry_bass:.3f}")

# Хвост реверба реально слышим после конца фразы и плавно затухает к нулю в конце
tail_a_start = float(np.sqrt(np.mean(out_a[len(sig):len(sig) + int(sr * 0.20)] ** 2)))
tail_a_end = float(np.max(np.abs(out_a[-int(sr * 0.01):])))
tail_b_start = float(np.sqrt(np.mean(out_b[len(sig):len(sig) + int(sr * 0.25)] ** 2)))
tail_b_end = float(np.max(np.abs(out_b[-int(sr * 0.01):])))
check("Вариант A: хвост звучит в начале и затухает в конце", tail_a_start > 0.005 and tail_a_end < 0.005,
      f"start={tail_a_start:.4f}, end={tail_a_end:.4f}")
check("Вариант B: хвост звучит в начале и затухает в конце", tail_b_start > 0.008 and tail_b_end < 0.005,
      f"start={tail_b_start:.4f}, end={tail_b_end:.4f}")

print("=== 2. Overlap-add хвоста в паузу при сборке AudioAssembler ===")
with tempfile.TemporaryDirectory() as td:
    p1 = os.path.join(td, "p1.wav")
    p2 = os.path.join(td, "p2.wav")
    p3 = os.path.join(td, "p3.wav")
    sf.write(p1, sig, sr)
    sf.write(p2, np.zeros(int(sr * 0.5), dtype=np.float32), sr)
    sf.write(p3, sig * 0.5, sr)
    entries = [
        {"part_id": 1, "filepath": p1, "voice": "v1", "type": "dialogue", "is_thought": True, "is_telepathy": True, "mind": True, "text": "+Тест телепатии+"},
        {"part_id": 2, "filepath": p2, "voice": "v1", "type": "narrator", "is_thought": False, "is_telepathy": False, "text": "Тишина."},
        {"part_id": 3, "filepath": p3, "voice": "v1", "type": "chapter_title", "is_thought": False, "is_telepathy": False, "text": "Глава 2"},
    ]
    # Перехватим промежуточный wav до удаления, вызвав _ffmpeg_export=False-заглушку
    captured = {}
    orig_exp = asm._ffmpeg_export
    def fake_exp(wav_path, *args, **kwargs):
        captured["wav"], captured["sr"] = sf.read(wav_path, dtype="float32")
        return False
    asm._ffmpeg_export = fake_exp
    try:
        asm.assemble(entries, os.path.join(td, "out.mp3"), book_title="Test", author="Test",
                     export_format="mp3")
    finally:
        asm._ffmpeg_export = orig_exp

    wav = captured.get("wav")
    check("Сборка создала WAV", wav is not None and len(wav) > len(sig) + int(sr * 0.5))
    if wav is not None:
        # Сразу после конца 1-й реплики (в паузе) должен звучать хвост телепатии (не нули!)
        pause_slice = wav[len(sig) + int(sr * 0.05): len(sig) + int(sr * 0.35)]
        pause_rms = float(np.sqrt(np.mean(pause_slice ** 2)))
        check("Хвост телепатии звучит в паузе после реплики", pause_rms > 0.004, f"pause_rms={pause_rms:.5f}")
        # И нет клиппинга
        check("Нет клиппинга при overlap-add", float(np.max(np.abs(wav))) <= 1.0)

print("=== 3. Шай-Тан fx_psy3b (0.16 + LP 3200) и версионирование кэша ===")
out_psy = voice_fx.apply(sig, "psy3b", sr)
check("fx_psy3b вернул float32 без клиппинга", out_psy.dtype == np.float32 and float(np.max(np.abs(out_psy))) <= 0.96)
check("FX_CACHE_VERSIONS обновил psy3b", voice_fx.FX_CACHE_VERSIONS.get("psy3b") == "v3")
check("TTSEngine._fx_cache_tag('psy3b') == 'psy3b:v3'", TTSEngine._fx_cache_tag("psy3b") == "psy3b:v3")
check("TTSEngine._fx_cache_tag('vox') == 'vox'", TTSEngine._fx_cache_tag("vox") == "vox")

print("=== 4. Парсер +...+ помечает mind=True ===")
segs, _ = segment_paragraph("+Слушай меня, Ариман.+")
check("Телепатия +...+ помечена mind=True", bool(segs) and segs[0].get("mind") is True)
segs2, _ = segment_paragraph("«Странно», \u2014 подумал он.")
check("Обычная мысль не помечена mind=True", bool(segs2) and not segs2[0].get("mind"))

print(f"\nИТОГ: {passed} OK, {failed} FAIL")
sys.exit(1 if failed else 0)
