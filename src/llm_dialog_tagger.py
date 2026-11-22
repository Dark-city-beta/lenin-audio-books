"""
Lenin Books 0.5: разметка говорящих через локальную LLM (llama-server на Freeman, OpenAI-совместимый API).

Как работает:
1. Сценарий (после парсера и эвристики) режется на фрагменты ~LLM_CHUNK_CHARS символов,
   по возможности по границам глав. Фрагменты без прямой речи пропускаются.
2. В каждый запрос идут: список уже найденных персонажей (имя, пол, варианты имени),
   несколько предыдущих строк как контекст (с уже определёнными говорящими) и строки фрагмента.
3. Модель возвращает JSON: кто говорит каждую реплику + новые персонажи с полом и вариантами имени.
4. Если строка «РЕЧЬ» на самом деле не реплика, модель может вернуть её автору.
5. Если LLM недоступна или фрагмент не разобран, остаётся эвристическая разметка.
"""
import json
import re
import time
import urllib.request
from typing import Dict, List, Optional, Tuple

import config

NARRATOR_WORDS = {"автор", "рассказчик", "narrator"}
UNKNOWN_WORDS = {"неизвестный", "неизвестно", "собеседник", "unknown", "персонаж", "?", ""}
UNKNOWN_SPEAKER = "Собеседник"

SYSTEM_PROMPT = (
    "Ты помогаешь делать многоголосую аудиокнигу. Тебе дают фрагмент книги, разбитый на строки "
    "вида «номер|ТИП|текст». ТИП: АВТОР (слова автора), РЕЧЬ (прямая речь), ГЛАВА (заголовок), "
    "КОНТЕКСТ (предыдущие строки, в скобках уже известный говорящий), ДАЛЕЕ (следующие строки: "
    "в них часто стоит ремарка «ответил Павка» к последней реплике). КОНТЕКСТ и ДАЛЕЕ размечать не нужно.\n"
    "Задача: для каждой строки из списка «Нужно разметить» определи, кто её произносит.\n"
    "Правила:\n"
    "1. Если это уже известный персонаж, пиши его имя точно как в списке известных персонажей "
    "(учитывай уменьшительные формы, фамилии, прозвища, должности, обращения).\n"
    "2. Новому персонажу дай короткое каноническое имя, как его чаще называет автор (имя, прозвище "
    "или роль: «Мать», «Старик», «Кондуктор»), и добавь его в characters с полом и вариантами имени.\n"
    "3. Говорящего определяй по смыслу: ремарки автора («сказал он», «спросила Мать»), обращения, "
    "чередование реплик в диалоге двух людей, кто к кому обращается.\n"
    "4. Хор или группа людей: «Все» или собирательное имя («Ученики», «Солдаты»). "
    "Не объединяй разных людей в одного персонажа только из-за похожего названия.\n"
    "5. Если строка РЕЧЬ на самом деле не реплика (надпись, цитата, мысль автора), верни «АВТОР».\n"
    "6. Если определить невозможно, верни «Неизвестный». Не делай персонажей из неодушевлённых слов.\n"
    "Ответ строго JSON без пояснений: {\"speakers\": {\"<номер>\": \"Имя\"}, "
    "\"characters\": [{\"name\": \"Имя\", \"gender\": \"male\" или \"female\", \"aliases\": [\"вариант\"]}]}. "
    "В characters только новые персонажи, новые варианты имени известных и известные персонажи "
    "с полом «?», если по фрагменту понятен их пол."
)


# ─── Клиент llama-server ────────────────────────────────────────────────

class LLMClient:
    def __init__(self, base_url: Optional[str] = None, timeout: Optional[int] = None):
        self.base_url = (base_url or getattr(config, "LLM_API_URL", "http://127.0.0.1:8080")).rstrip("/")
        self.timeout = timeout or getattr(config, "LLM_TIMEOUT_SEC", 300)

    def available(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=5) as r:
                return json.loads(r.read().decode("utf-8")).get("status") == "ok"
        except Exception:
            return False

    def chat_json(self, system: str, user: str, max_tokens: int = 1500) -> Dict:
        body = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        last_err = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    f"{self.base_url}/v1/chat/completions",
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
                content = data["choices"][0]["message"]["content"].strip()
                content = re.sub(r"^```(?:json)?|```$", "", content).strip()
                return json.loads(content)
            except Exception as e:
                last_err = e
                time.sleep(2)
        raise RuntimeError(f"LLM не ответила корректным JSON: {last_err}")


# ─── Персонажи ──────────────────────────────────────────────────────────

def _key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower().replace("ё", "е"))


class Roster:
    """Список персонажей книги: каноническое имя, пол, варианты имени, число реплик."""

    def __init__(self, book_aliases: Optional[Dict[str, str]] = None):
        self.chars: Dict[str, Dict] = {}
        self.alias: Dict[str, str] = {}
        # Персонажи из файла алиасов книги сразу известны модели под каноническими именами
        for variant, canon in (book_aliases or {}).items():
            self.alias[_key(variant)] = canon
            info = self.chars.setdefault(canon, {"gender": None, "aliases": set(), "lines": 0})
            info["aliases"].add(variant)

    def resolve(self, name: str) -> Optional[str]:
        """Каноническое имя; None = автор (не реплика)."""
        name = re.sub(r"\s+", " ", (name or "").strip().strip("«»\"'"))
        k = _key(name)
        if k in NARRATOR_WORDS:
            return None
        if k in UNKNOWN_WORDS:
            return UNKNOWN_SPEAKER
        if k in self.alias:
            return self.alias[k]
        for canon in self.chars:
            if _key(canon) == k:
                return canon
        return name[:1].upper() + name[1:] if name else UNKNOWN_SPEAKER

    def add(self, name: str, gender: Optional[str], aliases: List[str]):
        canon = self.resolve(name)
        if not canon or canon == UNKNOWN_SPEAKER:
            return
        info = self.chars.setdefault(canon, {"gender": None, "aliases": set(), "lines": 0})
        if gender in ("male", "female") and not info["gender"]:
            info["gender"] = gender
        for a in aliases or []:
            a = str(a).strip()
            if a and _key(a) != _key(canon) and _key(a) not in NARRATOR_WORDS | UNKNOWN_WORDS:
                info["aliases"].add(a)
                self.alias.setdefault(_key(a), canon)

    def describe(self, limit: int = 60) -> str:
        if not self.chars:
            return "пока нет"
        items = sorted(self.chars.items(), key=lambda kv: -kv[1]["lines"])[:limit]
        out = []
        for name, info in items:
            g = {"male": "м", "female": "ж"}.get(info["gender"], "?")
            al = ", ".join(sorted(info["aliases"])[:6])
            out.append(f"{name} ({g}" + (f"; {al}" if al else "") + ")")
        return "; ".join(out)

    def to_json(self) -> Dict:
        return {n: {"gender": i["gender"] or "male", "aliases": sorted(i["aliases"]), "lines": i["lines"]}
                for n, i in sorted(self.chars.items(), key=lambda kv: -kv[1]["lines"]) if i["lines"] > 0}


# ─── Нарезка сценария на фрагменты ──────────────────────────────────────

_TYPE = {"dialogue": "РЕЧЬ", "narrator": "АВТОР", "chapter_title": "ГЛАВА"}


def _line_text(e: Dict, limit: int) -> str:
    t = re.sub(r"\s+", " ", e.get("text", "")).strip()
    return t if len(t) <= limit else t[: limit // 2] + " … " + t[-limit // 2:]


def make_chunks(script: List[Dict], max_chars: int) -> List[Tuple[int, int]]:
    """Диапазоны [start, end) по ~max_chars символов; новая глава начинает новый фрагмент."""
    chunks, start, size = [], 0, 0
    for i, e in enumerate(script):
        n = min(len(e.get("text", "")), 900) + 10
        if i > start and (size + n > max_chars or e.get("type") == "chapter_title"):
            chunks.append((start, i))
            start, size = i, 0
        size += n
    if start < len(script):
        chunks.append((start, len(script)))
    return [c for c in chunks if any(script[j].get("type") == "dialogue" for j in range(*c))]


# ─── Главная функция ────────────────────────────────────────────────────

def refine_dialogues(
    script: List[Dict],
    mode: str = "hybrid",
    progress_callback=None,
    book_aliases: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict], Optional[Dict]]:
    """
    Уточняет говорящих всех реплик через LLM. Возвращает (сценарий, персонажи или None).
    mode: 'heuristic' (без LLM) или 'hybrid' (парсер + LLM).
    """
    def report(msg):
        if progress_callback:
            progress_callback("roles", msg)  # main.report сам печатает строку
        else:
            print(msg, flush=True)

    if mode == "heuristic" or not script:
        return script, None

    client = LLMClient()
    if not client.available():
        report("  [LLM] Сервер LLM недоступен, остаётся разметка парсера.")
        return script, None

    max_chars = getattr(config, "LLM_CHUNK_CHARS", 3500)
    chunks = make_chunks(script, max_chars)
    roster = Roster(book_aliases)
    report(f"  [LLM] Разметка говорящих через Qwen: {len(chunks)} фрагментов, "
           f"{sum(1 for e in script if e.get('type') == 'dialogue')} реплик")

    t0 = time.time()
    failed = 0
    for k, (start, end) in enumerate(chunks, 1):
        ctx_from = start
        ctx_chars = 0
        while ctx_from > 0 and ctx_chars < 900 and start - ctx_from < 5:
            ctx_from -= 1
            ctx_chars += len(script[ctx_from].get("text", ""))
            if script[ctx_from].get("type") == "chapter_title":
                break

        lines = []
        for j in range(ctx_from, start):
            e = script[j]
            who = f" ({e.get('speaker')})" if e.get("type") == "dialogue" else ""
            lines.append(f"{j}|КОНТЕКСТ{who}|{_line_text(e, 300)}")
        targets = []
        for j in range(start, end):
            e = script[j]
            if e.get("type") == "dialogue":
                targets.append(j)
                lines.append(f"{j}|РЕЧЬ|{_line_text(e, 1200)}")
            else:
                lines.append(f"{j}|{_TYPE.get(e.get('type'), 'АВТОР')}|{_line_text(e, 700)}")
        # Строки после фрагмента: ремарка к последней реплике часто стоит после неё
        for j in range(end, min(end + 2, len(script))):
            if script[j].get("type") == "chapter_title":
                break
            lines.append(f"{j}|ДАЛЕЕ|{_line_text(script[j], 300)}")

        user = (f"Известные персонажи: {roster.describe()}\n\nФрагмент:\n" + "\n".join(lines)
                + f"\n\nНужно разметить строки: {', '.join(map(str, targets))}")
        try:
            ans = client.chat_json(SYSTEM_PROMPT, user, max_tokens=min(2500, 300 + 30 * len(targets)))
            for c in ans.get("characters") or []:
                if isinstance(c, dict) and c.get("name"):
                    roster.add(str(c["name"]), c.get("gender"), c.get("aliases") or [])
            speakers = ans.get("speakers") or {}
            for j in targets:
                name = speakers.get(str(j))
                if name is None:
                    continue
                canon = roster.resolve(str(name))
                e = script[j]
                if canon is None:  # модель считает, что это не реплика
                    e.update({"type": "narrator", "speaker": "narrator", "gender": "male", "is_thought": False})
                    continue
                if canon != UNKNOWN_SPEAKER and canon not in roster.chars:
                    roster.add(canon, e.get("gender"), [])
                e["speaker"] = canon
                if canon in roster.chars:
                    roster.chars[canon]["lines"] += 1
                    e["gender"] = roster.chars[canon]["gender"] or e.get("gender") or "male"
        except Exception as ex:
            failed += 1
            report(f"  [LLM] Фрагмент {k}: ошибка, остаётся разметка парсера ({str(ex)[:120]})")

        elapsed = time.time() - t0
        eta = elapsed / k * (len(chunks) - k)
        report(f"  [LLM] Разметка {k}/{len(chunks)} фрагментов, осталось ~{int(eta // 60)} мин {int(eta % 60)} с")

    # Пол, который модель так и не назвала: берём из разметки реплик (эвристика по глаголам)
    for name, info in roster.chars.items():
        if not info["gender"]:
            votes = [e.get("gender") for e in script if e.get("type") == "dialogue" and e.get("speaker") == name]
            if votes:
                info["gender"] = max(set(votes), key=votes.count)
    for e in script:
        if e.get("type") == "dialogue" and e.get("speaker") in roster.chars and roster.chars[e["speaker"]]["gender"]:
            e["gender"] = roster.chars[e["speaker"]]["gender"]

    report(f"  [LLM] Готово за {int(time.time() - t0)} с: персонажей {len(roster.to_json())}"
           + (f", не разобрано фрагментов: {failed}" if failed else ""))
    for name, info in list(roster.to_json().items())[:25]:
        report(f"    {name} ({info['gender']}, реплик {info['lines']})" + (f": {', '.join(info['aliases'][:5])}" if info["aliases"] else ""))
    return script, roster.to_json()


# ─── Ударения в именах ──────────────────────────────────────────────────

STRESS_PROMPT = (
    "Расставь ударения в русских именах и словах из списка: поставь знак + перед ударной гласной "
    "(например: Павка -> П+авка, Сергей -> Серг+ей). Букв не меняй. Ответ строго JSON: "
    "{\"stress\": {\"слово\": \"сл+ово\"}}."
)


def suggest_stresses(words: List[str]) -> Dict[str, str]:
    """Ударения для имён персонажей от LLM. Возвращает только проверенные варианты."""
    words = [w for w in dict.fromkeys(words) if w and re.search(r"[А-Яа-яЁё]", w)]
    if not words:
        return {}
    client = LLMClient()
    if not client.available():
        return {}
    try:
        ans = client.chat_json(STRESS_PROMPT, "\n".join(words[:120]), max_tokens=60 + 25 * len(words[:120]))
    except Exception as e:
        print(f"  [LLM] Ударения: ошибка {str(e)[:100]}", flush=True)
        return {}
    result = {}
    for w in words:
        s = str((ans.get("stress") or {}).get(w, ""))
        # проверка: те же буквы, ровно по одному + перед гласной в каждом слове
        if s.replace("+", "") != w:
            continue
        if all(len(re.findall(r"\+[аеёиоуыэюяАЕЁИОУЫЭЮЯ]", part)) == 1 for part in s.split()):
            result[w] = s
    return result
