"""Сравнение разметки эвристики и Qwen: venv/bin/python3 check_llm.py input/книга.txt [макс. строк вывода]"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import copy, io, contextlib, sys, time
from collections import Counter
import main
from src.parser_txt import parse_txt
from src.parser_fb2 import parse_fb2
from src.role_assigner import assign_roles
from src.llm_dialog_tagger import refine_dialogues, suggest_stresses

if len(sys.argv) < 2:
    sys.exit("Укажи книгу: venv/bin/python3 tests/check_llm.py input/книга.txt [макс. строк вывода]")
path = sys.argv[1]
show = int(sys.argv[2]) if len(sys.argv) > 2 else 40
paras = parse_fb2(path) if path.endswith(".fb2") else parse_txt(path)
aliases = main.load_book_aliases(path)
with contextlib.redirect_stdout(io.StringIO()):
    heur = assign_roles(paras, narrator_voice="eugene", aliases=aliases)
llm_in = copy.deepcopy(heur)
t = time.time()
llm, roster = refine_dialogues(llm_in, mode="hybrid", book_aliases=aliases)
print(f"\nLLM time: {time.time() - t:.0f} s")
h = Counter(e["speaker"] for e in heur if e["type"] == "dialogue")
l = Counter(e["speaker"] for e in llm if e["type"] == "dialogue")
print("HEURISTIC speakers:", h.most_common(20))
print("LLM speakers:      ", l.most_common(20))
print("moved to narrator:", sum(1 for a, b in zip(heur, llm) if a["type"] == "dialogue" and b["type"] == "narrator"))
n = 0
for a, b in zip(heur, llm):
    if a["type"] == "dialogue" and n < show:
        mark = "=" if a["speaker"] == b["speaker"] else "≠"
        print(f" {mark} {a['part_id']:4d} эвр: {a['speaker'][:16]:16s} LLM: {b['speaker'][:16]:16s} | {a['text'][:70]}")
        n += 1
if roster:
    t = time.time()
    st = suggest_stresses(list(roster.keys())[:40])
    print(f"\nstresses ({time.time() - t:.0f} s):", st)
