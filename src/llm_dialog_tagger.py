"""
Lenin Audio Books 0.5: разметка говорящих через локальную LLM (llama-server на Freeman, OpenAI-совместимый API).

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
import os
import re
import time
import urllib.request
from typing import Dict, List, Optional, Tuple

import config

NARRATOR_WORDS = {"автор", "рассказчик", "narrator"}
UNKNOWN_WORDS = {"неизвестный", "неизвестно", "собеседник", "unknown", "персонаж", "?", ""}
UNKNOWN_SPEAKER = "Собеседник"
UNKNOWN_FEMALE = "Собеседница"
UNKNOWN_SECOND = "Второй собеседник"
FIRST_PERSON = "Я"  # рассказчик от первого лица, если модель не знает его имени

SYSTEM_PROMPT = (
    "Ты помогаешь делать многоголосую аудиокнигу. Тебе дают фрагмент книги, разбитый на строки "
    "вида «номер|ТИП|текст». ТИП: АВТОР (слова автора), РЕЧЬ (прямая речь вслух), МЫСЛЬ (мысль "
    "персонажа: «подумал он»), ТЕЛЕПАТИЯ (мысленная речь, в книге между знаками +), "
    "ГЛАВА (заголовок), КОНТЕКСТ (предыдущие строки, в скобках уже "
    "известный говорящий), ДАЛЕЕ (следующие строки: в них часто стоит ремарка «ответил Павка» к "
    "последней реплике). КОНТЕКСТ и ДАЛЕЕ размечать не нужно. Знак ~ перед типом значит, что строка "
    "продолжает тот же абзац книги, что и предыдущая строка; без ~ строка начинает новый абзац. "
    "Строка «* * *» отделяет новую сцену: после неё другое место, время или другие люди, и говорящие "
    "прошлой сцены там обычно не участвуют, пока автор их снова не назовёт.\n"
    "Задача: для каждой строки из списка «Нужно разметить» определи, кто её произносит или думает.\n"
    "Правила:\n"
    "1. Если это уже известный персонаж, пиши его имя точно как в списке известных персонажей "
    "(учитывай уменьшительные формы, имя-отчество, фамилии, прозвища, титулы, должности: «Иван Петрович», "
    "«Петрович», «Ваня» и «старик», если речь о нём, это один персонаж). "
    "Не записывай общие слова-эпитеты («воин», «легионер», «солдат», «человек», «мужчина», «женщина», "
    "«старик», «примарх», «офицер», «командир») в aliases персонажей. Внутри диалога двух героев не меняй "
    "говорящего на другого персонажа из-за ремарки «сказал воин» или «отозвался легионер»: это тот же собеседник. "
    "Если героя называют то по имени, то по фамилии или прозвищу («Кидомор» и «Форрикс», «Барбан» и «Фальк», "
    "«Алый Король» и «Магнус»), объединяй их в одного персонажа.\n"
    "2. Новому персонажу дай короткое каноническое имя, как его чаще называет автор (имя, прозвище "
    "или роль: «Мать», «Старик», «Кондуктор»), и добавь его в characters с полом и вариантами имени. "
    "Пол определяй по тексту: окончания глаголов (сказала, подумала), местоимения она/он, имя.\n"
    "3. Говорящего определяй по смыслу: ремарки автора («сказал он», «спросила Мать», «согласился я»), "
    "обращения, кто к кому обращается, кто на чей вопрос отвечает. «Слышит Очумелов», «видит она» "
    "называют слушателя, а не говорящего. Все реплики одного абзаца (строки с ~) "
    "произносит один персонаж, если ремарка прямо не называет другого. Новый абзац с репликой без "
    "ремарки обычно значит смену говорящего: в диалоге двух людей реплики чередуются. Обращение внутри реплики "
    "(«Павел Иванович!», «душенька», «сударыня») называет собеседника, а не говорящего: никто не "
    "обращается по имени к самому себе, и обращение не вариант имени говорящего.\n"
    "4. Хор или группа людей: «Все» или собирательное имя («Ученики», «Солдаты»). "
    "Не объединяй разных людей в одного персонажа только из-за похожего названия. Если в сцене двое "
    "безымянных одного типа (два молодых человека, два солдата), дай им разные имена по признакам из "
    "текста («Левый молодой человек» и «Правый молодой человек», «Старший», «Младший»), а когда они "
    "говорят вместе («согласились оба»), пиши «Все».\n"
    "5. Мысли персонажа (МЫСЛЬ, ТЕЛЕПАТИЯ, а также РЕЧЬ, если по ремарке это мысль: «подумала она», "
    "«мелькнула мысль», «мысленно сказал») принадлежат этому персонажу: верни его имя и добавь номер "
    "строки в thoughts. Мысль персонажа никогда не отдавай автору. «Думает вслух» это речь вслух, "
    "не мысль.\n"
    "6. Если повествование от первого лица и говорит или думает сам рассказчик («подумал я», «сказал я»), "
    "это персонаж-рассказчик: пиши его имя, если оно известно, иначе «Я».\n"
    "7. Если строка РЕЧЬ на самом деле не реплика (надпись, цитата, название), верни «АВТОР».\n"
    "8. Говорит только тот, кто есть в сцене. Если указано, кто назван в авторском тексте сцены, "
    "выбирай говорящего прежде всего среди них. Главный герой книги не говорит в сцене, где его нет: "
    "упоминание его имени в чужой реплике («а Иван опять опоздал») не значит, что он здесь. "
    "Обращение «отец», «брат», «госпожа» в реплике подсказывает, кто с кем говорит.\n"
    "8б. Тёзки: если в книге есть два разных персонажа с одинаковым именем, но разными титулами или фракциями (например, «Амон (Тысяча Сынов)» и «Амон (Кустодес)»), НЕ сливай их в одного спикера - обязательно задавай второго отдельным персонажем с уточнением в скобках (например «Амон (Кустодес)») и используй это имя для всех его реплик в сцене.\n"
    "8в. Явная ремарка с именем («сказал Хаэдо», «ответил Ятири») всегда имеет приоритет: отдавай реплику и её продолжение в том же абзаце именно этому персонажу и добавляй его в characters.\n"
    "9. Если определить невозможно, верни «Неизвестный». Не делай персонажей из неодушевлённых слов, "
    "местоимений, обрывков слов («Света» из «света», «Твой», «Машин») и из первого слова самой реплики (если реплика начинается с «Неприкасаемые, - раздался голос», «Неприкасаемые» - не имя говорящего).\n"
    "Ответ строго JSON без пояснений: {\"speakers\": {\"<номер>\": \"Имя\"}, \"thoughts\": [номера], "
    "\"characters\": [{\"name\": \"Имя\", \"gender\": \"male\" или \"female\", \"aliases\": [\"вариант\"]}]}. "
    "В characters только новые персонажи, новые варианты имени известных и известные персонажи "
    "с полом «?», если по фрагменту понятен их пол."
)

PRONOUNS = {"я", "ты", "он", "она", "оно", "мы", "вы", "они", "мне", "меня", "его", "её", "ее", "ему", "ей"}

# Общие родовые эпитеты, которыми автор называет разных персонажей одной книги:
# их нельзя закреплять глобальным алиасом за одним героем и нельзя перезаписывать ими именного говорящего.
GENERIC_EPITHETS = {
    "воин", "воитель", "легионер", "солдат", "боец", "десантник", "космодесантник", "астартес",
    "примарх", "офицер", "командир", "капитан", "лейтенант", "сержант", "пилот", "гвардеец",
    "страж", "охранник", "человек", "мужчина", "женщина", "парень", "девушка", "юноша",
    "старик", "старуха", "мальчик", "девочка", "брат", "сестра", "друг", "товарищ", "спутник",
    "враг", "незнакомец", "незнакомка", "некто", "чужак", "путник", "маг", "псайкер", "колдун",
    "ведьма", "жрец", "рыцарь", "магистр", "мастер", "хранитель", "лорд", "голос", "фигура",
    "сущность", "создание", "существо", "тварь", "призрак", "дух", "демон",
}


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

    def chat_json(self, system: str, user: str, max_tokens: int = 1500, thinking: bool = False) -> Dict:
        body = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if thinking:
            # Рассуждение перед ответом: JSON-грамматику не ставим (она ограничила бы и рассуждение),
            # ответ достаём из текста после </think>
            body.update({"max_tokens": max_tokens + 6000, "temperature": 0.6, "top_p": 0.95,
                         "chat_template_kwargs": {"enable_thinking": True}})
            body.pop("response_format")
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
                content = (data["choices"][0]["message"].get("content") or "").strip()
                content = re.sub(r"(?s)^.*</think>", "", content).strip()
                content = re.sub(r"^```(?:json)?|```$", "", content).strip()
                if thinking and not content.startswith("{"):
                    m = re.search(r"(?s)\{.*\}", content)
                    content = m.group(0) if m else content
                return json.loads(content)
            except Exception as e:
                last_err = e
                time.sleep(2)
        raise RuntimeError(f"LLM не ответила корректным JSON: {last_err}")


# ─── Персонажи ──────────────────────────────────────────────────────────

def _fuzzy_typo_match(a: str, b: str) -> bool:
    """True при 1 опечатке: замена, вставка/удаление 1 буквы или перестановка двух букв на расстоянии <= 2."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diffs = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2 and diffs[1] - diffs[0] <= 2:
            i, j = diffs
            return a[i] == b[j] and a[j] == b[i]
        return False
    short, long = (a, b) if len(a) < len(b) else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        elif not skipped:
            skipped = True
            j += 1
        else:
            return False
    return True


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower().replace("ё", "е"))


def _name_gender(name: str) -> Optional[str]:
    """Пол имени по словарю (Александра -> female), если словарь его знает как имя."""
    try:
        import pymorphy3
        global _morph
        if _morph is None:
            _morph = pymorphy3.MorphAnalyzer()
        for p in _morph.parse(name.strip()):
            if "Name" in p.tag and p.tag.case == "nomn":
                return "female" if "femn" in p.tag else "male" if "masc" in p.tag else None
    except Exception:
        pass
    return None


_morph = None


def _is_proper(token: str) -> bool:
    """Имя собственное (Ариман, Ктесиас), а не нарицательное слово (брат, колдун, первый)."""
    global _morph
    if not token[:1].isupper() or len(token) < 3:
        return False
    try:
        if _morph is None:
            import pymorphy3
            _morph = pymorphy3.MorphAnalyzer()
        parses = _morph.parse(token)
    except Exception:
        return True
    if any({"Name", "Surn", "Patr"} & set(str(p.tag).replace(" ", ",").split(",")) for p in parses):
        return True
    # Слово, которого нет в словаре (Ктесиас, Хоркос), считаем именем; известные нарицательные нет
    return not any(p.is_known and p.tag.POS in ("NOUN", "ADJF", "NUMR", "NPRO", "VERB", "PRTF") for p in parses)


class Roster:
    """Список персонажей книги: каноническое имя, пол, варианты имени, число реплик."""

    def __init__(self, book_aliases: Optional[Dict[str, str]] = None, series_chars: Optional[Dict[str, Dict]] = None):
        self.chars: Dict[str, Dict] = {}
        self.alias: Dict[str, str] = {}
        self.ambiguous_aliases: set = set()
        # Персонажи серии: те же имена и пол, что в прошлых книгах (голоса раздаст casting)
        for canon, c in (series_chars or {}).items():
            info = self.chars.setdefault(canon, {"gender": None, "aliases": set(), "lines": 0, "series_lines": 0})
            if c.get("gender") in ("male", "female"):
                info["gender"] = c["gender"]
            info["series_lines"] = c.get("lines", 0)
            for a in c.get("aliases", []):
                self._bind_alias(a, canon, info)

        # Персонажи из файла алиасов книги сразу известны модели под каноническими именами
        for variant, canon in (book_aliases or {}).items():
            self.alias[_key(variant)] = canon
            info = self.chars.setdefault(canon, {"gender": None, "aliases": set(), "lines": 0, "series_lines": 0})
            info["aliases"].add(variant)

    def _bind_alias(self, alias_text: str, canon: str, info: Dict) -> None:
        a = str(alias_text or "").strip()
        ka = _key(a)
        if not a or ka == _key(canon) or ka in NARRATOR_WORDS | UNKNOWN_WORDS | PRONOUNS | GENERIC_EPITHETS:
            return
        # Если имя уточнено в скобках («Амон (Кустодес)»), голое базовое имя («Амон») в aliases не кладём
        base_c, qual_c = self._split_qualifier(canon)
        if qual_c and ka == _key(base_c):
            self.ambiguous_aliases.add(ka)
            if ka in self.alias:
                del self.alias[ka]
            return
        if ka in self.ambiguous_aliases:
            return
        prev = self.alias.get(ka)
        if prev is not None and prev != canon:
            del self.alias[ka]
            self.ambiguous_aliases.add(ka)
            for _c, _inf in self.chars.items():
                _inf["aliases"] = {x for x in _inf["aliases"] if _key(x) != ka}
            return
        info["aliases"].add(a)
        self.alias[ka] = canon

    @staticmethod
    def _split_qualifier(name: str):
        m = re.match(r"^(.+?)\s*\(([^()]+)\)\s*$", (name or "").strip())
        if m:
            return m.group(1).strip(), _key(m.group(2))
        return (name or "").strip(), ""

    def _by_tokens(self, name: str) -> Optional[str]:
        """«Азек Ариман» = «Ариман», «Брат Ктесиас» = «Ктесиас»: общее имя собственное.
        Тёзки с разными уточнениями в скобках («Амон (Тысяча Сынов)» vs «Амон (Кустодес)»)
        или уточнённый тёзка поверх голого имени («Амон (Кустодес)» vs «Амон») НЕ сливаются."""
        base_new, qual_new = self._split_qualifier(name)
        toks = {_key(t) for t in base_new.split() if _is_proper(t)}
        if not toks:
            return None
        if qual_new:
            for canon, info in self.chars.items():
                base_c, qual_c = self._split_qualifier(canon)
                if _key(base_c) == _key(base_new) or (toks & {_key(t) for t in base_c.split() if _is_proper(t)}):
                    if qual_c and qual_c != qual_new:
                        return None
                    if not qual_c:
                        al_blob = " ".join(_key(a) for a in info["aliases"])
                        if qual_new not in al_blob:
                            return None
        hits = []
        for canon, info in self.chars.items():
            bc, qual_c = self._split_qualifier(canon)
            if qual_new and qual_c and qual_new != qual_c:
                continue
            if qual_new and not qual_c:
                al_blob = " ".join(_key(a) for a in info["aliases"])
                if qual_new not in al_blob:
                    continue
            for variant in [canon, *info["aliases"]]:
                vb, _ = self._split_qualifier(variant)
                vt = {_key(t) for t in vb.split() if _is_proper(t)}
                if not vt:
                    continue
                shared = vt & toks
                if shared and shared <= self.ambiguous_aliases and vt != toks:
                    continue
                if vt <= toks or toks <= vt:
                    hits.append(canon)
                    break
        return hits[0] if len(set(hits)) == 1 else None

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
        same = self._by_tokens(name) or self._by_stem(name)
        if same:
            return same
        return name[:1].upper() + name[1:] if name else UNKNOWN_SPEAKER

    def _by_stem(self, name: str) -> Optional[str]:
        """
        Одно имя в двух написаниях или падежах: «Сильван» = «Сильванус», «Ктесий» = «Ктесиас»,
        «Аримана» = «Ариман». Общее начало от 5 букв, хвосты не длиннее 3 букв, одно слово.
        Разный пол (Александр и Александра) не склеиваем.
        """
        if " " in name.strip() or not _is_proper(name.strip()):
            return None
        k = _key(name)
        hits = set()
        for canon, info in self.chars.items():
            for variant in [canon, *info["aliases"]]:
                for t in variant.split():
                    kt = _key(t)
                    n = len(os.path.commonprefix([k, kt]))
                    if kt != k and n >= 5 and len(k) - n <= 3 and len(kt) - n <= 3 and _is_proper(t):
                        hits.add(canon)
        if not hits and len(k) >= 6:
            # Нечёткое сопоставление опечаток FB2 с 1 правкой/перестановкой («Кимодор» <-> «Кидомор», «Аштинь» <-> «Астинь»)
            for canon, info in self.chars.items():
                for variant in [canon, *info["aliases"]]:
                    for t in variant.split():
                        kt = _key(t)
                        if len(kt) < 6 or abs(len(k) - len(kt)) > 1 or k[0] != kt[0] or not _is_proper(t):
                            continue
                        if _fuzzy_typo_match(k, kt):
                            hits.add(canon)
        if len(hits) != 1:
            return None
        canon = hits.pop()
        g_new = _name_gender(name)
        g_old = self.chars[canon].get("gender")
        if g_new and g_old and g_new != g_old:
            return None
        return canon

    def present(self, text: str) -> List[str]:
        """Персонажи, чьё имя или вариант имени встречается в тексте (кто есть в сцене)."""
        low = _key(text)
        out = []
        for canon, info in self.chars.items():
            for variant in [canon, *info["aliases"]]:
                for t in variant.split():
                    kt = _key(t)
                    # основа имени без окончания: «Иобель» найдёт «Иобели», «Кнекку» найдёт «Кнекку»
                    stem = kt[:-1] if len(kt) > 5 else kt
                    if len(stem) >= 4 and _is_proper(t) and re.search(rf"(?<!\w){re.escape(stem)}", low):
                        out.append(canon)
                        break
                else:
                    continue
                break
        return out

    def add(self, name: str, gender: Optional[str], aliases: List[str]):
        canon = self.resolve(name)
        if not canon or canon == UNKNOWN_SPEAKER:
            return
        info = self.chars.setdefault(canon, {"gender": None, "aliases": set(), "lines": 0, "series_lines": 0})
        if gender in ("male", "female") and not info["gender"]:
            info["gender"] = gender
        if _key(name) != _key(canon):
            self._bind_alias(name, canon, info)
        for a in aliases or []:
            # «я», «он» и общие эпитеты («воин», «легионер») не могут быть глобальными алиасами
            self._bind_alias(a, canon, info)
        base_c, qual_c = self._split_qualifier(canon)
        toks_c = [_key(t) for t in base_c.split() if _is_proper(t)]
        first_k = toks_c[0] if toks_c else _key(base_c)
        if first_k:
            same_base = [
                c for c in self.chars
                if c != canon and first_k in {_key(t) for t in self._split_qualifier(c)[0].split() if _is_proper(t)}
            ]
            if same_base:
                self.ambiguous_aliases.add(first_k)
                if first_k in self.alias:
                    del self.alias[first_k]
                for _c in [canon, *same_base]:
                    if _c in self.chars:
                        self.chars[_c]["aliases"] = {x for x in self.chars[_c]["aliases"] if _key(x) != first_k}

    def drop_vocatives(self, canon: str, text: str) -> List[str]:
        """
        Вариант имени, который стоит в собственной реплике персонажа, это обращение к собеседнику
        («— Павел Иванович! — сказал Манилов»): модель иногда записывает его в варианты имени
        говорящего, и дальше реплики Чичикова уходят Манилову. Такие варианты убираем.
        """
        info = self.chars.get(canon)
        if not info or not text:
            return []
        low = _key(text)
        own = {_key(t) for t in canon.split()}
        dropped = []
        for a in list(info["aliases"]):
            ka = _key(a)
            if ka and not ({_key(t) for t in a.split()} & own) and re.search(rf"(?<!\w){re.escape(ka)}(?!\w)", low):
                info["aliases"].discard(a)
                if self.alias.get(ka) == canon:
                    del self.alias[ka]
                dropped.append(a)
        return dropped

    def describe(self, limit: int = 60) -> str:
        if not self.chars:
            return "пока нет"
        items = sorted(self.chars.items(), key=lambda kv: (-kv[1]["lines"], -kv[1].get("series_lines", 0)))[:limit]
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
SCENE_MARK = "* * *"  # разрыв сцены (пустая строка в книге) в тексте для модели


def _is_target(e: Dict) -> bool:
    """
    Строка, для которой LLM определяет говорящего: реплика или мысль.
    Курсив без кавычек и плюсов не размечаем: в проверке Qwen отдавал персонажу целые курсивные
    воспоминания от первого лица, и рассказ звучал голосом героя. Курсив читает рассказчик.
    """
    return e.get("type") == "dialogue"


def _line_type(e: Dict) -> str:
    if e.get("type") == "dialogue":
        if e.get("mind"):
            return "ТЕЛЕПАТИЯ"
        return "МЫСЛЬ" if e.get("is_thought") else "РЕЧЬ"
    return _TYPE.get(e.get("type"), "АВТОР")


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
    return [c for c in chunks if any(_is_target(script[j]) for j in range(*c))]


# ─── Главная функция ────────────────────────────────────────────────────

def explicit_speakers(script: List[Dict], roster: "Roster") -> int:
    """
    Ремарка прямо за репликой называет говорящего: «— О, будьте уверены! — отвечал Манилов.»
    Если там известный персонаж, а модель отдала реплику другому, верим ремарке.
    Возвращает число исправлений.
    """
    from src.parser_txt import _SPEECH_VERB_RE, is_thought_hint
    n = 0
    for j in range(len(script) - 1):
        e, remark = script[j], script[j + 1]
        if e.get("type") != "dialogue" or remark.get("type") != "narrator":
            continue
        if e.get("pid") is None or e.get("pid") != remark.get("pid"):
            continue
        rt = (remark.get("text") or "").strip()
        if not rt[:1].islower():
            continue
        # Глагол в начале ремарки («отвечал Манилов», «яростно заревел я»), за ним подлежащее
        verb = _SPEECH_VERB_RE.search(rt[:40])
        if not verb or len(rt[:verb.start()].split()) > 2:
            continue
        # «сказал он», «думает вслух городовой»: это речь вслух, а не мысль (кроме «мысленно сказал»)
        if not e.get("mind") and e.get("is_thought") and not is_thought_hint(rt):
            e["is_thought"] = False
        # Подлежащее: имя («Манилов», «Азек Ариман»), «я» или роль из состава книги («городовой»)
        # Подлежащее среди первых слов после глагола, до знака препинания («думает вслух городовой»)
        head = re.split(r"[,.!?…:;—–(]", rt[verb.end():], maxsplit=1)[0].split()[:3]
        cur_spk = e.get("speaker")
        has_known_spk = bool(cur_spk) and cur_spk not in (UNKNOWN_SPEAKER, UNKNOWN_FEMALE, UNKNOWN_SECOND)
        canon = None
        _PREPS = {"к", "ко", "о", "об", "обо", "в", "во", "на", "с", "со", "от", "у", "для", "про", "из", "по", "за", "перед", "над", "под", "при"}
        for k, word in enumerate(head):
            if k > 0 and head[k - 1].lower() in _PREPS:
                continue
            if word == "я":
                canon = roster.resolve(FIRST_PERSON)
            else:
                pair = " ".join(head[k:k + 2])
                canon = roster.resolve(pair) if len(head) > k + 1 and head[k + 1][:1].isupper() else None
                if canon not in roster.chars:
                    kw = _key(word)
                    # Общие родовые слова («воин», «легионер», «солдат») и спорные тёзки не смеют
                    # перезаписывать уже назначенного персонажа в ремарках вроде «сказал воин» / «ответил Амон»
                    if has_known_spk and (kw in GENERIC_EPITHETS or kw in roster.ambiguous_aliases):
                        continue
                    cand = roster.resolve(word[:1].upper() + word[1:])
                    if cand in roster.chars:
                        canon = cand
                    elif (word[:1].isupper() and _is_proper(word)
                          and kw not in GENERIC_EPITHETS and kw not in roster.ambiguous_aliases
                          and kw not in NARRATOR_WORDS and kw not in UNKNOWN_WORDS and kw not in PRONOUNS
                          and cand and cand != UNKNOWN_SPEAKER):
                        # Явное имя в ремарке («сказал Хаэдо.»), которого модель забыла добавить в characters
                        v_txt = rt[verb.start():verb.end()].lower()
                        g_new = "female" if v_txt.endswith(("ла", "лась")) else "male"
                        roster.add(cand, g_new, [])
                        canon = roster.resolve(cand)
            if canon in roster.chars:
                break
        if canon not in roster.chars or canon == cur_spk:
            continue
        # Не сбрасывать уточнённого тёзку («Амон (Кустодес)») обратно на голое имя («Амон»)
        if has_known_spk and _key(roster._split_qualifier(canon)[0]) == _key(roster._split_qualifier(cur_spk)[0]):
            if roster._split_qualifier(cur_spk)[1] and not roster._split_qualifier(canon)[1]:
                continue
        e["speaker"] = canon
        e["gender"] = roster.chars[canon]["gender"] or e.get("gender")
        n += 1
    return n


_HERO_RE = re.compile(r"(?:\b[Мм]еня зовут|\b[Мм]о[её] имя|^[Яя] [—–-])\s+"
                      r"([А-ЯЁ][а-яёА-ЯЁ'’\-]+(?:\s+[А-ЯЁ][а-яёА-ЯЁ'’\-]+)?)")


def first_person_hero(script: List[Dict], roster: "Roster") -> Optional[str]:
    """
    Имя рассказчика-героя из авторского текста («Меня зовут Ктесиас», «Я — Ктесиас»).
    Нужен, когда модель подписала его реплики безымянным «Я»: тогда у героя два голоса.
    """
    if not any(e.get("type") == "dialogue" and e.get("speaker") == FIRST_PERSON for e in script):
        return None
    seen = 0
    for e in script:
        if e.get("type") != "narrator":
            continue
        seen += 1
        if seen > 80:  # представляется герой в начале книги
            break
        m = _HERO_RE.search((e.get("text") or "").strip())
        if not m:
            continue
        words = m.group(1).split()
        for cand in (" ".join(words), words[0]):
            canon = roster.resolve(cand)
            if canon in roster.chars and canon != FIRST_PERSON:
                return canon
        if _is_proper(words[0]):
            return words[0]
    return _hero_by_address(script, roster)


def _hero_by_address(script: List[Dict], roster: "Roster") -> Optional[str]:
    """
    Запасной признак: как собеседники обращаются к «Я» («— Ты знаешь, Ктесиас, ...» рядом с его репликами).
    Имя должно встретиться не меньше двух раз и вдвое чаще любого другого.
    """
    names = [n for n in roster.chars if n not in (FIRST_PERSON, UNKNOWN_SPEAKER, "Собеседница", "Второй собеседник", "Все")]
    pats = {n: re.compile(r"(?:^|[,—–-]\s*)" + re.escape(n.split()[-1]) + r"\s*[,.!?…]") for n in names}
    dia = [i for i, e in enumerate(script) if e.get("type") == "dialogue"]
    votes: Dict[str, int] = {}
    for k, i in enumerate(dia):
        if script[i].get("speaker") != FIRST_PERSON:
            continue
        for j in dia[max(0, k - 2):k] + dia[k + 1:k + 3]:
            other = script[j]
            if other.get("speaker") == FIRST_PERSON:
                continue
            text = (other.get("text") or "").lstrip("-–— ")
            for n, pat in pats.items():
                if other.get("speaker") != n and pat.search(text):
                    votes[n] = votes.get(n, 0) + 1
    if not votes:
        return None
    ranked = sorted(votes.items(), key=lambda kv: -kv[1])
    best, n1 = ranked[0]
    n2 = ranked[1][1] if len(ranked) > 1 else 0
    return best if n1 >= 2 and n1 >= 2 * n2 else None


def unknown_genders(script: List[Dict]) -> None:
    """
    Пол неизвестного говорящего берём только из его ремарки («— сказала она»): эвристика парсера
    гадает по случайным словам («Эта самая» -> женщина «Эта»). Женщина -> «Собеседница».
    """
    from src.parser_txt import _SPEECH_VERB_RE
    for j, e in enumerate(script):
        if e.get("type") != "dialogue" or e.get("speaker") not in (UNKNOWN_SPEAKER, UNKNOWN_FEMALE):
            continue
        remark = ""
        nxt = script[j + 1] if j + 1 < len(script) else {}
        prv = script[j - 1] if j > 0 else {}
        if nxt.get("type") == "narrator" and nxt.get("pid") == e.get("pid") and (nxt.get("text") or "")[:1].islower():
            remark = nxt["text"]
        elif prv.get("type") == "narrator" and (prv.get("text") or "").rstrip().endswith(":"):
            remark = re.split(r"(?<=[.!?…])\s", prv["text"].strip())[-1]
        verb = _SPEECH_VERB_RE.search(remark[:60]) if remark else None
        female = bool(verb and re.search(r"(ла|лась)$", verb.group(0)))
        e["speaker"] = UNKNOWN_FEMALE if female else UNKNOWN_SPEAKER
        e["gender"] = "female" if female else "male"

    # Несколько абзацев подряд одни реплики неизвестных без ремарок: это разговор двоих
    # («— Влетели в историю! / — Нет, с мозгами парень.»), чередуем двух собеседников
    run: List[int] = []
    for j, e in enumerate(script + [{}]):
        prev_pid = script[run[-1]].get("pid") if run else None
        if (e.get("type") == "dialogue" and e.get("speaker") == UNKNOWN_SPEAKER and not e.get("mind")
                and e.get("pid") is not None and e.get("pid") != prev_pid
                and (not run or run[-1] == j - 1)):
            run.append(j)
            continue
        if len(run) >= 2:
            for k, idx in enumerate(run):
                if k % 2:
                    script[idx]["speaker"] = UNKNOWN_SECOND
        run = [j] if (e.get("type") == "dialogue" and e.get("speaker") == UNKNOWN_SPEAKER
                      and not e.get("mind") and e.get("pid") is not None) else []


def continue_speakers(script: List[Dict]) -> int:
    """
    Правило пунктуации: «— Мм... — ворчал он, — протяни шейку!» Реплика со строчной буквы после
    ремарки, которая кончается запятой, продолжает речь того же говорящего. Модель иногда отдаёт
    такое продолжение собеседнику; исправляем без LLM. Возвращает число исправлений.
    То же внутри одного абзаца после ремарки в одну фразу: «— Прощайте, сударыня! — сказал он,
    подходя к ручке Маниловой. — Прощайте, почтеннейший друг!» (если у новой реплики нет своей
    ремарки вроде «— ответила она»).
    """
    from src.parser_txt import _SPEECH_VERB_RE
    n = 0
    for j in range(2, len(script)):
        e, remark, prev = script[j], script[j - 1], script[j - 2]
        if e.get("type") != "dialogue" or remark.get("type") != "narrator" or prev.get("type") != "dialogue":
            continue
        if bool(e.get("mind")) != bool(prev.get("mind")) or not prev.get("speaker"):
            continue
        body = (e.get("text") or "").lstrip("-—–«\"„ \t")
        rt = (remark.get("text") or "").strip()
        if not body or not rt or len(rt) > 200:
            continue
        comma = body[0].islower() and rt.endswith(",")
        pid = e.get("pid")
        nxt = script[j + 1] if j + 1 < len(script) else {}
        # Ремарка речи со строчной буквы («— поморщился художник.») относится к реплике перед ней, а речь
        # дальше в том же абзаце продолжает тот же человек, если у неё нет своей такой ремарки.
        # Нужен именно глагол речи в начале ремарки: в переводной фантастике между репликами двух
        # людей в одном абзаце часто стоит действие («— Это ты? — плоть отслоилась. — Да.»)
        nt = (nxt.get("text") or "").strip()
        verb = _SPEECH_VERB_RE.search(rt[:40])
        same_para = bool(pid is not None and pid == remark.get("pid") == prev.get("pid")
                         and rt[0].islower() and verb and len(rt[:verb.start()].split()) <= 2
                         and not re.search(r"[.!?…]\s+\S", rt)  # ремарка в одну фразу
                         and not (nxt.get("type") == "narrator" and nxt.get("pid") == pid and nt[:1].islower()))
        # «— ...умирали! — Тут он оборотился к Чичикову и прибавил еще: — Точно, очень многие.»
        # Только последняя фраза ремарки, и «он/она» в её начале: в «повторял он. Когда приходил
        # к нему мужик и говорил:» речь вводит мужик
        last = re.split(r"(?<=[.!?…])\s+", rt)[-1]
        pron = re.match(r"^(?:\S+\s+){0,2}?(он|она)\b", last, re.IGNORECASE)
        colon_same = (pid is not None and pid == remark.get("pid") == prev.get("pid") and rt.endswith(":")
                      and pron and ("female" if pron.group(1).lower() == "она" else "male") == (prev.get("gender") or "male"))
        if not (comma or same_para or colon_same):
            continue
        if e.get("speaker") != prev["speaker"]:
            e["speaker"] = prev["speaker"]
            e["gender"] = prev.get("gender") or e.get("gender")
            e["is_thought"] = bool(prev.get("is_thought"))
            n += 1
    return n


def _paragraphs(script: List[Dict]) -> List[Dict]:
    """Абзацы сценария подряд: {"idx": [индексы], "kind": "dlg"|"narr"|"break", "spk", "anch", "lines"}.
    dlg: в абзаце есть реплика вслух; anch: в абзаце есть и слова автора (ремарка), говорящий известен."""
    paras, cur = [], None
    for i, e in enumerate(script):
        pid = e.get("pid")
        if pid is None or e.get("type") == "chapter_title":
            cur = None
            paras.append({"idx": [i], "kind": "break"})
            continue
        if e.get("scene_start"):  # разрыв сцены: разговор до него и после не один и тот же
            cur = None
            paras.append({"idx": [], "kind": "break"})
        if cur is None or cur["pid"] != pid:
            cur = {"pid": pid, "idx": [], "kind": "narr"}
            paras.append(cur)
        cur["idx"].append(i)
    for p in paras:
        if p["kind"] == "break":
            continue
        d = [i for i in p["idx"] if script[i].get("type") == "dialogue"
             and not script[i].get("mind") and not script[i].get("is_thought")]
        if d:
            p.update(kind="dlg", spk=script[d[0]].get("speaker"), lines=d,
                     anch=any(script[i].get("type") != "dialogue" for i in p["idx"]))
    return paras


def fix_alternation(script: List[Dict]) -> List[Tuple[int, str, str]]:
    """
    Реплики без ремарок, где модель дала одному персонажу два абзаца подряд. Новый абзац с репликой
    без ремарки в русской прозе это смена говорящего, а Qwen на коротких репликах путается
    («— Сказать вам откровенно? / — Да! / — Я в восторге.» все три у рассказчика; «— Так вы
    полагаете?.. / — Я полагаю... / — А, если хорошо... — сказал Манилов» два абзаца Манилова).
    Повторный вопрос модели не помогает (проверено), поэтому чиним по чередованию, но осторожно:
    только в разговоре ровно двоих и только если замена не создаёт нового повтора; спорное
    («— Глуп, дяденька. / — Отпустите нас, дяденька.», третий участник) не трогаем.
    Возвращает список исправлений (индекс, было, стало).
    """
    ps = _paragraphs(script)
    changes: List[Tuple[int, str, str]] = []
    skip = {"Все", None, ""}

    def spk(k):
        return ps[k]["spk"] if 0 <= k < len(ps) and ps[k]["kind"] == "dlg" else None

    def run_bounds(k):
        a = b = k
        while a > 0 and ps[a - 1]["kind"] == "dlg":
            a -= 1
        while b + 1 < len(ps) and ps[b + 1]["kind"] == "dlg":
            b += 1
        return a, b

    def partner(k, s, a, b):
        """Единственный другой участник разговора рядом с абзацем k, иначе None."""
        others = {spk(x) for x in range(max(a, k - 4), min(b, k + 4) + 1)} - {s} - skip
        return others.pop() if len(others) == 1 else None

    def phase_segment(start, step, a, b, s, p):
        """Цепочка абзацев без ремарок от start в сторону step (до 8), где говорят только s и p по очереди.
        Возвращает её, если после смены s<->p в ней на обоих концах не будет повторов, иначе None."""
        seg, x = [], start
        while a <= x <= b and not ps[x]["anch"] and spk(x) in (s, p) and len(seg) < 8:
            if seg and spk(x) == spk(seg[-1]):
                break
            seg.append(x)
            x += step
        if len(seg) < 2:
            return None
        flipped = {y: (p if spk(y) == s else s) for y in seg}
        if any(flipped[seg[n]] == flipped[seg[n + 1]] for n in range(len(seg) - 1)):
            return None
        inner = start - step  # абзац по другую сторону от start (второй из пары S S)
        outer = x if a <= x <= b else None  # абзац за концом цепочки
        if spk(inner) == flipped[start]:
            return None
        if outer is not None and spk(outer) == flipped[seg[-1]]:
            return None
        return seg

    def set_spk(k, name):
        old = ps[k]["spk"]
        for i in ps[k]["lines"]:
            src = next((script[x] for x in range(len(script)) if script[x].get("speaker") == name
                        and script[x].get("type") == "dialogue"), None)
            script[i]["speaker"] = name
            if src and src.get("gender"):
                script[i]["gender"] = src["gender"]
        ps[k]["spk"] = name
        changes.append((ps[k]["lines"][0], old, name))

    k = 0
    while k < len(ps) - 1:
        s = spk(k)
        if s in skip or spk(k + 1) != s:
            k += 1
            continue
        a, b = run_bounds(k)
        # блок подряд одного говорящего [i..j]
        i, j = k, k + 1
        while spk(j + 1) == s:
            j += 1
        p = partner(k, s, a, b)
        implicit = [x for x in range(i, j + 1) if not ps[x]["anch"]]
        if p is None or not implicit:
            k = j + 1
            continue
        anchors = [x for x in range(i, j + 1) if ps[x]["anch"]]
        if not anchors:
            if j - i + 1 >= 3:
                # S S S -> S P S: меняем внутренние через один, концы не трогаем
                for x in range(i + 1, j, 2):
                    set_spk(x, p)
            else:
                # S S: меняем тот из двух, у кого сосед не P (иначе появится новый повтор)
                ok_i = spk(i - 1) != p
                ok_j = spk(j + 1) != p
                if ok_i != ok_j:
                    set_spk(i if ok_i else j, p)
                elif not ok_i:
                    # P S S P: одной заменой не починить, значит с одной стороны сбилась очерёдность
                    # всей цепочки реплик без ремарок (обычно после авторского абзаца). Меняем
                    # говорящих во всей цепочке, если так выходит ровно с одной стороны без новых повторов.
                    flips = [seg for seg in (phase_segment(i, -1, a, b, s, p), phase_segment(j, 1, a, b, s, p)) if seg]
                    if len(flips) == 1:
                        for y in flips[0]:
                            set_spk(y, p if spk(y) == s else s)
        elif len(anchors) == 1 and j - i + 1 == 2:
            # Реплика без ремарки рядом с репликой того же человека с ремаркой: переставляем
            # говорящих в отрезке без ремарок от неё (до 4 абзацев), чередуя от ремарки
            anc = anchors[0]
            step = -1 if anc == j else 1
            seq, x = [], anc + step
            while a <= x <= b and not ps[x]["anch"] and len(seq) < 4:
                seq.append(x)
                x += step
            edge = spk(x) if a <= x <= b else None  # соседний абзац с ремаркой за отрезком
            want = [p if n % 2 == 0 else s for n in range(len(seq))]
            # «— Кадар? — прорычал Кадин. / — Кадар.» и дальше авторский абзац: после реплики с
            # ремаркой одна реплика без ремарки чаще продолжение того же человека, такое не трогаем
            if step == 1 and len(seq) < 2:
                seq = []
            if seq and (edge is None or edge != want[-1]) and {spk(y) for y in seq} <= {s, p}:
                for y, w in zip(seq, want):
                    if spk(y) != w:
                        set_spk(y, w)
        k = j + 1
    return changes


_NEW_SPEAKER_HINT_RE = re.compile(
    r"вокс|раци|связ[ьи]|передач|чужим голосом|кто-то|вош[её]л|вошла|подош[её]л|подошла|"
    r"открыл[аи]?\s+дверь|выкрикнул\w*\s+из|послышался\s+голос",
    re.IGNORECASE,
)


def _speaker_mentioned(spk: str, text: str, roster: Optional["Roster"]) -> bool:
    if not text or not spk:
        return False
    if roster is not None and spk in roster.present(text):
        return True
    low = _key(text)
    for tok in spk.split():
        kt = _key(tok)
        if kt in GENERIC_EPITHETS or len(kt) < 4:
            continue
        stem = kt[:-1] if len(kt) > 5 else kt
        if _is_proper(tok) and re.search(rf"(?<!\w){re.escape(stem)}", low):
            return True
    return False


def stabilize_two_party_scenes(script: List[Dict], roster: Optional["Roster"] = None) -> List[Tuple[int, str, str]]:
    """Сглаживает случайные 1-2-абзацные перескоки говорящего C внутри непрерывного диалога пары A <-> B.
    Пример: в прологе Магнус и Легионер чередуются 20 реплик подряд, и в середине на 1-2 реплики без
    упоминания нового имени вклинивается третий персонаж (из-за ремарки «отозвался легионер»)."""
    ps = _paragraphs(script)
    changes: List[Tuple[int, str, str]] = []
    skip = {"Все", None, ""}

    # Разбиваем абзацы на сцены по заголовкам глав и scene_start
    scenes: List[List[int]] = []
    cur_scene: List[int] = []
    for idx, p in enumerate(ps):
        if p["kind"] == "break":
            if cur_scene:
                scenes.append(cur_scene)
                cur_scene = []
            continue
        if p["kind"] == "dlg":
            cur_scene.append(idx)
    if cur_scene:
        scenes.append(cur_scene)

    def _gender_of(name: str) -> Optional[str]:
        if roster is not None and name in roster.chars and roster.chars[name].get("gender"):
            return roster.chars[name]["gender"]
        for e in script:
            if e.get("type") == "dialogue" and e.get("speaker") == name and e.get("gender"):
                return e["gender"]
        return None

    for dlg_idxs in scenes:
        if len(dlg_idxs) < 5:
            continue
        counts: Dict[str, int] = {}
        for p_idx in dlg_idxs:
            s = ps[p_idx]["spk"]
            if s not in skip:
                counts[s] = counts.get(s, 0) + 1
        pos = 2
        while pos <= len(dlg_idxs) - 3:
            c_spk = ps[dlg_idxs[pos]]["spk"]
            if c_spk in skip:
                pos += 1
                continue
            end_pos = pos
            while end_pos + 1 < len(dlg_idxs) - 2 and ps[dlg_idxs[end_pos + 1]]["spk"] == c_spk:
                end_pos += 1
            run_len = end_pos - pos + 1
            if run_len > 2:
                pos = end_pos + 1
                continue
            prev1 = ps[dlg_idxs[pos - 1]]["spk"]
            prev2 = ps[dlg_idxs[pos - 2]]["spk"]
            next1 = ps[dlg_idxs[end_pos + 1]]["spk"]
            next2 = ps[dlg_idxs[end_pos + 2]]["spk"]
            # Жёсткий паттерн: B -> A -> C (1..2) -> A -> B, где A != B и B уже закреплён в сцене
            if (
                prev1 == next1
                and prev2 == next2
                and prev1 not in skip
                and prev2 not in skip
                and prev1 != prev2
                and c_spk not in (prev1, prev2)
                and counts.get(prev2, 0) >= 2
            ):
                b_spk = prev2
                g_b, g_c = _gender_of(b_spk), _gender_of(c_spk)
                if g_b and g_c and g_b != g_c:
                    pos = end_pos + 1
                    continue
                lo_line = max(0, ps[dlg_idxs[pos]]["lines"][0] - 2)
                hi_line = min(len(script), ps[dlg_idxs[end_pos]]["lines"][-1] + 3)
                narr_ctx = " ".join(
                    script[k].get("text", "")
                    for k in range(lo_line, hi_line)
                    if script[k].get("type") != "dialogue"
                )
                if not _speaker_mentioned(c_spk, narr_ctx, roster) and not _NEW_SPEAKER_HINT_RE.search(narr_ctx):
                    for q in range(pos, end_pos + 1):
                        p_obj = ps[dlg_idxs[q]]
                        for li in p_obj["lines"]:
                            script[li]["speaker"] = b_spk
                            if g_b:
                                script[li]["gender"] = g_b
                        p_obj["spk"] = b_spk
                        changes.append((p_obj["lines"][0], c_spk, b_spk))
                    counts[b_spk] = counts.get(b_spk, 0) + run_len
            pos = end_pos + 1
    return changes



_NAMESAKE_CUE_RE = re.compile(
    r"(?:так\s+же\s+зовут|носишь\s+[^.!?]{0,40}\s+имя|т[её]зк\w*|идентифицировал\s+как\s+[А-ЯЁ]|однофамил)",
    re.IGNORECASE,
)
_FACTION_WORDS_RE = re.compile(
    r"\b(кустоди\w*|кустодес|инквизитор\w*|страж\w*|летопис\w*|волк\w*|сестр\w*|демон\w*|орк\w*|эльдар\w*)\b",
    re.IGNORECASE,
)


def _detect_book_namesakes(script: List[Dict]) -> Dict[str, List[str]]:
    """Находит тёзок в секции «Действующие лица» («Амон - капитан...» и «Амон - страж-кустодий»)."""
    seen: Dict[str, List[str]] = {}
    for e in script[:250]:
        if e.get("type") != "narrator":
            continue
        t = (e.get("text") or "").strip()
        m = re.match(r"^([А-ЯЁ][а-яё]+)\s*[\u2014\u2013\-]\s*(.{4,120})$", t)
        if m:
            nm, desc = m.group(1), m.group(2).strip()
            k = _key(nm)
            if _is_proper(nm) and k not in GENERIC_EPITHETS:
                lst = seen.setdefault(k, [])
                if desc not in lst:
                    lst.append(desc)
    return {k: v for k, v in seen.items() if len(v) >= 2}


def _scene_namesake_warnings(chunk_text: str, roster: "Roster", book_namesakes: Dict[str, List[str]]) -> List[str]:
    """Если в текущей сцене упоминается известный персонаж в контексте тёзки или иной фракции,
    помечает имя как спорное (ambiguous_aliases) и возвращает подсказки для LLM."""
    warnings = []
    has_cue = bool(_NAMESAKE_CUE_RE.search(chunk_text))
    factions = {m.group(1).lower() for m in _FACTION_WORDS_RE.finditer(chunk_text)}
    for canon, info in list(roster.chars.items()):
        base, qual = roster._split_qualifier(canon)
        toks = [t for t in base.split() if _is_proper(t)]
        if not toks:
            continue
        first = toks[0]
        k = _key(first)
        if len(k) < 3:
            continue
        stem = re.escape(first[:max(3, len(first) - 1)])
        if not re.search(rf"(?<![А-Яа-яЁё]){stem}[а-яё]*", chunk_text):
            continue
        al_blob = " ".join(_key(a) for a in info["aliases"]) + " " + qual
        trigger = False
        reason = ""
        if k in book_namesakes:
            trigger = True
            reason = "; ".join(book_namesakes[k][:3])
        elif has_cue:
            trigger = True
            reason = "в тексте прямо указано, что это тёзка уже известного персонажа"
        elif factions and info["aliases"]:
            for sent in re.split(r"[.!?\n]+", chunk_text):
                if re.search(rf"(?<![А-Яа-яЁё]){stem}[а-яё]*", sent):
                    sf = [m.group(1).lower() for m in _FACTION_WORDS_RE.finditer(sent)]
                    new_f = [w for w in sf if w[:5] not in al_blob]
                    if new_f:
                        trigger = True
                        reason = f"в сцене названа другая роль/фракция ({new_f[0]}), отличная от «{', '.join(sorted(info['aliases'])[:2])}»"
                        break
        if trigger:
            roster.ambiguous_aliases.add(k)
            if k in roster.alias:
                del roster.alias[k]
            al_str = ", ".join(sorted(info["aliases"])[:2]) or canon
            warnings.append(
                f"ВНИМАНИЕ (ТЁЗКИ): в сцене может действовать ДРУГОЙ персонаж по имени «{first}» "
                f"(НЕ прежний «{canon}: {al_str}»; признак: {reason}). "
                f"Если это другой персонаж, обязательно назови его с уточнением в скобках (например, «{first} (Кустодес)») "
                f"и используй это имя с уточнением для ВСЕХ его реплик в этом фрагменте!"
            )
    return warnings

def refine_dialogues(
    script: List[Dict],
    mode: str = "hybrid",
    progress_callback=None,
    book_aliases: Optional[Dict[str, str]] = None,
    series_chars: Optional[Dict[str, Dict]] = None,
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
    roster = Roster(book_aliases, series_chars)
    book_namesakes = _detect_book_namesakes(script)
    report(f"  [LLM] Разметка говорящих через Qwen: {len(chunks)} фрагментов, "
           f"{sum(1 for e in script if e.get('type') == 'dialogue')} реплик"
           + (f", персонажей серии: {len(series_chars)}" if series_chars else ""))

    t0 = time.time()
    failed = 0
    for k, (start, end) in enumerate(chunks, 1):
        ctx_from = start
        ctx_chars = 0
        # 0.9: контекст длиннее (было 5 строк / 900 знаков): по нему модель видит, кто с кем говорит
        ctx_lines = getattr(config, "LLM_CONTEXT_LINES", 12)
        ctx_limit = getattr(config, "LLM_CONTEXT_CHARS", 2500)
        while ctx_from > 0 and ctx_chars < ctx_limit and start - ctx_from < ctx_lines:
            ctx_from -= 1
            ctx_chars += len(script[ctx_from].get("text", ""))
            if script[ctx_from].get("type") == "chapter_title":
                break

        lines = []
        for j in range(ctx_from, start):
            e = script[j]
            if e.get("scene_start") and j > ctx_from:
                lines.append(SCENE_MARK)
            who = f" ({e.get('speaker')}{', мысль' if e.get('is_thought') else ''})" if e.get("type") == "dialogue" else ""
            lines.append(f"{j}|КОНТЕКСТ{who}|{_line_text(e, 300)}")
        targets = []
        for j in range(start, end):
            e = script[j]
            if e.get("scene_start") and j > ctx_from:
                lines.append(SCENE_MARK)
            # «~»: строка продолжает абзац предыдущей строки (модель видит, где новый абзац)
            same = "~" if j > 0 and e.get("pid") is not None and script[j - 1].get("pid") == e.get("pid") else ""
            if _is_target(e):
                targets.append(j)
                lines.append(f"{j}|{same}{_line_type(e)}|{_line_text(e, 1200)}")
            else:
                lines.append(f"{j}|{same}{_line_type(e)}|{_line_text(e, 700)}")
        # Строки после фрагмента: ремарка к последней реплике часто стоит после неё
        for j in range(end, min(end + 2, len(script))):
            if script[j].get("type") == "chapter_title" or script[j].get("scene_start"):
                break
            lines.append(f"{j}|ДАЛЕЕ|{_line_text(script[j], 300)}")

        user = f"Известные персонажи: {roster.describe()}\n\n"
        if getattr(config, "LLM_SCENE_HINT", True):
            # Кто упомянут в сцене: модель меньше отдаёт реплики главному герою, которого в сцене нет
            # Только слова автора: в репликах часто говорят о тех, кого в сцене нет («Ариман потерпел неудачу»)
            # Сцена: от последнего разрыва сцены перед фрагментом до первого разрыва после него
            h_from = max([j for j in range(ctx_from + 1, start + 1) if script[j].get("scene_start")] or [ctx_from])
            h_to = end
            while h_to < min(end + 3, len(script)) and not script[h_to].get("scene_start"):
                h_to += 1
            here = roster.present(" ".join(script[j].get("text", "") for j in range(h_from, h_to)
                                           if script[j].get("type") != "dialogue"))
            if here:
                user += f"В авторском тексте сцены названы: {', '.join(here)}\n\n"
        chunk_all_text = "\n".join(script[j].get("text", "") for j in range(start, end))
        ns_warns = _scene_namesake_warnings(chunk_all_text, roster, book_namesakes)
        if ns_warns:
            user += "\n".join(ns_warns) + "\n\n"
        user += ("Фрагмент:\n" + "\n".join(lines)
                 + f"\n\nНужно разметить строки: {', '.join(map(str, targets))}")
        try:
            ans = client.chat_json(SYSTEM_PROMPT, user, max_tokens=min(2500, 300 + 30 * len(targets)),
                                   thinking=getattr(config, "LLM_THINKING", False))
            # Отсеиваем выдуманных спикеров, взятых моделью из первого слова самой реплики («Неприкасаемые»)
            # когда такое слово НЕ встречается в авторских ремарках этого фрагмента и не известно заранее
            pre_known = set(roster.chars.keys())
            narr_blob = " ".join(script[j].get("text", "") for j in range(start, end) if script[j].get("type") == "narrator").lower()
            first_quote_words = set()
            for j in targets:
                m_fw = re.match(r'^[\s«"\-\u2014\u2013]*([А-ЯЁ][а-яё]{3,})(?=[,!?\.»\s]|$)', script[j].get("text", ""))
                if m_fw:
                    first_quote_words.add(_key(m_fw.group(1)))

            def _is_quote_word_hallucination(nm: str) -> bool:
                k_nm = _key(nm)
                if not k_nm or " " in nm.strip() or nm in pre_known or k_nm in roster.alias:
                    return False
                if k_nm not in first_quote_words:
                    return False
                # Если слово не стоит как имя в ремарке («сказал X» / «ответил X»), это ложный спикер из текста реплики
                if not re.search(rf"(?:сказал|ответил|спросил|произн[её]с|добавил|пояснил|крикнул|шепнул|подумал|послал)\w*\s+{re.escape(k_nm[:max(4, len(k_nm)-2)])}", narr_blob):
                    return True
                return False

            for c in ans.get("characters") or []:
                if isinstance(c, dict) and c.get("name"):
                    cname = str(c["name"]).strip()
                    if _is_quote_word_hallucination(cname):
                        continue
                    roster.add(cname, c.get("gender"), c.get("aliases") or [])
            speakers = {}
            for k_sp, v_sp in (ans.get("speakers") or {}).items():
                if v_sp is not None and _is_quote_word_hallucination(str(v_sp)):
                    speakers[k_sp] = UNKNOWN_SPEAKER
                else:
                    speakers[k_sp] = v_sp
            thoughts = set()
            for t in ans.get("thoughts") or []:
                try:
                    thoughts.add(int(t))
                except (TypeError, ValueError):
                    pass
            # Сначала убираем из вариантов имени обращения, стоящие в собственных репликах персонажа
            for j in targets:
                name = speakers.get(str(j))
                canon = roster.resolve(str(name)) if name is not None else None
                if canon and canon != UNKNOWN_SPEAKER:
                    for a in roster.drop_vocatives(canon, script[j].get("text", "")):
                        report(f"  [LLM] «{a}» это обращение в репликах персонажа {canon}, а не его имя: убрано")
            for j in targets:
                name = speakers.get(str(j))
                e = script[j]
                if name is None:
                    continue
                canon = roster.resolve(str(name))
                if canon is None:  # модель считает, что это слова автора
                    if e.get("type") == "dialogue" and not e.get("mind"):
                        e.update({"type": "narrator", "speaker": "narrator", "gender": "male", "is_thought": False})
                    continue
                if canon != UNKNOWN_SPEAKER and canon not in roster.chars:
                    roster.add(canon, None, [])
                e["speaker"] = canon
                e["is_thought"] = bool(e.get("is_thought") or e.get("mind") or j in thoughts)
                if canon in roster.chars:
                    roster.chars[canon]["lines"] += 1
                    e["gender"] = roster.chars[canon]["gender"] or e.get("gender") or "male"
        except Exception as ex:
            failed += 1
            report(f"  [LLM] Фрагмент {k}: ошибка, остаётся разметка парсера ({str(ex)[:120]})")

        elapsed = time.time() - t0
        eta = elapsed / k * (len(chunks) - k)
        report(f"  [LLM] Разметка {k}/{len(chunks)} фрагментов, осталось ~{int(eta // 60)} мин {int(eta % 60)} с")

    # Реплики, которые модель пропустила: имя от эвристики оставляем, только если это известный персонаж
    # (иначе в книге появляются «Света» из «света» и «Твой» со своими голосами)
    if failed < len(chunks):
        for e in script:
            if e.get("type") == "dialogue" and e.get("speaker") not in roster.chars and e.get("speaker") != UNKNOWN_SPEAKER:
                canon = roster.resolve(e.get("speaker") or "")
                e["speaker"] = canon if canon in roster.chars else UNKNOWN_SPEAKER
                if e["speaker"] in roster.chars:
                    roster.chars[e["speaker"]]["lines"] += 1

    named = explicit_speakers(script, roster)
    if named:
        report(f"  [LLM] Реплики отданы персонажу, названному в ремарке («отвечал Манилов»): {named}")
    hero = first_person_hero(script, roster)
    if hero:
        if hero not in roster.chars:
            roster.add(hero, None, [])
        moved = 0
        for e in script:
            if e.get("type") == "dialogue" and e.get("speaker") == FIRST_PERSON:
                e["speaker"] = hero
                moved += 1
        roster.chars[hero]["lines"] += moved
        report(f"  [LLM] Рассказчик от первого лица: {hero}, его реплик «Я»: {moved}")
    fixed = continue_speakers(script)
    if fixed:
        report(f"  [LLM] Продолжения реплик после ремарки отданы тому же говорящему: {fixed}")
    if failed < len(chunks):
        alt = fix_alternation(script)
        if alt:
            report(f"  [LLM] Реплики без ремарок переставлены по чередованию: {len(alt)}")
        stab = stabilize_two_party_scenes(script, roster)
        if stab:
            report(f"  [LLM] Сглажены случайные перескоки говорящего в диалоге двоих: {len(stab)}")
    unknown_genders(script)

    # Пересчитываем точное число реплик после explicit_speakers / continue_speakers / fix_alternation
    for info in roster.chars.values():
        info["lines"] = 0
    for e in script:
        if e.get("type") == "dialogue" and e.get("speaker") in roster.chars:
            roster.chars[e["speaker"]]["lines"] += 1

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
