import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from test_framework import extract_smart, ALIASES

paras = parse_txt("input/Сталь.txt")

# Let us run test_pass2 and print state at i=12
active_interlocutors = []
recent_speakers = []
char_genders = {"Отец Василий": "male", "Все четверо": "male"}
current_scene_subject = None

for i in range(13):
    p = paras[i]
    if p["type"] == "dialogue":
        print(f"Before seg {i}: recent={recent_speakers}, active={active_interlocutors}")
        final_spk = None
        hint = p.get("attribution_hint")
        if hint:
            spk, gen, _ = extract_smart(hint, is_leading=False)
            if spk:
                final_spk = ALIASES.get(spk, spk)
        if not final_spk:
            if len(active_interlocutors) >= 2:
                prev_spk = recent_speakers[0] if recent_speakers else None
                final_spk = active_interlocutors[0] if prev_spk == active_interlocutors[1] else active_interlocutors[1]
                print(f"  Alternation picked: {final_spk} because prev={prev_spk}, active={active_interlocutors}")
        final_spk = ALIASES.get(final_spk, final_spk)
        if final_spk not in active_interlocutors:
            active_interlocutors.append(final_spk)
            if len(active_interlocutors) > 2:
                active_interlocutors.pop(0)
        if final_spk in recent_speakers:
            recent_speakers.remove(final_spk)
        recent_speakers.insert(0, final_spk)
        print(f"Seg {i} assigned: {final_spk}")