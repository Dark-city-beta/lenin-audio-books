import os
os.chdir("/home/dark/lenin_audio_books")
from src.parser_txt import parse_txt
from test_framework import extract_smart, ALIASES

# Let's see what happens at para 11
txt11 = "Лицо попа побагровело."
print("txt11:", extract_smart(txt11, is_leading=False))