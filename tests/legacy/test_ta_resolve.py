import os
os.chdir("/home/dark/lenin_audio_books")
import pymorphy3, re

morph = pymorphy3.MorphAnalyzer()

text = "тихо ответил Павка и вопросительно взглянул на стоявшую перед ним Фросю. Та, вытирая пот со лба, глядела на него сверху вниз, как бы оценивая его достоинства, и, подвертывая сползавший с локтя рукав, сказала удивительно приятным, грудным голосом:"
sentences = re.split(r"(?<=[.!?])\s+", text.strip())

s1 = sentences[0]
s2 = sentences[1]

print("S1:", s1)
print("S2:", s2)

# Find female in s1
females = []
for w in re.findall(r"[А-ЯЁа-яё-]+", s1):
    for p in morph.parse(w):
        if ("anim" in p.tag or "Name" in p.tag) and p.tag.gender == "femn":
            females.append(p.normal_form.capitalize())
            break
print("Females in s1:", females)

# Check s2 subject: starts with "Та"
if s2.startswith("Та"):
    resolved = females[-1] if females else "Та"
    print("Resolved subject for s2:", resolved)