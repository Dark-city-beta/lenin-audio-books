import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
import pymorphy3, re

morph = pymorphy3.MorphAnalyzer()
from test_framework import SPEECH_VERBS, DIR_PREPS, SOUND_NOUNS, NOISE_WORDS, TITLES, TITLE_CANONICAL, MALE_DIMINUTIVES, ALIASES
from test_owner import extract_owner_or_sound

NOISE_WORDS.update({"маленькие", "мелкие", "боков", "боковой", "голов", "головок", "первая", "вторая", "третья", "большой", "малый"})

# Let us test extract_subject with plural adjective blocked
def test_adjf(w):
    p = morph.parse(w)[0]
    if "Plur" in p.tag:
        return "BLOCKED (Plur)"
    return "OK"

print("маленькие:", test_adjf("маленькие"))
print("Черноглазый:", test_adjf("Черноглазый"))