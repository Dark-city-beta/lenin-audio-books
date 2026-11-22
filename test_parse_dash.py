import re

# Comprehensive speech verb regex
_SPEECH_VERB_RE = re.compile(
    r"\b("
    r"сказ(ал|ала|али|ано|ать|у|ешь|ет|ем|ете|ут)|"
    r"говор(ит|ят|ил|ила|или|ить)|"
    r"молв(ит|ят|ил|ила|или|ить)|"
    r"ответ(ил|ила|или|ить|ит|ят)|отвеч(ает|ают|ал|ала|али|ать)|"
    r"спрос(ил|ила|или|ить|ит|ят)|спрашив(ает|ают|ал|ала|али|ать)|"
    r"крикн(ул|ула|ули|уть)|крич(ит|ат|ал|ала|али|ать)|закрич(ал|ала|али)|"
    r"шепн(ул|ула|ули|уть)|шепч(ет|ут)|шепт(ал|ала|али|ать)|прошепт(ал|ала|али)|"
    r"воскликн(ул|ула|ули|уть)|восклиц(ает|ают|ал|ала|али|ать)|"
    r"проговор(ил|ила|или|ить|ит|ят)|"
    r"произнес(ти|ла|ло|ли|)|произнос(ит|ят|ил|ила|или)|"
    r"попрос(ил|ила|или|ить|ит|ят)|прос(ит|ят|ил|ила|или|ить)|"
    r"приказ(ал|ала|али|ать|ывает|ывают)|"
    r"добав(ил|ила|или|ить|ит|ят)|добавля(ет|ют|л|ла|ли|ть)|"
    r"замет(ил|ила|или|ить|ит|ят)|замеч(ает|ают|ал|ала|али|ать)|"
    r"встав(ил|ила|или|ить|ит|ят)|вставля(ет|ют|л|ла|ли|ть)|"
    r"возраз(ил|ила|или|ить|ит|ят)|возраж(ает|ают|ал|ала|али|ать)|"
    r"переб(ил|ила|или|ить)|перебив(ает|ают|ал|ала|али|ать)|"
    r"подтверд(ил|ила|или|ить|ит|ят)|"
    r"поясн(ил|ила|или|ить|ит|ят)|поясня(ет|ют|л|ла|ли|ть)|"
    r"удив(ился|илась|ились|иться)|удивля(ется|ются|лся|лась|лись)|"
    r"отозв(ался|алась|ались|аться)|отзыв(ается|аются|ался|алась|ались)|"
    r"проворч(ал|ала|али)|ворч(ит|ат|ал|ала|али)|"
    r"буркн(ул|ула|ули)|пробурч(ал|ала|али)|"
    r"подум(ал|ала|али)|дум(ает|ают|ал|ала|али)|"
    r"вскрич(ал|ала|али)|взмол(ился|илась|ились)|"
    r"зап(ел|ела|ели)|подал(а|о|и|)|обрат(ился|илась|ились)|"
    r"нач(ал|ала|али)|продолж(ал|ала|али)|объяв(ил|ила|или)"
    r")\b",
    re.IGNORECASE,
)

def _parse_dash_dialogue(text: str):
    clean_speech = re.sub(r"^[-—–]\s*", "", text).strip()
    raw_tokens = re.split(r"(?<=[.!?…,:])\s+[-—–]\s+", clean_speech)

    if len(raw_tokens) == 1:
        return [{"type": "dialogue", "text": "- " + raw_tokens[0].strip(), "attribution_hint": None}]

    chunks = []
    chunks.append((False, raw_tokens[0].strip()))

    for tok in raw_tokens[1:]:
        tok = tok.strip()
        if not tok:
            continue
        last_is_author, last_text = chunks[-1]

        if not last_is_author:
            if _SPEECH_VERB_RE.search(tok):
                chunks.append((True, tok))
            else:
                chunks[-1] = (False, f"{last_text} — {tok}")
        else:
            chunks.append((False, tok))

    segments = []
    for idx, (is_author, tok) in enumerate(chunks):
        if not is_author:
            hint = None
            if idx > 0 and chunks[idx - 1][0]:
                hint = chunks[idx - 1][1]
            elif idx + 1 < len(chunks) and chunks[idx + 1][0]:
                hint = chunks[idx + 1][1]
            segments.append({"type": "dialogue", "text": "- " + tok, "attribution_hint": hint})
        else:
            segments.append({"type": "narrator", "text": tok, "attribution_hint": None})

    return segments

# Test 1: Krylov Vaska
t1 = """Что вижу, кум! Ты всем в деревне насолил, -
Сказал тут Васька Волку. -
Какую ж ты себе защиту здесь сулил?
Нет, в наших мужичках не столько мало толку,
Чтоб на свою беду тебя спасли они.
И правы, — сам себя вини:
Что ты посеял — то и жни"""

res1 = _parse_dash_dialogue(t1)
print("=== Test 1: Krylov ===")
for r in res1:
    print(f"[{r['type']}] hint={r['attribution_hint']} : {r['text']}")

# Test 2: Ostrovsky
t2 = "Чего ржете-то? Вот бери-ка, - подала она полотенце, - бери один конец в зубы..."
res2 = _parse_dash_dialogue(t2)
print("\n=== Test 2: Ostrovsky ===")
for r in res2:
    print(f"[{r['type']}] hint={r['attribution_hint']} : {r['text']}")
