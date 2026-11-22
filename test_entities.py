import re, pymorphy3

morph = pymorphy3.MorphAnalyzer()
PREPS = {"из", "в", "во", "на", "к", "ко", "о", "об", "с", "со", "по", "от", "за", "над", "под", "при", "про", "через", "до", "без", "для"}
TITLES = {"отец", "дед", "дядя", "тетя", "тётя", "заведующий", "доктор", "пан", "господин"}

def extract_entities_from_sentence(text: str):
    tokens = re.findall(r"[А-ЯЁа-яё-]+", text)
    entities = []
    i = 0
    while i < len(tokens):
        w = tokens[i]
        if w.lower() in PREPS or len(w) < 3:
            i += 1
            continue
        parses = morph.parse(w)
        if parses[0].tag.POS in ("PREP", "CONJ", "PRCL"):
            i += 1
            continue
            
        anim_parses = [p for p in parses if ("anim" in p.tag or "Name" in p.tag or "Surn" in p.tag)]
        # Diminutives
        if w[0].isupper() and w.lower().endswith(("ка", "ке", "ку", "кой", "ки")):
            anim_parses = parses
            
        if anim_parses:
            p = anim_parses[0]
            norm = p.normal_form.capitalize()
            gen = "female" if p.tag.gender == "femn" else "male"
            if norm.endswith(("а", "я")) and norm not in ("Павка", "Сашка", "Мишка", "Ванька", "Петька", "Сережка", "Гришка"):
                gen = "female"
            if norm in ("Павка", "Сашка", "Мишка", "Ванька", "Петька", "Сережка", "Гришка"):
                gen = "male"
                
            # Check title before
            if i > 0 and tokens[i-1].lower() in TITLES:
                t_norm = morph.parse(tokens[i-1])[0].normal_form.capitalize()
                norm = f"{t_norm} {norm}"
            # Check title itself + next name
            elif norm.lower() in TITLES and i + 1 < len(tokens) and tokens[i+1][0].isupper():
                next_norm = morph.parse(tokens[i+1])[0].normal_form.capitalize()
                norm = f"{norm} {next_norm}"
                i += 1
                
            entities.append((norm, gen))
        i += 1
    return entities

s = "В открытое окно учительской высунулась голова заведующего школой Ефрема Васильевича, и густой бас его заставил Павку вздрогнуть."
print("Entities:", extract_entities_from_sentence(s))