from src.llm_dialog_tagger import refine_dialogues, find_available_model

print("Selected model:", find_available_model())

test_script = [
    {"part_id": 1, "type": "narrator", "speaker": "Рассказчик", "text": "Волк запыхался и подбежал к Ваське."},
    {"part_id": 2, "type": "dialogue", "speaker": "Неизвестный", "text": "— Вася, спрячь меня скорее, за мной охотники гонятся!"},
]

refined = refine_dialogues(test_script, mode="hybrid")
print("Refined result:")
for r in refined:
    print(f"  [{r.get('speaker')}]: {r.get('text')}")
print("HYBRID LLM INFERENCE SUCCESSFUL!")
