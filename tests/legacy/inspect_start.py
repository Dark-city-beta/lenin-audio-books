import json

with open('/home/dark/lenin_audio_books/output/script.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

segments = data if isinstance(data, list) else data.get('segments', [])

for i in range(min(6, len(segments))):
    s = segments[i]
    stype = s.get('type', '')
    spk = s.get('speaker', '')
    text = s.get('text', '').replace('\n', ' ')
    hint = s.get('attribution_hint', '')
    voice = s.get('voice', '')
    gender = s.get('gender', '')
    print(f"{i:02d} [{stype.upper():8s}] [{spk:15s}] (voice={voice}, g={gender}): {text[:70]} | HINT: {hint}")