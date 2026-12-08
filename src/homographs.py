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
    """Ставит «+» в смысловых омографах из _CTX по подсказкам в тексте. Слова с «+» не трогает."""
    toks = list(TOK.finditer(text))
    low = [_norm(m.group()) for m in toks]
    if not any(w in _CTX for w in low):
        return text
    ends = [m.start() for m in _SENT_END.finditer(text)]
    import bisect
    sid = [bisect.bisect_right(ends, m.start()) for m in toks]
    out, last = [], 0
    for i, m in enumerate(toks):
        w = m.group()
        if low[i] not in _CTX or "+" in w:
            continue
        pick = _ctx_pick(i, low, sid)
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
