"""
Классификация типажей (ролей) персонажей книги для автокастинга голосов.
1. Быстрые правила по имени и алиасам персонажа.
2. Опциональный 1 короткий запрос к локальной LLM (в режиме hybrid), чтобы уточнить
   неявные типажи по первой реплике и контексту.
"""
import re
import time
from typing import Dict, List, Optional, Tuple

import config

CHARACTER_ROLES = ("human", "warrior", "ork", "robot", "elder_witch", "demon")

_TRAIT_PATTERNS = [
    ("аристократ", re.compile(r"\b(граф\w*|графин\w*|княз\w*|княги\w*|барон\w*|герцог\w*|маркиз\w*|лорд\w*|леди|дворян\w*|аристократ\w*|корол\w*|принц\w*|цар\w*|вельмож\w*|помещ\w*|господ\w*)\b", re.I)),
    ("чиновник", re.compile(r"\b(чиновник\w*|надзирател\w*|полицмейст\w*|городов\w*|судь\w*|прокурор\w*|министр\w*|секретар\w*|начальник\w*|управляющ\w*|канцеляр\w*|бурмистр\w*|старост\w*|дьяк\w*)\b", re.I)),
    ("военный", re.compile(r"\b(солдат\w*|пожарн\w*|офицер\w*|комиссар\w*|генерал\w*|полковник\w*|майор\w*|капитан\w*|лейтенант\w*|сержант\w*|гварде\w*|фронтов\w*|ветеран\w*|воин\w*|рыцар\w*|охранник\w*|десант\w*)\b", re.I)),
    ("алкоголик", re.compile(r"\b(алкаш\w*|алкогол\w*|пьян\w*|полупьян\w*|пропойц\w*|выпивох\w*|буха\w*|хмел\w*|запойн\w*|похмел\w*)\b", re.I)),
    ("бандит", re.compile(r"\b(бандит\w*|разбойник\w*|вор\w*|жулик\w*|убийц\w*|головорез\w*|грабител\w*|шельм\w*|мерзавец\w*|подлец\w*|негодя\w*)\b", re.I)),
    ("хитрец", re.compile(r"\b(хитрец\w*|хитр\w*|лукав\w*|пройдох\w*|мошенник\w*|дельц\w*|делец|купец\w*|торговец\w*|лавочник\w*|угодлив\w*)\b", re.I)),
    ("учёный", re.compile(r"\b(уч[её]н\w*|профессор\w*|доктор\w*|врач\w*|лекар\w*|маг\w*|волшебник\w*|чароде\w*|инженер\w*|жрец\w*|философ\w*|мудрец\w*|библиотекар\w*|академик\w*)\b", re.I)),
    ("соседка", re.compile(r"\b(соседк\w*|мещанк\w*|т[её]тк\w*|кума\w*|кумушк\w*|торговк\w*|сплетниц\w*|бабк\w*|старух\w*|домохозя\w*)\b", re.I)),
    ("простолюдин", re.compile(r"\b(крестьян\w*|мужик\w*|повар\w*|кучер\w*|дворник\w*|слуг\w*|служан\w*|мастер\w*|ремесл\w*|рабоч\w*|плотник\w*|кузнец\w*|деревен\w*)\b", re.I)),
    ("пожилой", re.compile(r"\b(старик\w*|старух\w*|бабк\w*|бабушк\w*|дед\w*|дедушк\w*|старец\w*|пожил\w*|седо\w*|дряхл\w*|ветеран\w*)\b", re.I)),
    ("молодой", re.compile(r"\b(молод\w*|юнош\w*|девушк\w*|парен\w*|парн\w*|мальчи\w*|девочк\w*|студент\w*|юнец\w*|новичок\w*|реб[её]нок\w*)\b", re.I)),
    ("высокомерный", re.compile(r"\b(высокомер\w*|надмен\w*|напыщен\w*|чван\w*|важн\w*|спесив\w*|презрител\w*|горделив\w*|самовлюб\w*)\b", re.I)),
    ("сварливый", re.compile(r"\b(сварлив\w*|вредн\w*|ворчлив\w*|язвител\w*|брюзг\w*|капризн\w*|склочн\w*|надоедлив\w*|зл[ыо]бн\w*)\b", re.I)),
    ("грубый", re.compile(r"\b(груб\w*|хам\w*|резк\w*|свиреп\w*|жесток\w*|дебошир\w*|ор[её]т|закричал|рявкнул|прохрипел|озлобл\w*)\b", re.I)),
    ("весёлый", re.compile(r"\b(вес[её]л\w*|хохоч\w*|сме[её]тся|шут\w*|балагур\w*|жизнерад\w*|добродуш\w*|задорн\w*|усмехн\w*)\b", re.I)),
    ("слащавый", re.compile(r"\b(слащав\w*|вкрадчив\w*|льстив\w*|елейн\w*|приторн\w*|угодлив\w*|подобостраст\w*|умилен\w*)\b", re.I)),
    ("нервный", re.compile(r"\b(нервн\w*|суетлив\w*|испуг\w*|паник\w*|дрож\w*|тревож\w*|тороплив\w*|взволнов\w*)\b", re.I)),
    ("добрый", re.compile(r"\b(добр\w*|ласков\w*|мягк\w*|т[её]пл\w*|сердечн\w*|заботлив\w*|кротк\w*)\b", re.I)),
    ("спокойный", re.compile(r"\b(споко[ей]н\w*|рассудител\w*|сдержан\w*|хладнокров\w*|тихо|ровно|размерен\w*)\b", re.I)),
]


def detect_traits_by_rules(name: str, aliases: Optional[List[str]] = None, line: str = "", context: str = "") -> List[str]:
    """Определяет теги характера, возраста и типажа персонажа по имени, алиасам и контексту."""
    hay = " | ".join([str(name or "")] + [str(a) for a in (aliases or []) if a] + [str(line or ""), str(context or "")])
    found: List[str] = []
    for tag, pat in _TRAIT_PATTERNS:
        if pat.search(hay) and tag not in found:
            found.append(tag)
            if len(found) >= 5:
                break
    return found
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


def profile_characters(
    script: List[Dict],
    roster: Optional[Dict] = None,
    use_llm: bool = True,
    progress_callback=None,
) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """Возвращает ({speaker: role}, {speaker: [traits...]}) для диалоговых персонажей книги."""
    counts: Dict[str, int] = {}
    for e in script:
        if e.get("type") == "dialogue":
            spk = e.get("speaker") or ""
            if spk and spk not in SKIP_SPEAKERS:
                counts[spk] = counts.get(spk, 0) + 1
    if not counts:
        return {}, {}

    ordered = [s for s, _n in sorted(counts.items(), key=lambda kv: -kv[1])]
    roles: Dict[str, str] = {}
    traits: Dict[str, List[str]] = {}
    cards: Dict[str, Dict] = {}
    for spk in ordered:
        card = _sample_card(spk, script, roster)
        cards[spk] = card
        roles[spk] = detect_role_by_rules(spk, card["aliases"])
        traits[spk] = detect_traits_by_rules(spk, card["aliases"], card["line"], card["context"])

    if use_llm:
        try:
            from src.llm_dialog_tagger import LLMClient
            client = LLMClient()
            if client.available():
                t0 = time.time()
                target = ordered[:40]
                lines_txt = []
                for spk in target:
                    card = cards[spk]
                    bits = [f"{card['name']} ({'м' if card['gender'] == 'male' else 'ж'})"]
                    if card["aliases"]:
                        bits.append("также: " + ", ".join(card["aliases"]))
                    if card["line"]:
                        bits.append(f"реплика: «{card['line']}»")
                    if card["context"]:
                        bits.append(f"контекст: {card['context']}")
                    lines_txt.append("- " + "; ".join(bits))

                tag_list_str = ", ".join(config.VOICE_TAGS)
                system = (
                    "Ты определяешь голосовой типаж (роль) и 2-4 тега характера каждого персонажа книги для автокастинга. "
                    "Доступные роли: human, warrior, ork, robot, elder_witch, demon. "
                    "Доступные теги (выбирай преимущественно из списка): " + tag_list_str + ". "
                    "Правила ролей: по умолчанию human; спецроль только если персонаж явно к ней относится: "
                    "ork (орк, гретчин, гоблин, тролль, великан), "
                    "robot (робот, сервитор, техножрец, некрон, киборг, ИИ), "
                    "elder_witch (старик, старуха, ведьма, гном, друид), "
                    "demon (демон, нежить, чудовище, культист Хаоса, темный эльдар), "
                    "warrior (военный командир, комиссар, офицер, космодесантник, солдат, рыцарь, ведьмак). "
                    "Верни строго JSON: {\"roles\": {\"Имя\": \"роль\"}, \"traits\": {\"Имя\": [\"тег1\", \"тег2\"]}}."
                )
                user = "Персонажи книги:\n" + "\n".join(lines_txt)
                data = client.chat_json(system, user, max_tokens=1400, thinking=False)
                llm_roles = data.get("roles") if isinstance(data, dict) else None
                llm_traits = data.get("traits") if isinstance(data, dict) else None
                updated = 0
                if isinstance(llm_roles, dict):
                    for spk, r in llm_roles.items():
                        r = str(r or "").strip().lower()
                        if spk in roles and r in CHARACTER_ROLES:
                            if roles[spk] in ("ork", "robot", "elder_witch", "demon"):
                                continue
                            if roles[spk] != r:
                                roles[spk] = r
                                updated += 1
                if isinstance(llm_traits, dict):
                    for spk, tr in llm_traits.items():
                        if spk in traits and isinstance(tr, list):
                            merged = config.normalize_tags(tr + traits.get(spk, []))[:5]
                            if merged:
                                traits[spk] = merged
                spec = sum(1 for r in roles.values() if r != "human")
                tagged = sum(1 for t in traits.values() if t)
                if progress_callback:
                    progress_callback(
                        "roles",
                        f"  Типажи персонажей (LLM за {time.time() - t0:.1f} с): спецролей {spec} из {len(roles)}, с тегами {tagged} (уточнено: {updated})",
                    )
        except Exception as e:
            if progress_callback:
                progress_callback("roles", f"  [Типажи] LLM недоступна, оставлены правила по именам: {e}")

    return roles, traits


def classify_characters(
    script: List[Dict],
    roster: Optional[Dict] = None,
    use_llm: bool = True,
    progress_callback=None,
) -> Dict[str, str]:
    """Обратная совместимость: возвращает только {speaker: role}."""
    roles, _traits = profile_characters(script, roster=roster, use_llm=use_llm, progress_callback=progress_callback)
    return roles
