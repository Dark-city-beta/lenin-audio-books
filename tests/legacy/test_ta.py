import os
os.chdir("/home/dark/lenin_audio_books")
from src.role_assigner import extract_speaker_smart

s2 = "Та, вытирая пот со лба, глядела на него сверху вниз, как бы оценивая его достоинства, и, подвертывая сползавший с локтя рукав, сказала удивительно приятным, грудным голосом:"
print(extract_speaker_smart(s2, is_leading=True))