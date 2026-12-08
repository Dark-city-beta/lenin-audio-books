"""
Омографы (замок/замок, стены, руки, поняла): второе мнение об ударении для озвучки ESpeech.

Silero (silero-stress) и RUAccent (turbo3.1, на его разметке учили ESpeech) ошибаются в омографах
по-разному. Ручной эталон 08.12.2026: 5 книг разных жанров, 1100 омографов в контексте.
  - модели согласны в 85% случаев и тогда правы в 98,7%;
  - там, где разошлись, Silero прав в 46% случаев, RUAccent в 54%;
  - Silero сильнее в глаголах прошедшего времени (поняла, собрались, начался),
    RUAccent в падежах существительных (глаза, стены, плоти, крови) и в «задал, подал, отдал».
Правило choose() по части речи (pymorphy3) выбирает верно примерно в 4 спорных случаях из 5.

Как работает: для каждой реплики берём разметку Silero (тот же accentor, что потом озвучивает)
и разметку RUAccent с ноутбука (POST /accent). Где RUAccent видит омограф и модели ставят ударение
по-разному, правило решает, кто прав. Если прав RUAccent, его «+» ставится прямо в текст реплики
(ручные «+» Silero уважает). Слова, где «+» уже стоит (словари, все/всё), не трогаются.
Решения кэшируются по тексту реплики; без ноутбука шаг пропускается, озвучка идёт как раньше.
"""
import hashlib
import json
import os
import re
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

VERSION = "1"  # часть ключа кэша: сменить, если поменялось правило
TOK = re.compile(r"[А-Яа-яЁё+]+")
VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")

# Слова, где на эталоне чаще прав Silero, хотя по части речи выходит RUAccent: RUAccent любит родительный
# падеж единственного числа (рук+и, ног+и), а в прозе чаще множественное (р+уки, н+оги).
_SILERO_WORDS = {"руки", "ноги", "ногу", "одновременно", "самому"}

_morph = None


def _morph_analyzer():
    global _morph
    if _morph is None:
        import pymorphy3
        _morph = pymorphy3.MorphAnalyzer()
    return _morph


def choose(word: str, silero: str, rua: str) -> str:
    """Кто прав в спорном омографе: "S" (Silero) или "R" (RUAccent).
    Глаголы прошедшего времени: Silero (поняла, собрались, начался), кроме мужского рода без -ся
    (з+адал, п+одал, +отдал: тут прав RUAccent). Инфинитив: Silero. Остальное (существительные в падежах,
    прилагательные, наречия, глаголы настоящего и будущего времени): RUAccent."""
    low = word.replace("+", "").lower().replace("ё", "е")
    if low in _SILERO_WORDS:
        return "S"
    p = _morph_analyzer().parse(low)[0]
    if p.tag.POS == "INFN":
        return "S"
    if p.tag.POS == "VERB" and "past" in p.tag:
        if "masc" in p.tag and not low.endswith(("ся", "сь")):
            return "R"
        return "S"
    return "R"


def stress_index(tok: str) -> Optional[int]:
    """Номер ударной гласной (с нуля) в слове с «+»; без «+» ударной считается ё; иначе None."""
    vowels = 0
    for i, ch in enumerate(tok):
        if ch == "+":
            return vowels if i + 1 < len(tok) and tok[i + 1] in VOWELS else None
        if ch in VOWELS:
            vowels += 1
    plain = [ch for ch in tok if ch in VOWELS]
    for k, ch in enumerate(plain):
        if ch in "ёЁ":
            return k
    return None


def put_stress(word: str, idx: int, model_tok: str) -> str:
    """«+» перед гласной номер idx; если в разметке модели там ё, а в тексте е, пишем ё (регистр сохраняем)."""
    mv = [ch for ch in model_tok.replace("+", "") if ch in VOWELS]
    out, vi = [], 0
    for ch in word:
        if ch in VOWELS:
            if vi == idx:
                out.append("+")
                if ch in "еЕ" and vi < len(mv) and mv[vi] in "ёЁ":
                    ch = "ё" if ch == "е" else "Ё"
            vi += 1
        out.append(ch)
    return "".join(out)


# Первая часть составных цветов: «тёмно-синий», «чёрно-белый». Обе модели читают её как наречие
# (темн+о, черн+о), а нужно т+ёмно-, ч+ёрно-, св+етло-.
_COMPOUND = {"темно": "т+ёмно", "тёмно": "т+ёмно", "черно": "ч+ёрно", "чёрно": "ч+ёрно", "светло": "св+етло"}
_COMPOUND_RE = re.compile(r"(?<![А-Яа-яЁё+])(" + "|".join(_COMPOUND) + r")(?=-[А-Яа-яЁё])", re.IGNORECASE)


def mark_compounds(text: str) -> str:
    def sub(m):
        src, dst = m.group(1), _COMPOUND[m.group(1).lower()]
        return dst[:1].upper() + dst[1:] if src[:1].isupper() else dst
    return _COMPOUND_RE.sub(sub, text)


# Слова, где ударение решает смысл или падеж и обе модели ошибаются: RUAccent в длинной фразе ставит
# «з+амок на двери» (крепость вместо запора), «горячие губ+ы»; Silero тоже не надёжен («под з+амком»).
# У каждого варианта подсказки: основы слов рядом (в том же предложении, иначе не дальше _NEAR_OTHER слов
# в соседнем), целые слова рядом и слова прямо перед формой («под замком»). Берётся ближайшая подсказка;
# нет подсказки: default, а без него решают модели, как обычно.
_LOCK = (("двер", "ключ", "запер", "отпер", "запира", "отпира", "висяч", "навесн", "амбар", "сундук", "калитк",
          "засов", "щеколд", "скважин", "взлом", "сейф", "чемодан", "ларц", "ларец", "шкатулк", "решетк", "крышк",
          "дужк", "кодов", "отмычк", "щелк", "щелч", "люк", "шлем", "магнитн"),
         {"вор", "вора", "вору", "вором", "воры", "воров", "ворам"}, {"под"})
_CASTLE = (("крепост", "башн", "корол", "рыцар", "герцог", "барон", "феодал", "донжон", "бастион", "руин",
            "цитадел", "дворц", "дворец", "стен", "подъемн", "владен"), set(), set())
_ZAMOK = {"замок": "ок", "замка": "ка", "замку": "ку", "замком": "ком", "замке": "ке", "замки": "ки",
          "замков": "ков", "замкам": "кам", "замками": "ками", "замках": "ках"}
_GEN_PREV = {"у", "от", "до", "из", "с", "со", "без", "для", "около", "возле", "кроме", "верхней", "нижней", "заячьей",
             "угол", "уголок", "уголком", "уголке", "угла", "край", "краем", "краю", "кончик", "кончиком"}
_CTX = {w: ([("зам+ок" if w == "замок" else "замк+" + e[1:],) + _LOCK, ("з+а" + w[2:],) + _CASTLE], None)
        for w, e in _ZAMOK.items()}
_CTX["губы"] = ([("губ+ы", (), set(), _GEN_PREV)], "г+убы")
_NEAR_OTHER = 10
_SENT_END = re.compile(r"[.!?…]")


def _norm(w: str) -> str:
    return w.replace("+", "").lower().replace("ё", "е")


# ─── Правила по грамматике (эталон ударений 09.12.2026: /mnt/city17/lenin_stress_gold, 1049 мест) ───
# Каждое правило закрывает класс ошибок, где обе модели или голосование ошибаются, а грамматика решает однозначно.
#
# A. Существительные женского рода на -ь: ударное окончание -и́ только в местном падеже после «в/во/на»
#    (в печи́, на цепи́, в тени́, в сети́); в остальных падежах и во множественном числе ударение на основе
#    (к две́ри, пролом пе́чи, звеньями старой це́пи, захлопнула две́ри). Между предлогом и словом могут стоять
#    согласованные слова женского рода и «его/её/их» (в старой печи́, в его крови́). Особый случай: «в свя́зи с».
#    Проверено на всех книгах (09.12.2026): без «в/на» правило почти всегда право, а Silero часто ставит
#    «к двери́, у двери́, лужа крови́». После «в/на» у слов с частым множественным числом бывает винительный падеж
#    (закованные в це́пи, вглядывалась в те́ни, лезет в ще́ли, игра в ко́сти): у них местный падеж ставится
#    только при прилагательном (в прохладной тени́), при глаголах «заковать, вглядываться…» ударение на основе,
#    в остальных случаях решают модели.
_LOC_NOUNS = ("дверь", "печь", "цепь", "сеть", "связь", "кость", "кровь", "тень", "степь", "ночь", "пыль", "грязь",
              "глушь", "ось", "горсть", "медь", "честь", "шерсть", "щель", "грудь")
_LOC_PREP = {"в", "во", "на"}
_LOC_PREP_OF = {"тени": {"в", "во"}}  # «на те́ни» почти всегда винительный: указал на тени
_LOC_PLURAL = {"двери", "цепи", "тени", "кости", "сети", "щели"}  # множественное число частое
_LOC_NO_STEM = {"груди"}  # «к гру́ди» и «к груди́» верны оба: без «в/на» решают модели
_ACC_CUES = ("закова", "заковыв", "скова", "сковыв", "превра", "превращ", "вгляд", "взгляд", "всматр", "смотр",
             "посмотр", "указ", "лез", "залез", "игра", "игры", "вцеп", "въел", "въед", "похож", "уставил", "попа",
             "угоди", "запута")
_POSS = {"его", "ее", "их"}


def _stem_end(noun: str) -> Tuple[str, str]:
    stem = noun[:-1]
    k = max(i for i, ch in enumerate(stem) if ch in VOWELS)
    return stem[:k] + "+" + stem[k:] + "и", stem + "+и"


_LOC = {n[:-1] + "и": _stem_end(n) for n in _LOC_NOUNS}

# B. Устойчивые сочетания с предлогом: из ви́ду, в виду́, из ле́су, за ду́шу, у воро́т (ворота, а не во́рот).
_PREP_ANY = {"в", "во", "на", "за", "про", "через", "под", "над", "сквозь", "о", "об", "по"}
_GEN_PREP = {"у", "до", "из", "от", "возле", "около", "близ", "вдоль", "против", "напротив", "посреди", "мимо",
             "без", "для", "из-за", "вблизи", "вокруг", "внутри", "сквозь"}
_PHRASE = {
    "виду": [({"из"}, "в+иду"), ({"в", "на"}, "вид+у")],
    "лесу": [({"из"}, "л+есу")],
    "душу": [(_PREP_ANY | {"мою", "твою", "свою", "нашу", "вашу", "эту", "ту", "всю", "чью", "одну"}, "д+ушу")],
    "ворот": [(_GEN_PREP - {"сквозь"}, "вор+от")],
}

# D. Слова, где второй вариант RUAccent в книгах почти не встречается (хи́тро, кле́тей, сво́ему, пи́сать).
_ALWAYS = {"хитро": "хитр+о", "клетей": "клет+ей", "своему": "своем+у",
           "писать": "пис+ать", "писал": "пис+ал", "писала": "пис+ала", "писали": "пис+али"}
_ALWAYS_CASED = {"Чека": "Чек+а"}  # ЧК; со строчной это чека́ гранаты или че́ка (от «чек»): решают модели
_COMPARE_PREV = {"еще", "все", "гораздо", "намного", "чуть", "куда", "значительно"}  # «ещё сине́е»

_RULE_WORDS = set(_LOC) | set(_PHRASE) | set(_ALWAYS) | {_norm(w) for w in _ALWAYS_CASED} | {"синее"}


def _adj_fem_sg(w: str, cases: Tuple[str, ...]) -> bool:
    """Согласованное слово женского рода единственного числа в одном из падежей (старой, своей, этой)."""
    if not w.endswith(("ой", "ей")) or len(w) < 3:
        return False
    for p in _morph_analyzer().parse(w):
        t = p.tag
        if t.POS in ("ADJF", "PRTF") and "femn" in t and "sing" in t and t.case in cases:
            return True
    return False


def _gen_noun(w: str) -> bool:
    """Существительное или прилагательное в родительном падеже (магазинов, деревьев, цветочной)."""
    return len(w) > 2 and any(p.tag.POS in ("NOUN", "ADJF", "PRTF") and p.tag.case == "gent" and "Fixd" not in p.tag
                              for p in _morph_analyzer().parse(w))


def _prev_head(i: int, low: List[str], sid: List[int], cases: Tuple[str, ...]) -> Tuple[int, bool]:
    """Номер слова перед формой в том же предложении (-1, если нет), пропуская до двух согласованных слов
    женского рода и «его/её/их» (в старой своей печи, в его крови); второе: было ли среди них прилагательное."""
    j, n, adj = i - 1, 0, False
    while j >= 0 and sid[j] == sid[i] and n < 2:
        if _adj_fem_sg(low[j], cases):
            adj = True
        elif low[j] not in _POSS:
            break
        j, n = j - 1, n + 1
    return (j if j >= 0 and sid[j] == sid[i] else -1), adj


def _rule_pick(i: int, word: str, low: List[str], sid: List[int]) -> Optional[str]:
    w = low[i]
    nxt = low[i + 1] if i + 1 < len(low) and sid[i + 1] == sid[i] else ""
    prev = low[i - 1] if i > 0 and sid[i - 1] == sid[i] else ""
    if w in _LOC:
        stem_s, end_s = _LOC[w]
        j, adj = _prev_head(i, low, sid, ("loct", "gent", "datv"))
        head = low[j] if j >= 0 else ""
        if w == "связи" and head in ("в", "во"):
            return stem_s  # в свя́зи с этим, в этой свя́зи, убедиться в свя́зи; но «на связи́»
        if head in _LOC_PREP_OF.get(w, _LOC_PREP):
            if w not in _LOC_PLURAL or adj:
                return end_s
            if any(low[k].startswith(_ACC_CUES) for k in range(max(0, j - 3), j) if sid[k] == sid[i]):
                return stem_s  # закованные в це́пи, вглядывалась в те́ни
            if w != "двери" and nxt and _gen_noun(nxt):
                return end_s   # в сети́ магазинов, в тени́ деревьев, в кости́ повреждений нет
            return None
        if head in _LOC_PREP:
            return None
        return None if w in _LOC_NO_STEM else stem_s
    if w in _PHRASE:
        for before, stressed in _PHRASE[w]:
            if prev in before:
                return stressed
        return None
    if word.replace("+", "") in _ALWAYS_CASED:
        return _ALWAYS_CASED[word.replace("+", "")]
    if w in _ALWAYS:
        return _ALWAYS[w]
    if w == "синее":
        return None if nxt == "чем" or prev in _COMPARE_PREV else "с+инее"
    return None


def _ctx_pick(i: int, low: List[str], sid: List[int]) -> Optional[str]:
    senses, default = _CTX[low[i]]
    best: Dict[str, tuple] = {}
    for stressed, stems, words, prev in senses:
        if i > 0 and sid[i - 1] == sid[i] and low[i - 1] in prev:
            return stressed
        for j, w in enumerate(low):
            if j == i or not (w.startswith(stems) if stems else False) and w not in words:
                continue
            key = (sid[j] != sid[i], abs(j - i))
            if key[0] and key[1] > _NEAR_OTHER:
                continue
            if stressed not in best or key < best[stressed]:
                best[stressed] = key
    if not best:
        return default
    ranked = sorted(best.items(), key=lambda kv: kv[1])
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return default
    return ranked[0][0]


def mark_context(text: str) -> str:
    """Ставит «+» в смысловых омографах из _CTX по подсказкам в тексте и в словах из правил по грамматике
    (_LOC, _PHRASE, _ALWAYS). Слова с «+» не трогает."""
    toks = list(TOK.finditer(text))
    low = [_norm(m.group()) for m in toks]
    if not any(w in _CTX or w in _RULE_WORDS for w in low):
        return text
    ends = [m.start() for m in _SENT_END.finditer(text)]
    import bisect
    sid = [bisect.bisect_right(ends, m.start()) for m in toks]
    out, last = [], 0
    for i, m in enumerate(toks):
        w = m.group()
        if "+" in w or (low[i] not in _CTX and low[i] not in _RULE_WORDS):
            continue
        if low[i] == "губы" and i > 0 and sid[i - 1] == sid[i] and _adj_fem_sg(low[i - 1], ("gent",)):
            pick = "губ+ы"  # с оттопыренной губы́, уголок нижней губы́
        elif low[i] in _CTX:
            pick = _ctx_pick(i, low, sid)
        else:
            pick = _rule_pick(i, w, low, sid)
        idx = stress_index(pick) if pick else None
        if idx is None:
            continue
        out += [text[last:m.start()], put_stress(w, idx, pick)]
        last = m.end()
    return "".join(out) + text[last:]

def _accent_batch(base: str, texts: List[str], timeout: float = 180, wait_s: float = 300) -> Tuple[List[str], List[List[str]]]:
    """Разметка RUAccent с ноутбука. Если сервер перезапускается или туннель переподключается,
    ждём до wait_s секунд (адрес ищется заново), потом ошибка: шаг омографов будет пропущен."""
    import time
    from src import espeech_link
    body = json.dumps({"texts": texts}, ensure_ascii=False).encode("utf-8")
    start = time.time()
    while True:
        try:
            req = urllib.request.Request(base + "/accent", body, {"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read().decode("utf-8"))
            return out["marked"], out["kinds"]
        except OSError:
            if time.time() - start > wait_s:
                raise
            time.sleep(15)
            base = espeech_link.find()[0] or base


def resolve_line(text: str, silero: str, rua: str, kinds: List[str]) -> Tuple[str, List[list]]:
    """Текст реплики с «+» RUAccent там, где по правилу прав он, и список спорных слов [слово, S, R, выбор]."""
    found = list(TOK.finditer(text))
    toks_s, toks_r = TOK.findall(silero), TOK.findall(rua)
    if not (len(found) == len(toks_s) == len(toks_r) == len(kinds)):
        return text, []
    out, last, disputes = [], 0, []
    for m, s, r, kind in zip(found, toks_s, toks_r, kinds):
        w = m.group()
        if kind != "omo" or "+" in w or sum(ch in VOWELS for ch in w) < 2:
            continue
        si, ri = stress_index(s), stress_index(r)
        if ri is None or si == ri:
            continue
        pick = choose(w, s, r)
        disputes.append([w, s, r, pick])
        if pick == "R":
            out += [text[last:m.start()], put_stress(w, ri, r)]
            last = m.end()
    return "".join(out) + text[last:], disputes


def resolve(script: List[Dict], accentor: Callable, cache_path: Optional[str] = None,
            batch: int = 48) -> Tuple[List[Dict], Dict]:
    """Проходит сценарий: в спорных омографах ставит «+» по правилу. Возвращает (сценарий, статистика)."""
    from src import espeech_link
    stats = {"lines": 0, "disputes": 0, "rua": 0, "skipped": False}
    cache: Dict[str, list] = {}
    if cache_path and os.path.exists(cache_path):
        try:
            cache = json.load(open(cache_path, encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}

    def key(t: str) -> str:
        return hashlib.sha256(f"{VERSION}|{t}".encode("utf-8")).hexdigest()[:24]

    todo = [i for i, e in enumerate(script) if (e.get("text") or "").strip() and key(e["text"]) not in cache]
    if todo:
        base = espeech_link.find()[0]
        if not base:
            stats["skipped"] = True
            return script, stats
        for k in range(0, len(todo), batch):
            idx = todo[k:k + batch]
            texts = [script[i]["text"] for i in idx]
            marked, kinds = _accent_batch(base, [t.replace("+", "") for t in texts])
            for t, rua, kd in zip(texts, marked, kinds):
                new, disputes = resolve_line(t, accentor(t, stress_single_vowel=False), rua, kd)
                cache[key(t)] = [new, disputes]
        if cache_path:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            tmp = cache_path + ".tmp"
            json.dump(cache, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
            os.replace(tmp, cache_path)
    out = []
    for e in script:
        t = e.get("text") or ""
        hit = cache.get(key(t)) if t.strip() else None
        if hit:
            stats["lines"] += 1
            stats["disputes"] += len(hit[1])
            stats["rua"] += sum(d[3] == "R" for d in hit[1])
            if hit[0] != t:
                e = dict(e, text=hit[0])
        out.append(e)
    return out, stats
