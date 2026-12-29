"""
Регрессионные тесты v0.9.9: ударение Варх+аммер и защита диалогов от кражи реплик общими эпитетами.
Запуск: venv/bin/python3 tests/check_v099_dialog_and_stress.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import stress, text_utils
from src.llm_dialog_tagger import (
    Roster,
    explicit_speakers,
    stabilize_two_party_scenes,
)

errors = []
ok_count = 0


def check(cond: bool, msg: str) -> None:
    global ok_count
    if cond:
        ok_count += 1
        print(f"  [ OK ] {msg}")
    else:
        errors.append(msg)
        print(f"  [FAIL] {msg}")


def test_warhammer_stress() -> None:
    print("1. Ударение в слове Warhammer / Вархаммер (на второе А)")
    c = text_utils.clean_for_tts("Warhammer 40000: Ересь Хоруса", keep_ellipsis=True)
    check("Варх+аммер" in c and "В+архаммер" not in c, f"латиница: {c!r}")

    forms = stress.load_forms(None, "", universe="warhammer40k")
    for src, want in [
        ("Вархаммер", "Варх+аммер"),
        ("Вархаммера", "Варх+аммера"),
        ("Вархаммере", "Варх+аммере"),
        ("Вархамер", "Варх+амер"),
    ]:
        got = stress.apply(src, forms)
        check(got == want, f"кириллица {src!r} -> {got!r} (ожидалось {want!r})")


def test_roster_generic_and_ambiguous_aliases() -> None:
    print("2. Roster не привязывает общие эпитеты и спорные алиасы")
    r = Roster()
    r.add("Легионер", "male", ["воин", "невидимый собеседник"])
    r.add("Атхарва", "male", ["воин", "легионер", "Магистр Атхарва"])
    check("воин" not in r.alias, "общий эпитет 'воин' не попал в r.alias")
    check("легионер" not in r.alias, "общий эпитет 'легионер' не попал в r.alias")

    # Спорный не-общий алиас у двух разных героев становится ambiguous
    r.add("Иван", "male", ["Рыжий"])
    r.add("Пётр", "male", ["Рыжий"])
    check("рыжий" in r.ambiguous_aliases and "рыжий" not in r.alias,
          "коллизирующий алиас 'Рыжий' помечен спорным и удален из r.alias")


def test_explicit_speakers_no_theft() -> None:
    print("3. explicit_speakers не крадет реплики по ремаркам 'сказал воин' / 'напомнил легионер'")
    r = Roster()
    r.add("Легионер", "male", ["воин"])
    r.add("Атхарва", "male", ["воин", "легионер"])
    r.add("Форрикс", "male", [])
    r.add("Фальк", "male", [])
    r.add("Городовой", "male", [])
    r.add("Очумелов", "male", [])

    sc = [
        {"type": "dialogue", "speaker": "Атхарва", "gender": "male", "text": "- Грозовой фронт идет.", "pid": 1},
        {"type": "narrator", "text": "сказал воин.", "pid": 1},
        {"type": "dialogue", "speaker": "Форрикс", "gender": "male", "text": "- Клянусь уберечь тебя.", "pid": 2},
        {"type": "narrator", "text": "пообещал Железный Воин.", "pid": 2},
        {"type": "dialogue", "speaker": "Фальк", "gender": "male", "text": "- Это было понятно заранее.", "pid": 3},
        {"type": "narrator", "text": "напомнил легионер.", "pid": 3},
        # Чеховский контрольный кейс: уникальная роль 'городовой' продолжает работать
        {"type": "dialogue", "speaker": "Очумелов", "gender": "male", "text": "- А может, генеральская...", "pid": 4, "is_thought": True},
        {"type": "narrator", "text": "думает вслух городовой.", "pid": 4},
        # Имя собственное в ремарке по-прежнему исправляет ошибку LLM
        {"type": "dialogue", "speaker": "Фальк", "gender": "male", "text": "- Иди вперед.", "pid": 5},
        {"type": "narrator", "text": "сказал Форрикс.", "pid": 5},
    ]
    explicit_speakers(sc, r)
    check(sc[0]["speaker"] == "Атхарва", f"ремарка 'сказал воин' не украла Атхарву: {sc[0]['speaker']}")
    check(sc[2]["speaker"] == "Форрикс", f"ремарка 'пообещал Железный Воин' не украла Форрикса: {sc[2]['speaker']}")
    check(sc[4]["speaker"] == "Фальк", f"ремарка 'напомнил легионер' не украла Фалька: {sc[4]['speaker']}")
    check(sc[6]["speaker"] == "Городовой" and not sc[6]["is_thought"],
          f"чеховский 'городовой' продолжает работать: {sc[6]['speaker']}")
    check(sc[8]["speaker"] == "Форрикс", f"имя собственное 'сказал Форрикс' по-прежнему правит: {sc[8]['speaker']}")


def test_stabilize_two_party_scenes() -> None:
    print("4. stabilize_two_party_scenes сглаживает 1-2-репликовые выбросы и бережет 3-го участника")
    r = Roster()
    for name, g in [("Магнус", "male"), ("Легионер", "male"), ("Атхарва", "male"),
                    ("Фозис Т’Кар", "male"), ("Азек Ариман", "male"),
                    ("Пертурабо", "male"), ("Фальк", "male"), ("Харкор", "male"), ("Нико Ашкали", "female")]:
        r.add(name, g, [])

    def D(spk, txt, pid, g="male"):
        return {"type": "dialogue", "speaker": spk, "gender": g, "text": txt, "pid": pid}

    def N(txt, pid):
        return {"type": "narrator", "text": txt, "pid": pid}

    # 4a. Выброс Атхарвы в прологе (Магнус <-> Легионер, ремарка 'отозвался легионер')
    sc1 = [
        D("Легионер", "- Да, ты наделаешь своих.", 1),
        D("Магнус", "- Тот, чье лицо ты носишь, погиб на Терре.", 2),
        D("Атхарва", "- И что?", 3), N("отозвался легионер.", 3),
        D("Атхарва", "- Гибель тела - нестрашная вещь.", 4),
        D("Магнус", "- Я почувствовал, как он отпустил нить.", 5),
        D("Легионер", "- Но перерезал ее ты.", 6),
    ]
    ch1 = stabilize_two_party_scenes(sc1, r)
    check(len(ch1) == 2 and sc1[2]["speaker"] == "Легионер" and sc1[4]["speaker"] == "Легионер",
          f"выброс в прологе сглажен обратно в Легионер (changes={ch1})")

    # 4b. Настоящий 3-й участник с ремаркой имени ('сообщил Ариман') НЕ трогается
    sc2 = [
        D("Фозис Т’Кар", "- Он запретил помогать.", 10),
        D("Магнус", "- Сколько я пробыл без сознания?", 11),
        D("Азек Ариман", "- День и ночь,", 12), N("сообщил Ариман.", 12),
        D("Магнус", "- Что я пропустил?", 13),
        D("Фозис Т’Кар", "- Моргенштерн гибнет.", 14),
    ]
    ch2 = stabilize_two_party_scenes(sc2, r)
    check(not ch2 and sc2[2]["speaker"] == "Азек Ариман",
          f"настоящая реплика Аримана сохранена (changes={ch2})")

    # 4c. Вход нового голоса по воксу ('в воксе чей-то настойчивый голос') НЕ трогается
    sc3 = [
        D("Фальк", "- Что дальше?", 20),
        D("Пертурабо", "- Спасти невинных.", 21),
        N("Барбан услышал в воксе чей-то настойчивый голос.", 22),
        D("Харкор", "- Нас атакуют! Прорвались в ворота!", 23),
        D("Пертурабо", "- Помнишь, что я говорил?", 24),
        D("Фальк", "- Да, и?", 25),
    ]
    ch3 = stabilize_two_party_scenes(sc3, r)
    check(not ch3 and sc3[3]["speaker"] == "Харкор",
          f"передача по воксу от Харкора сохранена (changes={ch3})")

    # 4d. Реплика персонажа другого пола НЕ склеивается
    sc4 = [
        D("Легионер", "- Мы идем.", 30),
        D("Магнус", "- Куда?", 31),
        D("Нико Ашкали", "- Осторожно!", 32, g="female"),
        D("Магнус", "- Что это?", 33),
        D("Легионер", "- Ничего.", 34),
    ]
    ch4 = stabilize_two_party_scenes(sc4, r)
    check(not ch4 and sc4[2]["speaker"] == "Нико Ашкали",
          f"реплика другого пола сохранена (changes={ch4})")


def test_series_skips_generic_roles() -> None:
    print("5. series.update() и set_voice() не сохраняют общие ролевые имена (Легионер/Воин/Солдат)")
    import shutil, tempfile
    from src import series
    tmp = tempfile.mkdtemp(prefix="lenin_t0910_ser_")
    orig_dir = series.SERIES_DIR
    try:
        series.SERIES_DIR = tmp
        sc = [
            {"type": "dialogue", "speaker": "Азек Ариман", "gender": "male", "voice": "usr_rs021_uverennyy", "text": "Вперед."},
            {"type": "dialogue", "speaker": "Император", "gender": "male", "voice": "wh40k_emperor", "text": "Слушай."},
            {"type": "dialogue", "speaker": "Легионер", "gender": "male", "voice": "usr_rs001_brutal", "text": "Есть!"},
            {"type": "dialogue", "speaker": "Воин", "gender": "male", "voice": "usr_rs001_brutal", "text": "Да."},
        ]
        series.update("ТестСерия", "book1.fb2", sc)
        saved = series.load("ТестСерия")["characters"]
        check("Азек Ариман" in saved and "Император" in saved,
              f"именные герои сохранены в серию: {sorted(saved.keys())}")
        check("Легионер" not in saved and "Воин" not in saved,
              f"общие роли Легионер/Воин не попали в серию: {sorted(saved.keys())}")
        check(series.set_voice("ТестСерия", "Легионер", "wtc_geralt") is False,
              "set_voice отклоняет общую роль Легионер")
    finally:
        series.SERIES_DIR = orig_dir
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_warhammer_stress()
    test_roster_generic_and_ambiguous_aliases()
    test_explicit_speakers_no_theft()
    test_stabilize_two_party_scenes()
    test_series_skips_generic_roles()
    print(f"\nИтого: {ok_count} OK, {len(errors)} FAIL")
    if errors:
        print("ОШИБКИ:", errors)
        sys.exit(1)
