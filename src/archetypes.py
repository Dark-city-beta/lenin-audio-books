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
    # 1. Полярность
    ("светлый", re.compile(r"\b(добр\w*|добродуш\w*|милосерд\w*|благородн\w*|честн\w*|отзывчив\w*|сердечн\w*|заботлив\w*|кротк\w*|светл\w*\s+душ\w*)\b", re.I)),
    ("тёмный", re.compile(r"\b(злобн\w*|злой|злая|жесток\w*|беспощадн\w*|кровожадн\w*|зловещ\w*|ненавист\w*|злоде[ей]\w*)\b", re.I)),
    # 2. Комизм (отдельно от полярности!)
    ("только комедия", re.compile(r"\b(смешн\w*|комич\w*|нелеп\w*|гротеск\w*|чудак\w*|скоморох\w*|шут\w*|клоун\w*)\b", re.I)),
    # 3. Жанровый режим
    ("сказка / гротеск", re.compile(r"\b(медвед\w*|мишк\w*|волк\w*|лис[аыуе]\b|лисиц\w*|заяц\w*|зайц\w*|зайчик\w*|мыш\w*|белк\w*|[её]жик\w*|сов[аыуе]\b|филин\w*|черепах\w*|фе[яию]\w*|домово\w*|леши\w*|гном\w*|русалк\w*|сказоч\w*|козл[её]н\w*)\b", re.I)),
    ("монстр / нелюдь", re.compile(r"\b(демон\w*|орк\w*|гретчин\w*|гоблин\w*|тролл\w*|огр\w*|чудовищ\w*|монстр\w*|вампир\w*|упыр\w*|дракон\w*|нежить)\b", re.I)),
    ("синтетика / эфир", re.compile(r"\b(ии|искусственн\w*\s+интеллект|робот\w*|андроид\w*|когитатор\w*|сервитор\w*|некрон\w*|призрак\w*|привидени\w*|киборг\w*)\b", re.I)),
    # 4. Социальный регистр речи
    ("народный", re.compile(r"\b(крестьян\w*|мужик\w*|повар\w*|кучер\w*|дворник\w*|рабоч\w*|плотник\w*|деревен\w*|ямщик\w*|матрос\w*|медвед\w*|трактирщик\w*)\b", re.I)),
    ("уличный", re.compile(r"\b(бандит\w*|разбойник\w*|вор|вор[ауы]|вором|вориш\w*|воров\w*|головорез\w*|грабител\w*|пират\w*|хулиган\w*|криминал\w*|орк\w*|волк\w*|наркоман\w*|торчок|торчк\w*|джанки)\b", re.I)),
    ("деловой", re.compile(r"\b(купец\w*|торговец\w*|инженер\w*|детектив\w*|сыщик\w*|следовател\w*|пилот\w*|врач\w*|доктор\w*|менеджер\w*|фиксер\w*|брокер\w*)\b", re.I)),
    ("интеллигентный", re.compile(r"\b(уч[её]н\w*|профессор\w*|академик\w*|писател\w*|журналист\w*|библиотекар\w*|философ\w*|учител\w*|архивариус\w*|сов[аыуе]\b|филин\w*)\b", re.I)),
    ("аристократичный", re.compile(r"\b(граф\w*|графин\w*|барон\w*|герцог\w*|маркиз\w*|лорд\w*|леди|дворян\w*|аристократ\w*|принц\w*|вельмож\w*|помещ\w*|эльф\w*)\b", re.I)),
    ("официозный", re.compile(r"\b(чиновник\w*|бюрократ\w*|канцеляр\w*|судь\w*|прокурор\w*|полицмейст\w*|городов\w*|комиссар\w*|генерал\w*|полковник\w*|офицер\w*|командир\w*|инквизитор\w*|министр\w*|корпорат\w*)\b", re.I)),
    ("архаичный", re.compile(r"\b(сказочник\w*|сказител\w*|бабк\w*|старух\w*|дедушк\w*|старец\w*|ведун\w*|волхв\w*|богатыр\w*|домово\w*|леши\w*|княз\w*|цар\w*|дьяк\w*)\b", re.I)),
    # 5. 16 универсальных архетипов
    ("герой / лидер", re.compile(r"\b(геро[ей]\w*|паладин\w*|спасител\w*|смельчак\w*|лидер\w*|защитник\w*)\b", re.I)),
    ("обыватель", re.compile(r"\b(обывател\w*|прохож\w*|жител\w*|сосед\b|горожан\w*|работяг\w*|крестьян\w*|мужик\w*)\b", re.I)),
    ("воин / силовик", re.compile(r"\b(солдат\w*|пожарн\w*|гварде\w*|фронтов\w*|воин\w*|рыцар\w*|охранник\w*|десант\w*|стражник\w*|ветеран\w*|ведьмак\w*|киллер\w*|ассасин\w*|на[её]мник\w*|сталкер\w*|боец|бойц\w*)\b", re.I)),
    ("романтик", re.compile(r"\b(романтик\w*|влюбл[её]н\w*|поэт\w*|бард\w*|менестрел\w*|идеалист\w*|мечтател\w*)\b", re.I)),
    ("властитель", re.compile(r"\b(корол\w*|королев\w*|цар\w*|император\w*|княз\w*|правител\w*|владыка|властител\w*|президент\w*|султан\w*|вожд\w*|директор\w*|тиран\w*)\b", re.I)),
    ("мудрец / наставник", re.compile(r"\b(мудрец\w*|мудр\w*|наставник\w*|учител\w*|старейшин\w*|аксакал\w*|патриарх\w*|философ\w*|гуру|доктор\w*|врач\w*|сов[аыуе]\b|филин\w*|черепах\w*)\b", re.I)),
    ("чинуша / педант", re.compile(r"\b(чиновник\w*|бюрократ\w*|канцеляр\w*|клерк\w*|крючкотвор\w*|формалист\w*|писар\w*|дьяк\w*|бухгалтер\w*|судь\w*|надзирател\w*|полицмейст\w*|городов\w*|педант\w*)\b", re.I)),
    ("мистик", re.compile(r"\b(маг\w*|волшебник\w*|чароде\w*|колдун\w*|колдунь\w*|ведьм\w*|некромант\w*|псайкер\w*|медиум\w*|оракул\w*|гадалка\w*|шаман\w*|жрец\w*|монах\w*|призрак\w*)\b", re.I)),
    ("трикстер / делец", re.compile(r"\b(трикстер\w*|хитрец\w*|хитр\w*|лукав\w*|пройдох\w*|мошенник\w*|жулик\w*|плут\w*|авантюрист\w*|шельм\w*|торговец\w*|купец\w*|лавочник\w*|контрабандист\w*|фиксер\w*|хакер\w*|нетраннер\w*|лис[аыуе]\b|лисиц\w*|лис[её]н\w*|енот\w*)\b", re.I)),
    ("балагур / добряк", re.compile(r"\b(весельчак\w*|балагур\w*|шутник\w*|оптимист\w*|добряк\w*|вес[её]л\w*|нян\w*|душевн\w*)\b", re.I)),
    ("ворчун / скептик", re.compile(r"\b(ворчун\w*|ворчлив\w*|брюзг\w*|сварлив\w*|соседк\w*|мещанк\w*|кумушк\w*|сплетниц\w*|скряг\w*|скупердя\w*|зануд\w*|скептик\w*|циник\w*|гном\w*)\b", re.I)),
    ("подхалим / робкий", re.compile(r"\b(подхалим\w*|льстец\w*|приспешник\w*|шест[её]рк\w*|доносчик\w*|угодлив\w*|подобостраст\w*|лаке[ей]\w*|жертв\w*|затравлен\w*|испуганн\w*|робк\w*|заяц\w*|зайц\w*|зайчик\w*|мыш\w*|белк\w*|[её]жик\w*|гретчин\w*|козл[её]н\w*)\b", re.I)),
    ("злодей-интеллектуал", re.compile(r"\b(интриган\w*|заговорщик\w*|шпион\w*|лазутчик\w*|предател\w*|манипулятор\w*|киллер\w*|ассасин\w*|серый\s+кардинал|т[её]мн\w*\s+маг\w*|т[её]мн\w*\s+властелин\w*)\b", re.I)),
    ("громила / хищник", re.compile(r"\b(громил\w*|бандит\w*|разбойник\w*|вор|вор[ауы]|вором|вориш\w*|воров\w*|головорез\w*|грабител\w*|пират\w*|хулиган\w*|орк\w*|варвар\w*|волк\w*|волчиц\w*|тигр\w*|пантер\w*|медвед\w*|мишк\w*|льв\w*|лев|дракон\w*|демон\w*)\b", re.I)),
    ("безумец / фанатик", re.compile(r"\b(фанатик\w*|сектант\w*|культист\w*|еретик\w*|одержим\w*|безумец\w*|сумасшедш\w*|параноик\w*|юродив\w*|киберпсих\w*|маньяк\w*|психопат\w*|садист\w*)\b", re.I)),
    ("соблазнитель", re.compile(r"\b(соблазнител\w*|обольстите\w*|роков\w*\s+женщин\w*|куртизанк\w*|светск\w*\s+львиц\w*|кокетк\w*)\b", re.I)),
    # 6. Возраст (6 ступеней)
    ("ребёнок", re.compile(r"\b(реб[её]нок\w*|мальчик\w*|девочк\w*|малыш\w*|детск\w*|кот[её]нок\w*|щенок\w*|козл[её]н\w*)\b", re.I)),
    ("подросток", re.compile(r"\b(подросток\w*|юнец\w*|юн\w*|школьник\w*|старшеклассник\w*)\b", re.I)),
    ("молодой", re.compile(r"\b(молод\w*|юнош\w*|девушк\w*|парен\w*|парн\w*|студент\w*|новичок\w*)\b", re.I)),
    ("зрелый", re.compile(r"\b(зрел\w*|сорокалетн\w*|взросл\w*|мужчин\w*\s+средних\s+лет)\b", re.I)),
    ("пожилой", re.compile(r"\b(старик\w*|старух\w*|бабк\w*|бабушк\w*|дед\w*|дедушк\w*|старец\w*|пожил\w*|седо\w*)\b", re.I)),
    ("древний", re.compile(r"\b(древн\w*|дряхл\w*|бессмертн\w*|тысячелетн\w*|веков\w*)\b", re.I)),
    # 7. Масса голоса
    ("тяжёлый", re.compile(r"\b(медвед\w*|мишк\w*|великан\w*|богатыр\w*|громил\w*|слон\w*|огр\w*|тролл\w*|орк\w*|здоровяк\w*|десант\w*|тяж[её]л\w*)\b", re.I)),
    ("лёгкий", re.compile(r"\b(заяц\w*|зайц\w*|зайчик\w*|мыш\w*|белк\w*|птичк\w*|воробе\w*|фе[яию]\w*|реб[её]нок\w*|малыш\w*|хрупк\w*|щупл\w*|л[её]гк\w*|тонк\w*\s+голос|козл[её]н\w*)\b", re.I)),
    # 8. Тембр (физика) и дефекты речи
    ("гнусавый", re.compile(r"\b(пискляв\w*|гнусав\w*|пищит|пропищал\w*|заяц\w*|зайчик\w*|мыш\w*|птичк\w*)\b", re.I)),
    ("хриплый", re.compile(r"\b(хрипл\w*|прохрипел\w*|сипл\w*)\b", re.I)),
    ("скрипучий", re.compile(r"\b(скрипуч\w*|проскрипел\w*)\b", re.I)),
    ("грубый", re.compile(r"\b(груб\w*|хам\w*|резк\w*|свиреп\w*|дебошир\w*|рявкнул|ор[её]т)\b", re.I)),
    ("мягкий", re.compile(r"\b(мягк\w*|бархатн\w*|ласков\w*|нежн\w*)\b", re.I)),
    ("звонкий", re.compile(r"\b(звонк\w*|серебрист\w*)\b", re.I)),
    ("с придыханием", re.compile(r"\b(придыхани\w*|ш[её]пот\w*|прошептал\w*)\b", re.I)),
    ("картавость", re.compile(r"\b(картав\w*)\b", re.I)),
    ("шепелявость", re.compile(r"\b(шепеляв\w*)\b", re.I)),
    ("заикание", re.compile(r"\b(заик\w*)\b", re.I)),
    ("акцент", re.compile(r"\b(акцент\w*|говор\w*\s+с\s+|ломан\w*\s+русск\w*)\b", re.I)),
    # 9. Свободные метки (не мешают скорингу, видны LLM)
    ("пьяный", re.compile(r"\b(алкаш\w*|алкогол\w*|пьян\w*|полупьян\w*|пропойц\w*|выпивох\w*|буха\w*|хмел\w*|запойн\w*|похмел\w*)\b", re.I)),
    ("под кайфом", re.compile(r"\b(наркоман\w*|торчок|торчк\w*|джанки|нарик\w*|ломк\w*|стимулятор\w*|наркот\w*|обдолб\w*|упорот\w*|ширн\w*|зависим\w*)\b", re.I)),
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

                pol_str = ", ".join(config.VOICE_POLARITY_TAGS)
                com_str = ", ".join(config.VOICE_COMEDY_TAGS)
                mode_str = ", ".join(config.VOICE_MODE_TAGS)
                reg_str = ", ".join(config.VOICE_REGISTER_TAGS)
                arch_str = ", ".join(config.VOICE_ARCHETYPE_TAGS)
                age_str = ", ".join(config.VOICE_AGE_TAGS)
                tim_str = ", ".join(config.VOICE_TIMBRE_TAGS)
                mass_str = ", ".join(config.VOICE_MASS_TAGS)
                system = (
                    "Ты кастинг-директор аудиокниги (стандарт v3). НЕ выдумывай неизвестные свойства: если ось не ясна из текста, ПРОПУСТИ её (или ставь unknown). "
                    "1. Полярность (1): " + pol_str + ". "
                    "2. Комизм (1): " + com_str + " (злодей может быть тёмный + комизм допустим). "
                    "3. Жанровый режим (1): " + mode_str + ". "
                    "4. Архетип (1 главный, макс 2): " + arch_str + ". "
                    "5. Возраст (1, только если ясно из текста): " + age_str + ". "
                    "6. Регистр (0-1): " + reg_str + ". "
                    "7. Тембр (0-1): " + tim_str + ". Масса (0-1): " + mass_str + ". "
                    "Доступные роли допуска: human, warrior, ork, robot, elder_witch, demon. "
                    'Верни строго JSON: {"roles": {"Имя": "роль"}, "traits": {"Имя": ["полярность", "комизм", "режим", "архетип", "возраст"]}, "quotes": {"Имя": "короткая цитата из текста, подтверждающая возраст/пол"}}.'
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
                llm_quotes = data.get("quotes") if isinstance(data, dict) else {}
                if isinstance(llm_traits, dict):
                    card_hay = {c["name"]: (c["name"] + " " + c.get("line", "") + " " + c.get("context", "")).lower() for c in cards}
                    for spk, tr in llm_traits.items():
                        if spk in traits and isinstance(tr, list):
                            clean_tr = [t for t in tr if str(t or "").strip().lower() not in ("", "unknown", "неизвестно", "none", "null")]
                            q = str((llm_quotes or {}).get(spk) or "").strip().lower()
                            # Если LLM указала возраст, а цитата отсутствует в тексте и правила возраст не нашли - оставляем осторожно
                            if q and spk in card_hay and len(q) >= 4 and q not in card_hay[spk]:
                                rule_ages = set(traits.get(spk, [])) & set(config.VOICE_AGE_TAGS)
                                if not rule_ages:
                                    clean_tr = [t for t in clean_tr if t not in config.VOICE_AGE_TAGS]
                            merged = config.enforce_tag_limits(clean_tr + traits.get(spk, []))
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
