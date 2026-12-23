"""
Классификация типажей (ролей) персонажей книги для автокастинга голосов.
1. Быстрые правила по имени и алиасам персонажа.
2. Опциональный 1 короткий запрос к локальной LLM (в режиме hybrid), чтобы уточнить
   неявные типажи по первой реплике и контексту.
"""
import re
import time
from typing import Dict, List, Optional

CHARACTER_ROLES = ("human", "warrior", "ork", "robot", "elder_witch", "demon")
SKIP_SPEAKERS = {
    "narrator", "Рассказчик", "Собеседник", "Собеседница", "Второй собеседник", "Я", "Все"
}

# Приоритет проверки: специфичные существа выше общего warrior
_ROLE_PATTERNS = [
    ("ork", re.compile(
        r"\b(орк\w*|гретчин\w*|гоблин\w*|сн[оа]тл\w*|сквиг\w*|варбосс\w*|ноб\w*|"
        r"мекбо\w*|бойз\w*|тролль\w*|огр\w*|супермутант\w*|великан\w*|шрек\w*|макари)\b",
        re.IGNORECASE,
    )),
    ("robot", re.compile(
        r"\b(сервитор\w*|робот\w*|киборг\w*|андроид\w*|автоматон\w*|машинн\w*\s+дух|"
        r"дух\s+машины|когитатор\w*|дредноут\w*|некрон\w*|техножрец\w*|технодесант\w*|"
        r"магос\w*|адепт\w*\s+механикус|механикус|титан\w*|принцепс\w*|джарвис\w*|"
        r"искусственн\w*\s+интеллект|ии|бот\w*)\b",
        re.IGNORECASE,
    )),
    ("elder_witch", re.compile(
        r"\b(ведьм\w*|колдунь\w*|знахарк\w*|старух\w*|бабк\w*|бабушк\w*|старик\w*|"
        r"старец\w*|дед\w*|гном\w*|дварф\w*|друид\w*|мышовур\w*|отшельник\w*)\b",
        re.IGNORECASE,
    )),
    ("demon", re.compile(
        r"\b(демон\w*|даймон\w*|бес\w*|упыр\w*|вампир\w*|нежит\w*|мертвец\w*|личи?\w*|"
        r"зомби|скелет\w*|призрак\w*|культист\w*|еретик\w*|т[её]мн\w*\s+эльдар\w*|"
        r"хаосит\w*|архаон\w*|смерть|чудовищ\w*|монстр\w*|тварь\w*|зверь\w*|нивеллен\w*)\b",
        re.IGNORECASE,
    )),
    ("warrior", re.compile(
        r"\b(комиссар\w*|космодесант\w*|астартес|сержант\w*|офицер\w*|капитан\w*|"
        r"лейтенант\w*|генерал\w*|майор\w*|полковник\w*|маршал\w*|адмирал\w*|"
        r"командор\w*|командир\w*|магистр\w*|примарх\w*|инквизитор\w*|капеллан\w*|"
        r"библиарий|апотекарий|сестр\w*\s+битвы|гвардеец\w*|гвардейц\w*|солдат\w*|"
        r"воин\w*|рыцар\w*|паладин\w*|ведьмак\w*|геральт\w*|воинств\w*|центурион\w*|"
        r"легионер\w*|ветеран\w*|снайпер\w*|штурмовик\w*|телохранител\w*)\b",
        re.IGNORECASE,
    )),
]


def detect_role_by_rules(name: str, aliases: Optional[List[str]] = None) -> str:
    """Определяет роль персонажа только по его имени и алиасам (высокая точность)."""
    parts = [str(name or "")]
    for a in aliases or []:
        if a:
            parts.append(str(a))
    hay = " | ".join(parts)
    for role, pat in _ROLE_PATTERNS:
        if pat.search(hay):
            return role
    return "human"


def _sample_card(spk: str, script: List[Dict], roster: Optional[Dict]) -> Dict:
    info = (roster or {}).get(spk) or {}
    gender = info.get("gender") or ""
    aliases = list(info.get("aliases") or [])[:4]
    line = ""
    context = ""
    for i, e in enumerate(script):
        if e.get("type") == "dialogue" and e.get("speaker") == spk:
            if not gender:
                gender = e.get("gender") or "male"
            txt = (e.get("text") or "").strip()
            if txt and not line:
                line = txt[:110]
            if not context:
                for j in (i - 1, i + 1):
                    if 0 <= j < len(script) and script[j].get("type") == "narrator":
                        nt = (script[j].get("text") or "").strip()
                        if nt and spk.split()[0].lower() in nt.lower():
                            context = nt[:140]
                            break
            if line and context:
                break
    return {
        "name": spk,
        "gender": gender or "male",
        "aliases": aliases,
        "line": line,
        "context": context,
    }


def classify_characters(
    script: List[Dict],
    roster: Optional[Dict] = None,
    use_llm: bool = True,
    progress_callback=None,
) -> Dict[str, str]:
    """Возвращает {speaker: role} для диалоговых персонажей книги."""
    counts: Dict[str, int] = {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or ""
            if spk and spk not in SKIP_SPEAKERS:
                counts[spk] = counts.get(spk, 0) + 1
    if not counts:
        return {}

    ordered = [s for s, _n in sorted(counts.items(), key=lambda kv: -kv[1])]
    roles: Dict[str, str] = {}
    for spk in ordered:
        aliases = ((roster or {}).get(spk) or {}).get("aliases") or []
        roles[spk] = detect_role_by_rules(spk, aliases)

    if use_llm:
        try:
            from src.llm_dialog_tagger import LLMClient
            client = LLMClient()
            if client.available():
                t0 = time.time()
                # До 40 персонажей: сначала все с не-очевидной ролью, но главные всегда включены
                target = ordered[:40]
                lines_txt = []
                for spk in target:
                    card = _sample_card(spk, script, roster)
                    bits = [f"{card['name']} ({'м' if card['gender'] == 'male' else 'ж'})"]
                    if card["aliases"]:
                        bits.append("также: " + ", ".join(card["aliases"]))
                    if card["line"]:
                        bits.append(f"реплика: «{card['line']}»")
                    if card["context"]:
                        bits.append(f"контекст: {card['context']}")
                    lines_txt.append("- " + "; ".join(bits))

                system = (
                    "Ты определяешь голосовой типаж (роль) каждого персонажа книги для автокастинга. "
                    "Доступные роли: human, warrior, ork, robot, elder_witch, demon. "
                    "Правила: по умолчанию ставь human. Ставь спецроль только если персонаж явно относится к ней: "
                    "ork (орк, гретчин, гоблин, тролль, великан), "
                    "robot (робот, сервитор, техножрец, некрон, киборг, ИИ), "
                    "elder_witch (старик, старуха, ведьма, гном, друид), "
                    "demon (демон, нежить, чудовище, культист Хаоса, темный эльдар), "
                    "warrior (военный командир, комиссар, офицер, космодесантник, солдат, рыцарь, ведьмак). "
                    "Верни строго JSON: {\"roles\": {\"Имя\": \"роль\", ...}}."
                )
                user = "Персонажи книги:\n" + "\n".join(lines_txt)
                data = client.chat_json(system, user, max_tokens=1000, thinking=False)
                llm_roles = data.get("roles") if isinstance(data, dict) else None
                if isinstance(llm_roles, dict):
                    updated = 0
                    for spk, r in llm_roles.items():
                        r = str(r or "").strip().lower()
                        if spk in roles and r in CHARACTER_ROLES:
                            # Явная роль существа из имени/алиасов приоритетнее LLM
                            if roles[spk] in ("ork", "robot", "elder_witch", "demon"):
                                continue
                            if roles[spk] != r:
                                roles[spk] = r
                                updated += 1
                    spec = sum(1 for r in roles.values() if r != "human")
                    if progress_callback:
                        progress_callback(
                            "roles",
                            f"  Типажи персонажей (LLM за {time.time() - t0:.1f} с): спецролей {spec} из {len(roles)} (уточнено: {updated})",
                        )
        except Exception as e:
            if progress_callback:
                progress_callback("roles", f"  [Типажи] LLM недоступна, оставлены правила по именам: {e}")

    return roles
