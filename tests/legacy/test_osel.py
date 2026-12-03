import os
os.chdir("/home/dark/lenin_audio_books")
from src.role_assigner import extract_speaker_smart

text = "и сразу осел от визгливого крика отца Василия:"
spk, gen, addr = extract_speaker_smart(text, is_leading=True)
print(f"text: {text} -> spk={spk}, gen={gen}, addr={addr}")