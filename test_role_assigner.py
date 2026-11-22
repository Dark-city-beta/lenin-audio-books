from src.parser_txt import parse_txt
from src.role_assigner import assign_roles, save_script

paragraphs = parse_txt("test_samples/test_dialogue.txt")
script = assign_roles(paragraphs)
save_script(script, "output/script.json")

for entry in script:
    speaker = entry["speaker"]
    voice = entry["voice"]
    text_preview = entry["text"][:60]
    print(f"[{entry['type']:15s}] {speaker:12s} ({voice:8s}) | {text_preview}")
