"""
Lenin Audio Books 0.8: общий состав персонажей и голосов для серии книг.

Серия: рассказы и книги одного цикла («Ариман: Все — прах», «Ариман: Изгнанник»...).
Файл data/series/<серия>.json хранит каждого персонажа серии: пол, варианты имени, голос.
При разметке новой книги серии:
  1. LLM получает известных персонажей серии и называет их так же (Ариман, а не «Азек Ариман»);
  2. персонажи серии получают свои прежние голоса, новым достаются свободные;
  3. новые персонажи и голоса дописываются в файл серии.
Ручная смена голоса в вебе или боте тоже записывается в серию.

Серия определяется так: явно заданная (--series, поле в вебе, /series в боте), иначе
<sequence> из FB2 (кроме общих вроде «Warhammer 40000»), иначе начало названия до двоеточия
(«Ариман: Все — прах» -> «Ариман»).
"""
import fcntl
import json
import os
import re
import time
from contextlib import contextmanager
from typing import Dict, List, Optional

import config

SERIES_DIR = os.path.join(config.DATA_DIR, "series")

# Слишком общие «серии» из FB2: вселенные и издательские циклы, а не цикл про одних героев
GENERIC_SEQUENCES = re.compile(
    r"warhammer|вархаммер|horus heresy|ересь хоруса|black library|renegades|ренегаты|"
    r"фантастика|фэнтези|детектив|боевик|роман|серия|коллекция|библиотека|антология|сборник|"
    r"^\W*\d+\W*$",
    re.IGNORECASE,
)


def slug(name: str) -> str:
    s = re.sub(r"[^\w\- ]+", "", (name or "").strip().lower().replace("ё", "е"))
    return re.sub(r"\s+", "_", s)[:80]


def _is_first_name(word: str) -> bool:
    try:
        import pymorphy3
        return any("Name" in p.tag for p in pymorphy3.MorphAnalyzer().parse(word))
    except Exception:
        return False


def detect(title: str = "", author: str = "", sequences: Optional[List[str]] = None, explicit: str = "") -> str:
    """Имя серии или '' (книга сама по себе)."""
    if explicit and explicit.strip():
        return explicit.strip()
    for seq in sequences or []:
        if seq and not GENERIC_SEQUENCES.search(seq):
            return seq.strip()
    title = re.sub(r"\s+", " ", title or "").strip()
    if ":" in title:
        head = title.split(":", 1)[0]
        # «Джон Френч Ариман: Гончие гнева» -> «Ариман»
        for part in re.split(r"[\s\-–—,]+", author or ""):
            if len(part) > 2:
                head = re.sub(rf"\b{re.escape(part)}\b", " ", head, flags=re.IGNORECASE)
        head = re.sub(r"\s+", " ", head).strip(" -–—.")
        words = head.split()
        if len(words) >= 3 and _is_first_name(words[0]):  # «Джон Френч Ариман», автор не указан
            head = " ".join(words[2:])
        if head and len(head.split()) <= 3 and not GENERIC_SEQUENCES.search(head) and re.search(r"[A-Za-zА-Яа-яЁё]", head):
            return head
    return ""


def path(name: str) -> str:
    return os.path.join(SERIES_DIR, slug(name) + ".json")


def load(name: str) -> Dict:
    p = path(name)
    if name and os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            data.setdefault("characters", {})
            return data
        except Exception:
            pass
    return {"name": name, "characters": {}, "books": []}


@contextmanager
def _locked(name: str):
    os.makedirs(SERIES_DIR, exist_ok=True)
    with open(path(name) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _save(name: str, data: Dict) -> None:
    tmp = path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path(name))


def known_characters(name: str) -> Dict[str, Dict]:
    """{имя: {gender, aliases, voice}} для подсказки LLM и раздачи голосов."""
    return load(name).get("characters", {}) if name else {}


def fixed_voices(name: str) -> Dict[str, str]:
    return {n: c["voice"] for n, c in known_characters(name).items() if c.get("voice")}


def update(name: str, book: str, script: List[Dict], roster: Optional[Dict] = None, force_voices: bool = False) -> int:
    """Дописывает персонажей книги и их голоса в серию. Возвращает число новых персонажей."""
    if not name:
        return 0
    with _locked(name):
        data = load(name)
        chars = data["characters"]
        new = 0
        counts: Dict[str, int] = {}
        for e in script:
            if e.get("type") == "dialogue" and e.get("speaker") and e.get("speaker") != "narrator":
                counts[e["speaker"]] = counts.get(e["speaker"], 0) + 1
        from src.llm_dialog_tagger import GENERIC_EPITHETS, _is_proper, _key
        for spk, n in counts.items():
            # «Собеседник», «Я» и общие ролевые имена («Легионер», «Воин», «Солдат») в каждой книге свои
            if spk in ("Собеседник", "Собеседница", "Второй собеседник", "Я", "Все") or _key(spk) in GENERIC_EPITHETS:
                continue
            entry = next((e for e in script if e.get("type") == "dialogue" and e.get("speaker") == spk), {})
            c = chars.get(spk)
            if c is None:
                c = chars[spk] = {"gender": entry.get("gender") or "male", "aliases": [], "voice": entry.get("voice"), "lines": 0, "books": []}
                new += 1
            c["lines"] = c.get("lines", 0) + n
            cur_v = c.get("voice")
            new_v = entry.get("voice")
            if new_v:
                cur_info = config.VOICE_CATALOG.get(cur_v) if cur_v else None
                new_info = config.VOICE_CATALOG.get(new_v)
                is_silero_upgrade = bool(
                    cur_info and new_info
                    and cur_info.get("subgroup") in ("silero", "silero_cis")
                    and new_info.get("subgroup") not in ("silero", "silero_cis")
                )
                is_canon = str(entry.get("cast_reason") or "").startswith("канон вселенной")
                if force_voices or not cur_v or cur_v not in config.VOICE_CATALOG or is_silero_upgrade or is_canon:
                    c["voice"] = new_v
            info = (roster or {}).get(spk) or {}
            # В серию только имена собственные: «Брат» или «Воин» в другой книге может быть кем угодно
            proper = {a for a in info.get("aliases", []) if any(_is_proper(t) for t in a.split())}
            c["aliases"] = sorted(set(c.get("aliases", [])) | proper)
            b = os.path.basename(book)
            if b not in c.setdefault("books", []):
                c["books"].append(b)
        b = os.path.basename(book)
        if b not in data.setdefault("books", []):
            data["books"].append(b)
        data["name"] = name
        data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save(name, data)
    return new


def set_voice(name: str, character: str, voice: str) -> bool:
    """Ручная смена голоса персонажа: запоминаем для всей серии."""
    from src.llm_dialog_tagger import GENERIC_EPITHETS, _key
    if (
        not name or not character
        or character in ("narrator", "Рассказчик", "Собеседник", "Собеседница", "Второй собеседник", "Я", "Все")
        or _key(character) in GENERIC_EPITHETS
    ):
        return False
    with _locked(name):
        data = load(name)
        c = data["characters"].get(character)
        if c is None:
            return False
        c["voice"] = voice
        _save(name, data)
    return True


# ─── Серия конкретной книги (запоминается при разметке) ─────────────────

def meta_path(book: str) -> str:
    return os.path.join(config.OUTPUT_DIR, os.path.splitext(os.path.basename(book))[0] + "_meta.json")


def save_book_series(book: str, name: str) -> None:
    with open(meta_path(book), "w", encoding="utf-8") as f:
        json.dump({"series": name}, f, ensure_ascii=False)


def book_series(book: str) -> str:
    try:
        with open(meta_path(book), "r", encoding="utf-8") as f:
            return json.load(f).get("series", "")
    except Exception:
        return ""


def list_series() -> List[Dict]:
    out = []
    if os.path.isdir(SERIES_DIR):
        for fn in sorted(os.listdir(SERIES_DIR)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(SERIES_DIR, fn), "r", encoding="utf-8") as f:
                        d = json.load(f)
                    s = fn[:-5]
                    out.append({
                        "name": d.get("name", s),
                        "slug": s,
                        "characters": len(d.get("characters", {})),
                        "books": len(d.get("books", [])),
                        "has_stress": os.path.exists(os.path.join(SERIES_DIR, s + ".stress.txt")),
                    })
                except Exception:
                    pass
    return out


def delete_series(name_or_slug: str, delete_stress: bool = True) -> Dict:
    """Удаляет конфиг серии (и при delete_stress=True словарь ударений серии). Книги и сценарии не трогает."""
    s = slug(name_or_slug)
    if not s:
        return {"ok": False, "error": "Некорректное имя серии"}
    base_dir = os.path.abspath(SERIES_DIR)
    json_p = os.path.abspath(os.path.join(base_dir, s + ".json"))
    stress_p = os.path.abspath(os.path.join(base_dir, s + ".stress.txt"))
    lock_p = os.path.abspath(os.path.join(base_dir, s + ".json.lock"))
    if os.path.dirname(json_p) != base_dir or os.path.dirname(stress_p) != base_dir:
        return {"ok": False, "error": "Недопустимый путь серии"}
    has_json = os.path.exists(json_p)
    has_stress = delete_stress and os.path.exists(stress_p)
    if not has_json and not has_stress:
        return {"ok": False, "error": "Серия не найдена"}
    deleted: List[str] = []
    with _locked(s):
        if os.path.exists(json_p):
            os.remove(json_p)
            deleted.append(os.path.basename(json_p))
        if delete_stress and os.path.exists(stress_p):
            os.remove(stress_p)
            deleted.append(os.path.basename(stress_p))
    try:
        if os.path.exists(lock_p):
            os.remove(lock_p)
    except OSError:
        pass
    return {"ok": True, "slug": s, "deleted": deleted}
