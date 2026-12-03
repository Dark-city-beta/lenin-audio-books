import os
os.chdir("/home/dark/lenin_audio_books")
import pymorphy3

morph = pymorphy3.MorphAnalyzer()

# Test numerals with nomn
num1 = "четверо"
num2 = "четырех"

def is_valid_coll_num(w):
    for p in morph.parse(w):
        if p.tag.POS == "NUMR" and "Coll" in p.tag and "nomn" in p.tag:
            return True
    return False

print("четверо nomn:", is_valid_coll_num(num1))
print("четырех nomn:", is_valid_coll_num(num2))