"""Живое чтение (16.12.2026): настроение сцены у каждой части книги и образец голоса под это настроение.

Владелец проекта на главе 18 «Смерть или слава»: в спокойной сцене лагеря комиссар звучал «как в гуще боя»,
потому что Qwen копирует из образца не только голос, но и манеру, а образец записан в бою. Нужно, чтобы эмоции шли
за событиями книги. Проба «эмоциональное чтение» (14-15.12.2026, глава I «Колдуна»): модель разметки размечает
настроение, рассказчик читает образцом своего голоса в этом настроении; настроение слышно по высоте и манере
(спокойно 96 Гц, бой 112 Гц), паузы после абзаца тоже зависят от настроения.

Здесь:
  annotate()   модель разметки на Freeman читает книгу кусками по MOOD_CHUNK частей (и 4 прежние для связности)
               и ставит каждой части настроение: спокойно, напряжённо, погоня, бой, тихо. Ответы хранятся в кэше
               по тексту куска: повторный запуск и переразметка без правок текста модель не спрашивают.
  voice_for()  голос с образцом под настроение (config.MOOD_BANKS), если он есть у голоса; иначе сам голос.
  pause_ms()   пауза после авторского абзаца по настроению.
Включается для книги отдельно (веб: «Живое чтение»), работает только в режиме ESpeech."""
import hashlib
import json
import os
import time
from typing import Callable, Dict, List, Optional

import config

MOODS = ("спокойно", "напряжённо", "погоня", "бой", "тихо")
KEY = {"спокойно": "calm", "напряжённо": "tense", "погоня": "chase", "бой": "battle", "тихо": "quiet"}
VERSION = "1"  # в ключе кэша ответов: сменить вместе с подсказкой модели или правилом сглаживания
CONTEXT = 4    # прежних частей в запросе только для понимания сцены
TEXT_LIMIT = 500  # знаков части в запросе: настроение видно по началу абзаца, запрос остаётся коротким

SYSTEM = (
    "Ты режиссёр аудиокниги. Чтец должен читать живо: по-разному спокойные и острые места. По тексту главы определи, "
    "с каким настроением читать КАЖДУЮ пронумерованную часть (и авторский текст, и реплики), исходя из того, что "
    "происходит в сцене, а не из отдельных слов:\n"
    "спокойно: описание, быт, отдых, размышления, воспоминания, обычный разговор, научный или деловой спор;\n"
    "напряжённо: тревога, ожидание опасности, ссора, угроза, мрачное предчувствие, осторожное продвижение, "
    "затишье перед бедой;\n"
    "погоня: бег, бегство, преследование, скачка, спешка, быстрое передвижение, когда схватки ещё или уже нет;\n"
    "бой: схватка, удары, стрельба, взрывы, рукопашная, ярость, крик;\n"
    "тихо: шёпот, скрытность, горе, слабость, смерть, благоговение, тишина после боя.\n"
    "Соседние части одной сцены обычно читаются в одном настроении; меняй его, когда меняется сама сцена "
    "(например, погоня кончилась и герой осматривается: дальше спокойно). "
    "Ответ строго JSON: {\"scene\": \"одна фраза: где и что происходит\", \"moods\": {\"номер\": \"настроение\"}}.")


def _row(i: int, e: Dict) -> str:
    text = (e.get("text") or "").replace("+", "")
    text = text if len(text) <= TEXT_LIMIT else text[:TEXT_LIMIT] + "…"
    if e.get("type") == "dialogue":
        return f"[{i}] {e.get('speaker') or '?'}: {text}"
    if e.get("type") == "chapter_title":
        return f"[{i}] (название главы) {text}"
    return f"[{i}] {text}"


def _smooth(script: List[Dict], moods: Dict[int, str]) -> Dict[int, str]:
    """Рассказчик не скачет: одиночный авторский абзац между двумя согласными соседями-абзацами автора берёт
    их настроение ([a, b, a] -> [a, a, a]); реплики героев не трогаются."""
    nar = [i for i, e in enumerate(script) if e.get("type") == "narrator"]
    out = dict(moods)
    for k in range(1, len(nar) - 1):
        p, c, n = moods.get(nar[k - 1]), moods.get(nar[k]), moods.get(nar[k + 1])
        if p and p == n and c != p:
            out[nar[k]] = p
    return out


def _load(path: Optional[str]) -> Dict:
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as _mf:
            return json.load(_mf)
    except (OSError, ValueError):
        return {}


def _save(path: Optional[str], cache: Dict) -> None:
    if not path:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, path)


def annotate(script: List[Dict], report: Optional[Callable] = None, cache_path: Optional[str] = None,
             ask: Optional[Callable] = None) -> Dict:
    """Ставит e["mood"] каждой части (кроме заголовков) прямо в сценарии. ask(system, user) -> dict: вызов модели
    (по умолчанию LLMClient разметки). Кусок, на который модель не ответила, остаётся без настроения: эти части
    читаются обычным образцом голоса. Возвращает статистику."""
    def say(msg):
        if report:
            report("roles", msg)
        else:
            print(msg, flush=True)

    if ask is None:
        from src.llm_dialog_tagger import LLMClient
        client = LLMClient()
        ask = lambda system, user: client.chat_json(system, user, max_tokens=2000)
    size = int(getattr(config, "MOOD_CHUNK", 30))
    cache = _load(cache_path)
    raw: Dict[int, str] = {}
    t0, asked, failed = time.time(), 0, 0
    starts = list(range(0, len(script), size))
    for n, a in enumerate(starts, 1):
        b = min(len(script), a + size)
        ctx = [_row(i, script[i]) for i in range(max(0, a - CONTEXT), a)]
        part = [_row(i, script[i]) for i in range(a, b)]
        prompt = (("Перед этим в главе (только для понимания, не размечать):\n" + "\n".join(ctx) + "\n\n") if ctx else "") \
            + "Текст:\n" + "\n".join(part) + f"\n\nОпредели настроение частей с номерами: {', '.join(map(str, range(a, b)))}."
        # Ключ по тексту без номеров: тот же кусок в другом месте книги берётся из кэша
        key = hashlib.sha256((VERSION + "|" + "\n".join(_row(0, script[i]) for i in range(max(0, a - CONTEXT), b)))
                             .encode("utf-8")).hexdigest()[:20]
        got = cache.get(key)
        if got is None:
            asked += 1
            try:
                r = ask(SYSTEM, prompt)
                moods = r.get("moods") or {}
                got = []
                for i in range(a, b):
                    v = moods.get(str(i), moods.get(f"[{i}]"))
                    got.append(v if v in MOODS else None)
                cache[key] = got
                _save(cache_path, cache)
            except Exception as e:  # модель занята или не ответила: кусок без настроения, книга не встаёт
                failed += 1
                say(f"  [Настроение] части {a}-{b - 1}: модель не ответила ({type(e).__name__}), читаются обычным образцом")
                got = [None] * (b - a)
        for i, v in zip(range(a, b), got):
            if v:
                raw[i] = v
        if report and (n % 10 == 0 or n == len(starts)):
            say(f"  [Настроение] {n} из {len(starts)} кусков ({time.time() - t0:.0f} с)")
    moods = _smooth(script, raw)
    counts = {m: 0 for m in MOODS}
    for i, e in enumerate(script):
        if e.get("type") == "chapter_title":
            e.pop("mood", None)
            continue
        if moods.get(i):
            e["mood"] = moods[i]
            if e.get("type") == "narrator":
                counts[moods[i]] += 1
        else:
            e.pop("mood", None)
    stats = {"asked": asked, "cached": len(starts) - asked, "failed": failed, "narrator": counts,
             "missing": sum(1 for i, e in enumerate(script) if e.get("type") != "chapter_title" and not moods.get(i)),
             "took_s": round(time.time() - t0)}
    say(f"  Настроение сцены: абзацы автора " + ", ".join(f"{m} {c}" for m, c in counts.items() if c)
        + f"; запросов к модели {asked}, из кэша {stats['cached']}" + (f", без настроения частей {stats['missing']}"
                                                                         if stats["missing"] else "")
        + f" ({stats['took_s']} с)")
    return stats


def voice_for(voice: str, mood: Optional[str]) -> str:
    """Голос под настроение: «wh_commissar» + «спокойно» -> «wh_commissar.calm», если у голоса есть такой образец
    (или запасной по MOOD_FALLBACK: напряжённо -> спокойный, если напряжённого нет); иначе сам голос (его основной
    образец, у типажей это образец «в бою»)."""
    if not mood or voice not in getattr(config, "MOOD_BANKS", {}):
        return voice
    bank = config.MOOD_BANKS[voice]
    for key in config.MOOD_FALLBACK.get(KEY.get(mood, ""), ()):
        if key in bank:
            return f"{voice}.{key}"
    return voice


def base_voice(voice: str) -> str:
    """«wh_commissar.calm» -> «wh_commissar» (громкость, темп и счёт голосов книги общие у всех образцов голоса)."""
    return getattr(config, "MOOD_VOICES", {}).get(voice, {}).get("mood_of", voice)


_SHARP = {"погоня", "бой"}
_SOFT = {"спокойно", "тихо"}


def pause_ms(e: Dict, nxt: Optional[Dict]) -> Optional[int]:
    """Пауза после авторского абзаца по настроению (проба 14-15.12.2026): спокойно 0,8 с (как без настроения),
    напряжённо 0,7, погоня и бой 0,55, тихо 1,0; на спаде от погони или боя к спокойному или тихому 1,2 с.
    None: настроения нет, пауза обычная."""
    mood = e.get("mood")
    if e.get("type") != "narrator" or not mood:
        return None
    if mood in _SHARP and nxt is not None and nxt.get("mood") in _SOFT:
        return config.MOOD_PAUSE_EASE_MS
    return config.MOOD_PAUSE_MS.get(KEY[mood])
