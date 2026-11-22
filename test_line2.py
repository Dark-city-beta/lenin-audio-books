import re
from src.parser_txt import _is_inline_dialogue, _SPEECH_VERB_RE

before = "—"
quoted = "«Проси скорей Степана; Мужик предобрый он»"
after = ", — Кот-Васька говорит."

print("Current _is_inline_dialogue:", _is_inline_dialogue(before, quoted, after))
print("Does _SPEECH_VERB_RE find 'говорит'?", bool(_SPEECH_VERB_RE.search(after)))
