import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
import pymorphy3, re

morph = pymorphy3.MorphAnalyzer()

# Let us verify the entire pipeline on Сталь.txt
from test_framework import SPEECH_VERBS, DIR_PREPS, SOUND_NOUNS, NOISE_WORDS, TITLES, TITLE_CANONICAL, MALE_DIMINUTIVES, ALIASES

BODY_PARTS = {
    "глаз", "глаза", "глазок", "рука", "руки", "нога", "ноги", "голова", "ухо", "уши",
    "лицо", "губы", "рот", "плечо", "плечи", "спина", "взгляд"
}

NOISE_WORDS.update(BODY_PARTS)

def extract_owner_or_sound(clause: str):
    tokens = re.findall(r"[А-ЯЁа-яё-]+", clause)
    # 1. Body part owner
    for i, w in enumerate(tokens):
        w_norm = morph.parse(w)[0].normal_form.lower()
        if w_norm in BODY_PARTS or w.lower() in BODY_PARTS or w.lower() in SOUND_NOUNS:
            for j in range(i + 1, min(i + 7, len(tokens))):
                cand = tokens[j]
                if cand.lower() in {"в", "во", "на", "из", "изо", "к", "ко", "от", "с", "со", "по", "у", "за"}:
                    continue
                parses = morph.parse(cand)
                if parses[0].tag.POS in ("PREP", "CONJ", "PRCL"):
                    continue
                gent_parses = [p for p in parses if ("anim" in p.tag or "Name" in p.tag) and "gent" in p.tag]
                if gent_parses:
                    best = gent_parses[0]
                    norm = best.normal_form.capitalize()
                    gen = "female" if best.tag.gender == "femn" else "male"
                    if cand.lower() in TITLES and j + 1 < len(tokens):
                        nxt = tokens[j+1]
                        nxt_p = morph.parse(nxt)
                        nxt_gent = [p2 for p2 in nxt_p if (nxt[0].isupper() or "Name" in p2.tag) and "gent" in p2.tag]
                        if nxt_gent:
                            t_title = TITLE_CANONICAL.get(cand.lower(), cand.capitalize())
                            norm = f"{t_title} {nxt_gent[0].normal_form.capitalize()}"
                    elif j > 0 and tokens[j-1].lower() in TITLES:
                        t_title = TITLE_CANONICAL.get(tokens[j-1].lower(), tokens[j-1].capitalize())
                        norm = f"{t_title} {norm}"
                    return norm, gen
    return None, None

print("Loaded extract_owner_or_sound")