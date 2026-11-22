from src.parser_txt import parse_txt
from src.role_assigner import RoleAssigner

blocks = parse_txt("input/Волк и кот.txt")
assigner = RoleAssigner()

# Run pass 1 (detect entities)
assigner._pass1_collect_entities(blocks)
print("Detected characters in pass 1:")
for k, v in assigner.known_characters.items():
    print(f"  {k} -> {v.gender} (aliases: {v.aliases})")

# Trace block 3 and 4
b3 = blocks[3]
b4 = blocks[4]
print("\nBlock 3 (narrator before speech):")
print("  Text:", repr(b3["text"]))
subj = assigner._extract_subject_from_narration(b3["text"])
print("  Extracted subject from b3:", subj)

print("\nBlock 4 (speech):")
print("  Text:", repr(b4["text"]))
print("  Hint:", repr(b4.get("attribution_hint")))
sp, addr = assigner._resolve_speaker(b4, prev_dialogue_speaker=None)
print("  Resolved speaker:", sp, "addressee:", addr)
