import sys, os
sys.path.insert(0, os.getcwd())
from src.role_assigner import assign_voices_to_script
s = [
    {'part_id': 1, 'speaker': 'Рассказчик', 'text': 'Жили-были.', 'voice': 'dmitry', 'type': 'narrator'},
    {'part_id': 2, 'speaker': 'Иван', 'text': 'Привет.', 'voice': '', 'type': 'dialogue'},
    {'part_id': 3, 'speaker': 'Петр', 'text': 'Привет.', 'voice': '', 'type': 'dialogue'},
    {'part_id': 4, 'speaker': 'Марья', 'text': 'Привет.', 'voice': '', 'type': 'dialogue'},
]
res = assign_voices_to_script(s, narrator_voice='dmitry')
print('--- RESULT ---')
for x in res:
    print(x['speaker'], '->', x['voice'])
