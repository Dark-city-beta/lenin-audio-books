import json
from src.parser_txt import parse_txt
from src.role_assigner import assign_roles

blocks = parse_txt("input/Сталь.txt")
script = assign_roles(blocks)

dlgs = [x for x in script if x["type"] == "dialogue"]
print(f"Total dialogues in Сталь.txt: {len(dlgs)}")

# True literary speakers from Ostrovsky's novel:
expected = [
    ("Отец Василий", "Кто из вас перед праздником"),
    ("Отец Василий", "Вы садитесь"),
    ("Отец Василий", "Идите-ка сюда, голубчики"),
    ("Отец Василий", "Кто из вас, подлецов, курит"),
    ("Все четверо", "Мы не курим, батюшка"),
    ("Отец Василий", "Не курите, мерзавцы"),
    ("Отец Василий", "А ты что, как истукан"),
    ("Черноглазый", "У меня нет карманов"),
    ("Черноглазый", "А-а-а, нет карманов"),
    ("Павка", "Батюшка, а почему учитель"),
    ("Отец Василий", "Что ты сказал, мерзавец"),
    ("Заведующий Ефрем", "Пошлите сейчас же ко мне Корчагина"),
    ("Хозяин", "Сколько ему лет"),
    ("Мать", "Двенадцать"),
    ("Хозяин", "Что же, пусть останется"),
    ("Мать", "Что вы, что вы"),
    ("Хозяин", "Ну, пусть начинает"),
    ("Хозяин", "Зина, отведи мальчика"),
    ("Мать", "Ты уж, Павлушка"),
    ("Зина", "Вот, Фросенька, новый"),
    ("Зина", "Она здесь старшая"),
    ("Павка", "Хорошо"),
    ("Фрося", "Дело твое, милай"),
    ("Павка", "А что мне сейчас делать"),
    ("Женщины", "Ха-ха-ха"),
    ("Фрося", "Ха-ха"),
    ("Павка", "Что мне делать надо"),
    ("Мальчик", "Ты у тети спроси"),
    ("Судомойка", "Иди сюда, помогай"),
    ("Судомойка", "Чего ржете-то"),
    ("Судомойка", "бери один конец в зубы"),
]

mismatches = 0
for idx, (exp_spk, exp_snippet) in enumerate(expected):
    if idx >= len(dlgs):
        print(f"MISSING: #{idx} expected {exp_spk} ({exp_snippet})")
        mismatches += 1
        continue
    act = dlgs[idx]
    act_spk = act["speaker"]
    act_txt = act["text"]
    ok = (act_spk == exp_spk)
    status = "OK" if ok else "MISMATCH"
    if not ok:
        mismatches += 1
    print(f"[{status:8s}] #{idx:02d}: exp={exp_spk:17s} act={act_spk:17s} (g={act['gender']:6s}, v={act['voice']:10s}) : {act_txt[:55]}")

if mismatches == 0 and len(dlgs) == len(expected):
    print("\n>>> ALL 31 DIALOGUES IN СТАЛЬ.TXT MATCH EXPECTED 100% PERFECTLY! <<<")
else:
    print(f"\nTotal mismatches: {mismatches}")
