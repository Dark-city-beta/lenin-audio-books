"""Сравнение сборщиков на синтетической длинной книге из готовых кусков кэша.
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)
venv/bin/python3 bench_assembly.py <часов> <new|old> [путь к старому assembler.py]"""
import glob, importlib.util, os, sys, time, random
import soundfile as sf
import config

hours = float(sys.argv[1]); kind = sys.argv[2]
cache = sorted(glob.glob(os.path.join(config.CACHE_DIR, "*.wav")))
random.seed(1)
voices = list(config.VOICE_CATALOG)[:8]
files, total, i = [], 0.0, 0
while total < hours * 3600:
    f = cache[i % len(cache)]
    d = sf.info(f).duration
    t = "chapter_title" if i % 150 == 0 else random.choice(["narrator", "dialogue"])
    files.append({"part_id": i + 1, "filepath": f, "type": t, "is_thought": i % 37 == 0, "voice": voices[i % len(voices)], "text": f"Глава {i // 150 + 1}"})
    total += d + 0.6; i += 1
print(f"{kind}: {len(files)} частей, ~{total/3600:.1f} ч", flush=True)

if kind == "old":
    spec = importlib.util.spec_from_file_location("old_assembler", sys.argv[3])
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    asm = mod.AudioAssembler()
else:
    from src.assembler import AudioAssembler
    asm = AudioAssembler()
out = os.path.join(config.OUTPUT_DIR, f"bench_{kind}_{hours}h")
t0 = time.time()
res = asm.assemble(files, out, export_format="both", book_title=f"bench {hours}h", author="bench")
dt = time.time() - t0
print(f"RESULT {kind} {hours}h: {dt:.0f} s; " + ", ".join(f"{k}={os.path.getsize(v)/1048576:.1f}MB" for k, v in res.items() if k in ("mp3", "m4b") and v), flush=True)
