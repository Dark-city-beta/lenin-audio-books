import json

with open('/home/dark/lenin_audio_books/output/script.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

segments = data if isinstance(data, list) else data.get('segments', [])

for i, s in enumerate(segments):
    stype = s.get('type', '')
    spk = str(s.get('speaker', ''))
    text = s.get('text', '').replace('\n', ' ')
    hint = str(s.get('attribution_hint', ''))
    voice = str(s.get('voice', ''))
    gender = str(s.get('gender', ''))
    if stype == 'dialogue':
        print(f"{i:02d} [{stype.upper():8s}] [{spk:15s}] (voice={voice:7s}, g={gender:6s}): {text[:65]}")