import os
os.chdir("/home/dark/lenin_audio_books")
import pymorphy3, re

morph = pymorphy3.MorphAnalyzer()

BODY_PARTS = {
    "глаз", "глаза", "глазок", "рука", "руки", "нога", "ноги", "голова", "ухо", "уши",
    "лицо", "губы", "рот", "плечо", "плечи", "спина", "взгляд"
}
TITLES = {"отец", "отца", "дед", "деда", "дядя", "дяди", "заведующий", "заведующего", "пан", "пана"}

def extract_body_part_owner(clause: str):
    tokens = re.findall(r"[А-ЯЁа-яё-]+", clause)
    for i, w in enumerate(tokens):
        norm = morph.parse(w)[0].normal_form.lower()
        if norm in BODY_PARTS or w.lower() in BODY_PARTS:
            # Ищем после части тела одушевленное в gent
            for j in range(i + 1, min(i + 6, len(tokens))):
                cand = tokens[j]
                parses = morph.parse(cand)
                gent_anim = [p for p in parses if ("anim" in p.tag or "Name" in p.tag) and "gent" in p.tag]
                if gent_anim:
                    p = gent_anim[0]
                    c_norm = p.normal_form.capitalize()
                    gen = "female" if p.tag.gender == "femn" else "male"
                    if cand.lower() in TITLES and j + 1 < len(tokens):
                        nxt = tokens[j+1]
                        nxt_p = morph.parse(nxt)
                        nxt_gent = [p2 for p2 in nxt_p if (nxt[0].isupper() or "Name" in p2.tag) and "gent" in p2.tag]
                        if nxt_gent:
                            c_norm = f"{cand.capitalize()} {nxt_gent[0].normal_form.capitalize()}"
                    elif j > 0 and tokens[j-1].lower() in TITLES:
                        c_norm = f"{tokens[j-1].capitalize()} {c_norm}"
                    return c_norm, gen
    return None, None

s1 = "Глаза отца Василия буравили четырех мальчуганов."
s2 = "В открытое окно учительской высунулась голова заведующего школой Ефрема Васильевича, и густой бас его заставил Павку вздрогнуть."

print("s1 owner:", extract_body_part_owner(s1))
print("s2 owner:", extract_body_part_owner(s2))