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
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Tuple

VERSION = "2"  # часть ключа кэша: сменить, если поменялось правило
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
    # «на подножном к+орме» (корм, а не корма корабля): RUAccent ставит «корм+е» (Митчелл, гл. 18, 15.12.2026)
    "корме": [({"подножном"}, "к+орме")],
}

# D. Слова, где второй вариант RUAccent в книгах почти не встречается (хи́тро, кле́тей, сво́ему, пи́сать).
#    Краткие причастия женского рода с ударным окончанием (принята́, снята́, взята́, поднята́, отнята́): RUAccent
#    ставит при́нята. Старшины́: и родительный падеж, и множественное число с ударным окончанием.
_ALWAYS = {"хитро": "хитр+о", "клетей": "клет+ей", "своему": "своем+у",
           "писать": "пис+ать", "писал": "пис+ал", "писала": "пис+ала", "писали": "пис+али",
           "принята": "принят+а", "снята": "снят+а", "взята": "взят+а", "поднята": "поднят+а",
           "отнята": "отнят+а", "заклята": "заклят+а", "проклята": "проклят+а", "старшины": "старшин+ы"}
_ALWAYS_CASED = {"Чека": "Чек+а"}  # ЧК; со строчной это чека́ гранаты или че́ка (от «чек»): решают модели
_COMPARE_PREV = {"еще", "все", "гораздо", "намного", "чуть", "куда", "значительно"}  # «ещё сине́е»

# C/E. Число существительного по соседним словам. У этих слов родительный падеж единственного числа и
#    именительный (винительный) множественного пишутся одинаково, а звучат по-разному: игры́ и и́гры,
#    о́зера и озёра, щеки́ и щёки, го́рода и города́. Пары взяты из словарей омографов RUAccent и ё
#    (/mnt/city17/lenin_stress_gold/number_table.py): слева единственное число, справа множественное.
#    Без пар остались существительные женского рода на -ь (у них своё правило A) и женского рода с ударением
#    на основе (и́скра: и́скры в обоих числах). Число подсказывают соседние слова:
#      ед. ч.: предлог родительного падежа (у стены́, из окна́, для сестры́, из-за спины́), согласованное слово
#              в родительном падеже (правой щеки́, ломающегося те́ла), «нет, ни, много, больше» (ни сло́ва),
#              глагол с родительным падежом (коснулась щеки́, лишили пра́ва), существительное прямо перед
#              словом (середину о́зера, порыв ве́тра, черты лица́);
#      мн. ч.: согласованное слово во множественном числе (эти и́гры, пойманные под землёй лу́ны), глагол
#              во множественном числе рядом (переворачиваются су́дьбы, сте́ны дрожали), переходный глагол
#              перед неодушевлённым словом (сморгнул слёзы, открыл глаза́).
#    Нет подсказки, «два, три, четыре, оба» перед словом (два часа́, три шага́) или слово с большой буквы
#    посреди предложения (Луны, Тома): решают модели, как раньше.
_NUMBER_PAIRS = """
гл+аза|глаз+а сл+ова|слов+а г+ода|год+а сторон+ы|ст+ороны лиц+а|л+ица т+ела|тел+а стен+ы|ст+ены
м+еста|мест+а цв+ета|цвет+а г+орода|город+а звезд+ы|зв+ёзды г+олоса|голос+а голов+ы|г+оловы вод+ы|в+оды
окн+а|+окна с+ердца|сердц+а земл+и|з+емли войн+ы|в+ойны +облака|облак+а душ+и|д+уши игр+ы|+игры
в+етра|ветр+а д+ела|дел+а волн+ы|в+олны м+оря|мор+я кр+ая|кра+я к+орпуса|корпус+а ч+ерепа|череп+а
п+оля|пол+я стекл+а|ст+ёкла слез+ы|сл+ёзы пятн+а|п+ятна р+ода|род+а лун+ы|л+уны судьб+ы|с+удьбы л+еса|лес+а
цен+ы|ц+ены числ+а|ч+исла шт+орма|шторм+а гор+ы|г+оры п+оезда|поезд+а пр+ава|прав+а свеч+и|св+ечи
х+олода|холод+а проф+ессора|профессор+а сред+ы|ср+еды в+ечера|вечер+а спин+ы|сп+ины пустот+ы|пуст+оты
величин+ы|велич+ины дыр+ы|д+ыры колес+а|кол+ёса р+ога|рог+а толп+ы|т+олпы щек+и|щ+ёки в+еса|вес+а
+озера|оз+ёра +ордена|орден+а рек+и|р+еки кольц+а|к+ольца семь+и|с+емьи т+ома|том+а дир+ектора|директор+а
полос+ы|п+олосы сн+ега|снег+а строк+и|стр+оки глубин+ы|глуб+ины п+ояса|пояс+а копь+я|к+опья р+оста|рост+а
дуг+и|д+уги м+асла|масл+а плит+ы|пл+иты скал+ы|ск+алы хл+еба|хлеб+а н+омера|номер+а нужд+ы|н+ужды
+отпуска|отпуск+а игл+ы|+иглы письм+а|п+исьма пр+овода|провод+а стран+ы|стр+аны частот+ы|част+оты
глав+ы|гл+авы гнезд+а|гн+ёзда зме+и|зм+еи ноздр+и|н+оздри ребр+а|р+ёбра труб+ы|тр+убы ядр+а|+ядра
к+олокола|колокол+а б+орта|борт+а +образа|образ+а сестр+ы|с+ёстры трав+ы|тр+авы б+ока|бок+а высот+ы|выс+оты
в+ойска|войск+а с+ахара|сахар+а скорлуп+ы|скорл+упы слуг+и|сл+уги тюрьм+ы|т+юрьмы шкал+ы|шк+алы
седл+а|с+ёдла к+упола|купол+а доск+и|д+оски жерл+а|ж+ерла озерц+а|оз+ёрца т+она|тон+а тошнот+ы|тошн+оты
яйц+а|+яйца гряд+ы|гр+яды з+еркала|зеркал+а изб+ы|+избы к+атера|катер+а красот+ы|крас+оты м+астера|мастер+а
м+еха|мех+а орд+ы|+орды бронеп+оезда|бронепоезд+а ведр+а|в+ёдра длин+ы|дл+ины зим+ы|з+имы скул+ы|ск+улы
стрельб+ы|стр+ельбы бедр+а|б+ёдра д+октора|доктор+а л+агеря|лагер+я л+уга|луг+а медсестр+ы|медс+ёстры
ц+еха|цех+а бород+ы|б+ороды борозд+ы|б+орозды волокн+а|вол+окна десн+ы|д+ёсны к+узова|кузов+а
л+ихтера|лихтер+а +острова|остров+а п+аспорта|паспорт+а п+ороха|порох+а ред+актора|редактор+а ружь+я|р+ужья
свинь+и|св+иньи сов+ы|с+овы сосн+ы|с+осны судь+и|с+удьи т+ормоза|тормоз+а бед+ы|б+еды бревн+а|бр+ёвна
в+ерха|верх+а вожж+и|в+ожжи зерн+а|з+ёрна инсп+ектора|инспектор+а клешн+и|кл+ешни кр+ейсера|крейсер+а
лис+ы|л+исы +облачка|облачк+а пил+ы|п+илы п+овара|повар+а прож+ектора|прожектор+а руд+ы|р+уды смол+ы|см+олы
ст+ада|стад+а стрекоз+ы|стрек+озы стрел+ы|стр+елы сукн+а|с+укна толщин+ы|толщ+ины шт+абеля|штабел+я
+адреса|адрес+а б+ункера|бункер+а б+уфера|буфер+а весн+ы|в+ёсны граф+ы|гр+афы кислот+ы|кисл+оты
колбас+ы|колб+асы лоз+ы|л+озы меньшинств+а|меньш+инства п+аруса|парус+а п+олюса|полюс+а сирот+ы|сир+оты
ступн+и|ст+упни т+ополя|топол+я тр+актора|трактор+а агитп+оезда|агитпоезд+а антит+ела|антител+а блох+и|бл+охи
весл+а|в+ёсла в+ороха|ворох+а гроз+ы|гр+озы долгот+ы|долг+оты зол+ы|з+олы икр+ы|+икры инстр+уктора|инструктор+а
кинозвезд+ы|кинозв+ёзды мокрот+ы|мокр+оты овц+ы|+овцы полотн+а|пол+отна полу+острова|полуостров+а
полут+она|полутон+а пор+ы|п+оры простын+и|пр+остыни радиоволн+ы|радиов+олны р+упора|рупор+а сверл+а|св+ёрла
св+итера|свитер+а скоб+ы|ск+обы струн+ы|стр+уны т+етерева|тетерев+а ш+енкеля|шенкел+я широт+ы|шир+оты
ш+омпола|шомпол+а
"""
_NUMBER = {_norm(p.split("|")[0]): tuple(p.split("|")) for p in _NUMBER_PAIRS.split()}
# Вещества и отвлечённые слова: после глагола у них часто родительный падеж части (выпил воды́, набрал снега́),
# поэтому подсказки «глагол рядом» для них не действуют, остальные действуют (из воды́, морские во́ды).
_MASS = {"вода", "земля", "снег", "хлеб", "масло", "сахар", "руда", "смола", "зола", "порох", "сукно", "икра",
         "колбаса", "кислота", "трава", "мех", "холод", "ветер", "пустота", "величина", "глубина", "длина",
         "толщина", "высота", "красота", "тошнота", "мокрота", "нужда", "стрельба", "частота", "долгота", "широта"}
_PL_DET = {"эти", "те", "все", "мои", "твои", "свои", "наши", "ваши", "чьи", "сами", "одни", "иные"}
_COUNT_SKIP = {"два", "две", "три", "четыре", "оба", "обе", "полтора", "полторы", "пара", "пару"}
_PREP_ALL = {"в", "во", "на", "под", "подо", "над", "надо", "за", "перед", "передо", "при", "о", "об", "обо", "по",
             "с", "со", "из", "изо", "от", "ото", "до", "у", "к", "ко", "через", "сквозь", "между", "про", "без",
             "безо", "для", "около", "возле", "вокруг", "среди", "после", "кроме", "вдоль", "мимо", "внутри",
             "против", "напротив", "посреди", "близ", "вблизи", "вместо", "позади", "впереди", "поверх", "ради",
             "сверх", "насчет", "вроде", "вне", "изнутри", "посередине", "внутрь", "из-за", "из-под", "меж", "промеж", "спустя"}
_GEN_PREP_N = (_GEN_PREP - {"сквозь"}) | {"с", "со", "изо", "ото", "безо", "после", "среди", "вне", "кроме",
                                          "вместо", "позади", "впереди", "поверх", "ради", "сверх", "насчет",
                                          "вроде", "изнутри", "посередине", "внутрь", "из-под"}
_QUANT = {"нет", "нету", "ни", "больше", "меньше", "много", "мало", "немного", "немало", "сколько", "столько",
          "побольше", "поменьше", "полно", "достаточно", "недостаточно"}
_NEG_BE = {"было", "будет", "осталось", "останется", "хватало", "хватит", "хватило", "хватает"}
_GEN_VERBS = {"коснуться", "касаться", "достигнуть", "достичь", "достигать", "лишить", "лишать", "лишиться",
              "лишаться", "бояться", "побояться", "избегать", "избежать", "опасаться", "дождаться", "дожидаться",
              "ждать", "подождать", "ожидать", "жаждать", "испугаться", "пугаться", "стыдиться", "сторониться",
              "чураться", "добиться", "добиваться", "заслуживать", "желать", "пожелать", "держаться",
              "придерживаться", "остерегаться", "страшиться", "просить", "попросить", "требовать", "потребовать",
              "стоить"}
_TIME_NOUNS = {"утром", "вечером", "днем", "ночью", "зимой", "летом", "весной", "осенью", "временем", "порой",
               "разом", "часом", "путем", "образом", "рядом", "кругом", "шагом", "бегом", "целиком", "верхом",
               "боком", "домой", "дома", "сегодня", "вчера", "завтра"}

# F. Вид и время глагола.
#    вы́ходили (вылечили) или выходи́ли (шли наружу): после «его, её, их, меня…» вылечили (вы его буквально вы́ходили).
#    узна́ет (узнает потом) или узнаёт (сейчас): узна́ет после «если, когда, никто не» или рядом с другим глаголом
#    будущего времени (узна́ет кто, разгромят); подсказки к «узнаёт» по словам ненадёжны, там решают модели.
#    Повелительное наклонение на -ите (получи́те) или будущее время (полу́чите) решается при голосовании
#    моделей (_ite_future): «вы» перед глаголом, «если/когда» в начале или «прибавьте … и получите» -> не повелительное.
_VYHOD = {"выходил": "в+ыходил", "выходила": "в+ыходила", "выходили": "в+ыходили", "выходило": "в+ыходило"}
_OBJ_PRON = {"его", "ее", "их", "меня", "тебя", "нас", "вас", "себя"}
_TENSE = {}
for _st in ("узн", "призн"):
    for _end in ("ает", "аем", "аете", "аешь"):
        _TENSE[_st + _end] = (_st + "+" + _end, _st + "а+ё" + _end[2:])
# Разное: бе́рег (сущ.) или берёг (глагол); се́ла (глагол) или села́/сёла (сущ.); веще́й (не ве́щей, кроме
# «ве́щей птицы»); само́й себе, само́й этой (сама) или са́мой границе (самый).
_BEREG_VERB_PREV = {"он", "я", "ты", "кто", "который", "сам", "не", "бы", "свято", "бережно", "всегда", "так",
                    "очень", "пуще", "еще", "тоже", "же"}
_BEREG_VERB_NEXT = {"себя", "силы", "свои", "свою", "свое", "каждый", "каждую", "каждое"}
_SELA_VERB_PREV = {"и", "она", "тут", "вдруг", "не", "уже", "снова", "опять", "потом", "затем", "тоже", "также",
                   "сразу", "молча", "тихо", "осторожно", "сама", "я", "ты", "медленно", "быстро", "рядом", "та",
                   "которая", "кто", "наконец", "тотчас", "тяжело"}
_SELA_VERB_NEXT = {"рядом", "на", "в", "во", "за", "у", "к", "напротив", "поодаль", "возле", "около", "перед",
                   "верхом", "прямо", "обратно", "поближе", "подле", "и", "писать", "читать", "есть", "ждать"}
_SAMOI_PRON = {"себе", "собой", "себя", "этой", "той", "ей", "ее", "ею", "ней", "нее", "по"}

_RULE_WORDS = (set(_LOC) | set(_PHRASE) | set(_ALWAYS) | {_norm(w) for w in _ALWAYS_CASED} | {"синее"}
               | set(_NUMBER) | set(_VYHOD) | set(_TENSE) | {"берег", "села", "вещей", "самой"})


@lru_cache(maxsize=65536)
def _parses(w: str) -> tuple:
    """Разборы pymorphy3: (часть речи, граммемы, начальная форма, вероятность)."""
    return tuple((str(p.tag.POS), frozenset(p.tag.grammemes), p.normal_form, p.score)
                 for p in _morph_analyzer().parse(w))


@lru_cache(maxsize=8192)
def _noun_info(w: str) -> Tuple[str, bool, str]:
    """Род, одушевлённость и начальная форма существительного (по разбору родительного падежа ед. ч.).
    Одушевлённым считается, только если других разборов нет: «лицо» бывает и лицом, и человеком."""
    ps = [(g, nf) for pos, g, nf, _ in _parses(w) if pos == "NOUN" and "sing" in g and "gent" in g]
    if not ps:
        return "", False, w
    g, nf = ps[0]
    return (next((x for x in ("masc", "femn", "neut", "ms-f") if x in g), ""),
            all("anim" in g2 for g2, _ in ps), nf)


_RELATIVE = {"которой", "которого", "коей", "коего"}


def _mod_gen_sg(w: str, gender: str) -> bool:
    """Согласованное слово в родительном падеже ед. ч. того же рода (правой, своего, ломающегося)."""
    if w in _RELATIVE:
        return False  # «согласно которой цены»: относится не к слову
    for pos, g, _, _ in _parses(w):
        if pos in ("ADJF", "PRTF") and "sing" in g and "gent" in g:
            if gender == "femn" and "femn" in g or gender in ("masc", "neut") and ("masc" in g or "neut" in g) \
                    or gender == "ms-f":
                return True
    return False


def _gen_pl_adj(w: str) -> bool:
    """Прилагательное в родительном падеже мн. ч. (двух личных дела: счётная форма)."""
    return w.endswith(("ых", "их")) and any(pos in ("ADJF", "PRTF") and "plur" in g and "gent" in g
                                             for pos, g, _, _ in _parses(w))


def _mod_pl(tok: str, w: str) -> bool:
    """Согласованное слово во множественном числе, именительный или винительный падеж (эти, такие, пойманные)."""
    if w == "все" and "ё" in tok.lower():
        return False  # всё
    if w in _PL_DET:
        return True
    return w.endswith(("ые", "ие", "иеся", "ыеся")) and any(
        pos in ("ADJF", "PRTF") and "plur" in g and ("nomn" in g or "accs" in g) for pos, g, _, _ in _parses(w))


def _first(w: str) -> Tuple[str, frozenset, str]:
    p = _parses(w)
    return (p[0][0], p[0][1], p[0][2]) if p else ("", frozenset(), w)


def _is_adv(w: str) -> bool:
    return w not in _QUANT and _first(w)[0] in ("ADVB", "PRCL") and w not in ("не", "ни")


def _verb(w: str) -> Tuple[str, frozenset, str]:
    """Первый разбор, если это глагол, деепричастие, причастие или инфинитив; иначе пусто."""
    pos, g, nf = _first(w)
    return (pos, g, nf) if pos in ("VERB", "INFN", "GRND", "PRTF", "PRTS") else ("", frozenset(), "")


def _oblique(w: str) -> bool:
    """Существительное или местоимение не в именительном и не в винительном падеже (землёй, шпилями)."""
    ps = [g for pos, g, _, _ in _parses(w) if pos in ("NOUN", "NPRO")]
    return bool(ps) and not any("nomn" in g or "accs" in g for g in ps)


def _noun_pl_nom(w: str) -> bool:
    return any(pos == "NOUN" and "plur" in g and ("nomn" in g or "accs" in g) for pos, g, _, _ in _parses(w))


_CLAUSE_START = {"и", "а", "но", "да", "что", "как", "когда", "пока", "где", "если", "хотя", "лишь", "только", "уже",
                 "еще", "даже", "тоже", "также", "чтобы", "будто", "словно", "ведь", "же", "вот", "или", "ни", "зато"}
_SIZE_WORDS = {"размером", "размерами", "величиной", "ростом", "высотой", "длиной", "толщиной", "шириной"}
_COLOR_INDECL = {"хаки", "беж", "бордо", "индиго", "маренго", "электрик", "хамелеон", "мокко"}


def _number_pick(i: int, low: List[str], sid: List[int], toks: List[str], gaps: List[str]) -> Optional[str]:
    w = low[i]
    sg, pl = _NUMBER[w]
    if toks[i][:1].isupper() and i > 0 and sid[i - 1] == sid[i]:
        return None  # имя собственное посреди предложения: Луны, Тома, Поля
    if re.search(r"\d\s*$", gaps[i]):
        return None  # 3 года, 1917 года

    def joined(k: int) -> bool:  # слово k стоит вплотную перед словом k+1, без знаков препинания
        return 0 <= k < len(low) - 1 and sid[k] == sid[i] and sid[k + 1] == sid[i] and not gaps[k + 1].strip()

    gender, anim, lemma = _noun_info(w)
    nxt = low[i + 1] if joined(i) else ""
    j, has_sg, has_pl, only_poss, counting = i - 1, False, False, True, False
    while joined(j) and i - j <= 3:
        lw = low[j]
        if lw in _COUNT_SKIP:
            return None
        if lw in _POSS or lw == "же":
            pass
        elif _mod_pl(toks[j], lw):
            has_pl, only_poss = True, False
        elif _mod_gen_sg(lw, gender):
            has_sg, only_poss = True, False
        elif _gen_pl_adj(lw):
            counting, only_poss = True, False  # два личных дела, трёх больших города
        elif lw not in _PREP_ALL and _is_adv(lw):
            only_poss = False
        else:
            break
        j -= 1
    head = j if joined(j) else -1
    hw = low[head] if head >= 0 else ""
    if hw in ("за", "под") and head > 0 and gaps[head] == "-" and low[head - 1] == "из":
        hw = "из-" + hw
    if hw in _COUNT_SKIP or hw == "не" or counting or (has_sg and has_pl):
        return None
    if has_pl:
        return pl  # эти игры, размером с танковые колёса, коснулись отдалённые голоса
    if hw in ("с", "со") and head > 0 and low[head - 1] in _SIZE_WORDS and joined(head - 1):
        return None  # размером с горы (винительный)
    if hw in ("больше", "меньше") and head > 0 and low[head - 1] in ("все", "всё") and joined(head - 1):
        return None  # офицеры всё больше графы да князья
    if w == "цвета" and nxt and not _verb(hw)[0] and not (hw in _PREP_ALL and hw not in _GEN_PREP_N) and (
            nxt in _COLOR_INDECL or len(nxt) > 2 and any(pos in ("NOUN", "ADJF") and "gent" in g and "Fixd" not in g
                                                         for pos, g, _, _ in _parses(nxt))):
        return sg  # цвета хаки, цвета слоновой кости, цвета морской волны (но «отмечает цвета линий»)
    if has_sg or hw in _GEN_PREP_N or hw in _QUANT:
        return sg
    if hw in _NEG_BE and head > 0 and low[head - 1] == "не" and joined(head - 1):
        return sg
    vpos, vg, vlem = _verb(hw) if hw else ("", frozenset(), "")
    if vlem in _GEN_VERBS:
        return sg
    # согласованное слово через предлог или косвенный падеж: пойманные под землёй луны, заплясавшие меж шпилями
    # оборудования дуги, залитые солнцем луга, сотканные из света и слизи тела (оно ждёт своё существительное).
    # Не так, если причастный оборот стоит после запятой (существа, исчезавшие в пятнах цвета) или дальше
    # идёт существительное во множественном числе (холодные от касания пустоты секции).
    if not (nxt and _noun_pl_nom(nxt)):
        k, seen_noun, all_obl = i - 1, False, True
        while joined(k) and i - k <= 7:
            lw = low[k]
            if lw in _PREP_ALL:
                # перед предлогом сразу должно стоять согласованное слово (пойманные под землёй);
                # «процессы за удар сердца» нет
                if seen_noun and joined(k - 1) and _mod_pl(toks[k - 1], low[k - 1]) and "," not in gaps[k - 1]:
                    return pl
                break
            elif _mod_pl(toks[k], lw):
                if seen_noun and all_obl and "," not in gaps[k] and k != i - 1:
                    return pl  # залитые солнцем луга
                break
            elif lw in ("и", "или") or lw in _POSS:
                pass
            else:
                pos = _first(lw)[0]
                if pos in ("NOUN", "NPRO"):
                    seen_noun = True
                    all_obl = all_obl and _oblique(lw)
                elif pos not in ("ADJF", "PRTF", "NUMR"):
                    break
            k -= 1
    # существительное прямо перед словом: порыв ветра, середину озера (но не «у девушки глаза»)
    if head >= 0 and only_poss and _n1_ok(head, i, low, toks, sid, joined) \
            and not any(pos not in ("NOUN",) and sc > 0.02 for pos, _, _, sc in _parses(w)):
        return sg
    mass = lemma in _MASS
    # глагол во множественном числе после слова в начале части предложения: стены дрожали, у девушки глаза были
    # (но не «на границах города разверзались пропасти», «колонны снаружи корпуса рассыпались»)
    prev = low[i - 1] if joined(i - 1) else ""
    clause_start = not prev or prev in _CLAUSE_START or prev in _POSS or (
        i > 1 and joined(i - 2) and low[i - 2] == "у" and _first(prev)[0] in ("NOUN", "NPRO"))
    k = i + 1
    neg = False
    if joined(i) and k < len(low) and low[k] == "не":
        neg, k = True, k + 1
    if clause_start and joined(k - 1) and k < len(low):
        pos, g, _ = _first(low[k])
        after = low[k + 1] if joined(k) else ""
        if pos in ("VERB", "PRTS", "ADJS") and "plur" in g and ("3per" in g or "past" in g or pos != "VERB") \
                and not (after and pos == "VERB" and any(p2 == "NOUN" and "nomn" in g2
                                                         for p2, g2, _, _ in _parses(after))):
            # «Профессора убили»: у одушевлённых перед переходным глаголом может быть винительный ед. ч.
            if "intr" in g or pos != "VERB" or not (neg or mass or anim):
                return pl
    if head == i - 1 and vpos:
        before_neg = head > 0 and low[head - 1] == "не" and joined(head - 1)
        if before_neg:
            return None
        # переворачиваются судьбы: непереходный глагол во множественном числе перед словом
        if vpos == "VERB" and "plur" in vg and "intr" in vg and not mass:
            return pl
        # открыл глаза, сморгнул слёзы: переходный глагол; у одушевлённых винительный = родительный ед. ч.
        if "tran" in vg and vpos in ("VERB", "INFN", "GRND"):
            if anim:
                return sg
            if not mass:
                return pl
    return None


def _n1_ok(head: int, i: int, low: List[str], toks: List[str], sid: List[int], joined) -> bool:
    """Слово head может быть существительным, к которому относится следующий родительный падеж."""
    hw = low[head]
    if hw in _TIME_NOUNS or len(hw) < 3:
        return False
    if toks[head][:1].isupper() and head > 0 and sid[head - 1] == sid[head]:
        return False  # имя: у Маши глаза
    ps = _parses(hw)
    if not ps or ps[0][0] != "NOUN" or {"Name", "Surn", "Patr"} & ps[0][1]:
        return False
    if any(pos in ("VERB", "INFN", "PRTS", "ADJS", "ADVB", "PRED", "CONJ", "PRCL", "PREP", "GRND") and sc > 0.05
           for pos, _, _, sc in ps):
        return False
    nouns = [g for pos, g, _, _ in ps if pos == "NOUN"]
    if all("datv" in g for g in nouns):
        return False  # продавая друг другу места
    if all("ablt" in g for g in nouns) and head != i - 1:
        return False  # поприжгли огнём их гнёзда
    k, n = head - 1, 0
    while joined(k) and n < 2 and low[k] not in _PREP_ALL and (
            low[k] in _POSS or _first(low[k])[0] in ("ADJF", "PRTF", "NUMR", "NPRO")):
        k, n = k - 1, n + 1
    if joined(k) and low[k] in _PREP_ALL:
        # после предлога только винительный падеж (на середину озера); «у девушки глаза», «в его корпусе дыры»,
        # «через двадцать лет поля» нет
        return all("accs" in g for g in nouns)
    return True


def _tense_pick(i: int, low: List[str], sid: List[int]) -> Optional[str]:
    """узна́ет (совершенный вид, будущее время), если на это указывают слова предложения: «если, когда» раньше
    («если об этом узна́ет мама», «когда вы узна́ете»), «никто, никогда» прямо перед («никто не узна́ет») или
    другой глагол будущего времени без глаголов настоящего («узна́ет кто, разгромят всю семью»).
    Настоящее время не подсказывает узнаёт: «никто не знает … и никто не узна́ет», «мы узна́ем, кто собирается»;
    прошедшее тоже: «показалось, что он узнаёт» и «думал, что узна́ет». Иначе решают модели."""
    perf = _TENSE[low[i]][0]
    before = [k for k in range(i) if sid[k] == sid[i]]
    p = f = 0
    for k, w in enumerate(low):
        if k == i or sid[k] != sid[i]:
            continue
        pos, g, _ = _first(w)
        if pos == "VERB" and "pres" in g:
            p += 1
        elif pos == "VERB" and "futr" in g:
            f += 1
    if any(low[k] == "если" for k in before) or any(low[k] in ("никто", "ничего", "никогда") for k in before[-3:]):
        return perf
    if any(low[k] == "когда" for k in before) and not p:
        return perf  # но «когда испытуемый рассматривает объект, узнаёт лицо»: настоящее время
    return perf if f and not p else None


def _special_pick(i: int, low: List[str], sid: List[int], toks: List[str], gaps: List[str]) -> Optional[str]:
    w = low[i]

    def joined(k: int) -> bool:
        return 0 <= k < len(low) - 1 and sid[k] == sid[i] and sid[k + 1] == sid[i] and not gaps[k + 1].strip()

    prev = low[i - 1] if joined(i - 1) else ""
    nxt = low[i + 1] if joined(i) else ""
    if w in _VYHOD:
        if prev in _OBJ_PRON or (prev and _is_adv(prev) and i > 1 and joined(i - 2) and low[i - 2] in _OBJ_PRON):
            return _VYHOD[w]
        return None
    if w in _TENSE:
        return _tense_pick(i, low, sid)
    if w == "берег":
        return "бер+ёг" if prev in _BEREG_VERB_PREV or nxt in _BEREG_VERB_NEXT else "б+ерег"
    if w == "вещей":
        return None if nxt and any(pos == "NOUN" and "femn" in g and "sing" in g for pos, g, _, _ in _parses(nxt)) \
            else "вещ+ей"
    if w == "самой":
        # «той са́мой» (тот самый); «само́й себе», «в само́й этой пустоте», «в само́й России» (сама);
        # «на са́мой границе» и «в само́й кухне» по словам не различить: решают модели
        if prev in ("той", "этой"):
            return "с+амой"
        if nxt in _SAMOI_PRON or (nxt and toks[i + 1][:1].isupper()):
            return "сам+ой"
        return None
    if w == "села":
        if prev in _GEN_PREP_N or (prev and _mod_gen_sg(prev, "neut")):
            return "сел+а"
        if prev and _mod_pl(toks[i - 1], prev):
            return "с+ёла"
        if prev == "и" and joined(i - 2) and any(
                pos == "NOUN" and ("gent" in g or "plur" in g and ("nomn" in g or "accs" in g))
                for pos, g, _, _ in _parses(low[i - 2])):
            return None  # города и сёла, из города и села (но «постояла с минуту и села»)
        if prev in _SELA_VERB_PREV or not prev:
            return "с+ела" if prev or nxt in _SELA_VERB_NEXT else None
        ps = _parses(prev)
        if ps and ps[0][0] in ("NOUN", "NPRO"):
            if any("nomn" in g and "femn" in g and "sing" in g for pos, g, _, _ in ps if pos in ("NOUN", "NPRO")):
                return "с+ела"  # мать села, Лиза села
            return "сел+а"     # окраине села, жители села
        return "с+ела" if nxt in _SELA_VERB_NEXT else None
    return None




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


def _rule_pick(i: int, word: str, low: List[str], sid: List[int], gap_before: str = "") -> Optional[str]:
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
        if w == "своему" and prev == "по" and "-" in gap_before:
            return "св+оему"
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
    (_LOC, _PHRASE, _ALWAYS, _NUMBER, вид и время глагола). Слова с «+» или с ё (автор уже решил) не трогает."""
    toks = list(TOK.finditer(text))
    low = [_norm(m.group()) for m in toks]
    if not any(w in _CTX or w in _RULE_WORDS for w in low):
        return text
    ends = [m.start() for m in _SENT_END.finditer(text)]
    import bisect
    sid = [bisect.bisect_right(ends, m.start()) for m in toks]
    words = [m.group() for m in toks]
    gaps = [text[(toks[k - 1].end() if k else 0):m.start()] for k, m in enumerate(toks)]
    out, last = [], 0
    for i, m in enumerate(toks):
        w = m.group()
        if "+" in w or "ё" in w or "Ё" in w or (low[i] not in _CTX and low[i] not in _RULE_WORDS):
            continue
        if low[i] == "губы" and i > 0 and sid[i - 1] == sid[i] and _adj_fem_sg(low[i - 1], ("gent",)):
            pick = "губ+ы"  # с оттопыренной губы́, уголок нижней губы́
        elif low[i] in _CTX:
            pick = _ctx_pick(i, low, sid)
        elif low[i] in _NUMBER:
            pick = _number_pick(i, low, sid, words, gaps)
        elif low[i] in _VYHOD or low[i] in _TENSE or low[i] in ("берег", "села", "вещей", "самой"):
            pick = _special_pick(i, low, sid, words, gaps)
        else:
            pick = _rule_pick(i, w, low, sid, gap_before=gaps[i])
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


_IF_WORDS = {"если", "когда", "коли", "ежели"}


def _ite_future(i: int, low: List[str], sid: List[int]) -> bool:
    """Глагол на -ите здесь не повелительное наклонение (получи́те), а будущее или настоящее время (полу́чите):
    «вы» за 1-3 слова до него, «если/когда» раньше в предложении или «прибавьте … и получите»."""
    w = low[i]
    if not w.endswith("ите"):
        return False
    ps = _parses(w)
    if not (any("impr" in g for _, g, _, _ in ps) and any("2per" in g and ("futr" in g or "pres" in g)
                                                          for _, g, _, _ in ps)):
        return False
    same = [k for k in range(max(0, i - 3), i) if sid[k] == sid[i]]
    if any(low[k] == "вы" for k in same):
        return True
    before = [k for k in range(i) if sid[k] == sid[i]]
    if any(low[k] in _IF_WORDS for k in before):
        return True
    return i > 0 and low[i - 1] == "и" and any(low[k].endswith("те") and any("impr" in g for _, g, _, _ in _parses(low[k]))
                                              for k in before[:-1])


def resolve_line(text: str, silero: str, rua: str, kinds: List[str]) -> Tuple[str, List[list]]:
    """Текст реплики с «+» RUAccent там, где по правилу прав он, и список спорных слов [слово, S, R, выбор]."""
    found = list(TOK.finditer(text))
    toks_s, toks_r = TOK.findall(silero), TOK.findall(rua)
    if not (len(found) == len(toks_s) == len(toks_r) == len(kinds)):
        return text, []
    low = [_norm(m.group()) for m in found]
    ends = [m.start() for m in _SENT_END.finditer(text)]
    import bisect
    sid = [bisect.bisect_right(ends, m.start()) for m in found]
    out, last, disputes = [], 0, []
    for n, (m, s, r, kind) in enumerate(zip(found, toks_s, toks_r, kinds)):
        w = m.group()
        if kind != "omo" or "+" in w or sum(ch in VOWELS for ch in w) < 2:
            continue
        si, ri = stress_index(s), stress_index(r)
        if ri is None or si == ri:
            continue
        pick = choose(w, s, r)
        if _ite_future(n, low, sid):
            nv = sum(ch in VOWELS for ch in w)
            pick = "R" if si == nv - 2 else "S" if ri == nv - 2 else pick  # не ударение на -и́те
        disputes.append([w, s, r, pick])
        if pick == "R":
            out += [text[last:m.start()], put_stress(w, ri, r)]
            last = m.end()
    return "".join(out) + text[last:], disputes


def resolve(script: List[Dict], accentor: Callable, cache_path: Optional[str] = None,
            batch: int = 48, progress: Optional[Callable[[int, int], None]] = None,
            save_every: int = 10) -> Tuple[List[Dict], Dict]:
    """Проходит сценарий: в спорных омографах ставит «+» по правилу. Возвращает (сценарий, статистика).
    progress(сделано, всего) зовётся после каждой пачки: на книгу это 15-20 минут, без него журнал молчит.
    Кэш пишется каждые save_every пачек: отмена или обрыв посреди книги не теряет сделанное."""
    from src import espeech_link
    stats = {"lines": 0, "disputes": 0, "rua": 0, "skipped": False}
    cache: Dict[str, list] = {}
    if cache_path and os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as _hf:
                cache = json.load(_hf)
        except (OSError, ValueError):
            cache = {}

    def key(t: str) -> str:
        return hashlib.sha256(f"{VERSION}|{t}".encode("utf-8")).hexdigest()[:24]

    def save():
        if cache_path:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            tmp = cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
            os.replace(tmp, cache_path)

    todo = [i for i, e in enumerate(script) if (e.get("text") or "").strip() and key(e["text"]) not in cache]
    if todo:
        base = espeech_link.find()[0]
        if not base:
            stats["skipped"] = True
            return script, stats
        for n, k in enumerate(range(0, len(todo), batch), 1):
            idx = todo[k:k + batch]
            texts = [script[i]["text"] for i in idx]
            marked, kinds = _accent_batch(base, [t.replace("+", "") for t in texts])
            for t, rua, kd in zip(texts, marked, kinds):
                new, disputes = resolve_line(t, accentor(t, stress_single_vowel=False), rua, kd)
                cache[key(t)] = [new, disputes]
            if progress:
                progress(min(k + batch, len(todo)), len(todo))
            if n % save_every == 0:
                save()
        save()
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
