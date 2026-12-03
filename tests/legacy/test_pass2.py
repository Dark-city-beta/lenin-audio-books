import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from test_framework import extract_smart, ALIASES

paras = parse_txt("input/Сталь.txt")

# Pass 1: Characters
char_genders = {
    "Отец Василий": "male",
    "Все четверо": "male",
    "Черноглазый": "male",
    "Павка": "male",
    "Хозяин": "male",
    "Мать": "female",
    "Зина": "female",
    "Женщины": "female",
    "Фрося": "female",
    "Мальчик": "male",
    "Судомойка": "female"
}

recent_speakers = []
active_interlocutors = []
current_scene_subject = None
current_scene_gender = None

for i, p in enumerate(paras):
    ptype = p.get("type", "paragraph")
    text = p.get("text", "").strip()
    
    if ptype == "chapter_title":
        recent_speakers = []
        active_interlocutors = []
        current_scene_subject = None
        current_scene_gender = None
        continue
        
    if ptype == "narrator":
        # Извлекаем действующее лицо сцены
        spk, gen, addr = extract_smart(text, is_leading=text.rstrip().endswith(":"))
        if spk and spk not in ("он", "она"):
            canon = ALIASES.get(spk, spk)
            if canon in char_genders:
                current_scene_subject = canon
                current_scene_gender = char_genders[canon]
                if canon not in active_interlocutors:
                    active_interlocutors = [canon]
        continue
        
    if ptype == "dialogue":
        hint = p.get("attribution_hint", "")
        final_spk = None
        gen = None
        
        # 1. Если предыдущий абзац был рассказчиком и кончался на ":"
        if i > 0 and paras[i-1]["type"] == "narrator" and paras[i-1]["text"].rstrip().endswith(":"):
            prev_spk, prev_gen, _ = extract_smart(paras[i-1]["text"], is_leading=True)
            if prev_spk and prev_spk not in ("он", "она"):
                final_spk = ALIASES.get(prev_spk, prev_spk)
                gen = prev_gen
            elif prev_spk in ("он", "она"):
                req_g = "female" if prev_spk == "она" else "male"
                final_spk = next((x for x in recent_speakers if char_genders.get(x) == req_g), current_scene_subject)
                gen = req_g
                
        # 2. Если есть hint и он не кончается на ":" (атрибутирует закончившуюся речь)
        if not final_spk and hint:
            spk, gen, _ = extract_smart(hint, is_leading=False)
            if spk and spk not in ("он", "она"):
                final_spk = ALIASES.get(spk, spk)
            elif spk in ("он", "она"):
                req_g = "female" if spk == "она" else "male"
                final_spk = next((x for x in recent_speakers if char_genders.get(x) == req_g), current_scene_subject)
                gen = req_g
                
        # 3. Чередование собеседников
        if not final_spk:
            if len(active_interlocutors) >= 2:
                prev_spk = recent_speakers[0] if recent_speakers else None
                final_spk = active_interlocutors[0] if prev_spk == active_interlocutors[1] else active_interlocutors[1]
            elif current_scene_subject:
                final_spk = current_scene_subject
                gen = current_scene_gender
            elif recent_speakers:
                final_spk = recent_speakers[0]
                
        final_spk = ALIASES.get(final_spk, final_spk or "Отец Василий")
        assigned_gender = char_genders.get(final_spk, gen or "male")
        
        if final_spk not in active_interlocutors:
            active_interlocutors.append(final_spk)
            if len(active_interlocutors) > 2:
                active_interlocutors.pop(0)
                
        if final_spk in recent_speakers:
            recent_speakers.remove(final_spk)
        recent_speakers.insert(0, final_spk)
        
        print(f"Seg {i:02d} [{final_spk:15s}] (g={assigned_gender:6s}): {text[:65]}")