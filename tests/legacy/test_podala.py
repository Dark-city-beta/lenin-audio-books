import os
os.chdir("/home/dark/lenin_audio_books")
from src.role_assigner import extract_speaker_smart

h = "подала она Павке полотенце,"
print("h result:", extract_speaker_smart(h, is_leading=False))