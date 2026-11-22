#!/usr/bin/env python3
"""
Тест пост-процессора: симуляция работы pipeline на басне "Волк и кот".
Мы эмулируем ХУДШИЙ случай — LLM пометила ВСЁ как narrator.
Затем пост-процессор ловит диалоги по маркерам.
"""
import re
import json

# === 1. ТЕКСТ БАСНИ ===
fable_text = """Басня Крылова «Волк и кот» - поучительный рассказ о том, как важно дружить с окружающими и не делать им зла. Главный герой басни – загнанный Волк, ищет для себя хоть какой-нибудь защиты, но не находит, так как успел насолить практически всем вокруг.

Волк из лесу в деревню забежал,
Не в гости, но живот спасая;
За шкуру он свою дрожал:
Охотники за ним гнались и гончих стая.
Он рад бы в первые тут шмыгнуть ворота,
Да то лишь горе,
Что все ворота на запоре.
Вот видит Волк мой на заборе
Кота
И молвит: «Васенька, мой друг! скажи скорее,
Кто здесь из мужичков добрее,
Чтобы укрыть меня от злых моих врагов?
Ты слышишь лай собак и страшный звук рогов!
Все это ведь за мной».
— «Проси скорей Степана;
Мужик предобрый он», — Кот-Васька говорит.
«То так; да у него я ободрал барана»,
«Ну, попытайся ж у Демьяна». -
«Боюсь, что на меня и он сердит:
Я у него унес козленка». -
«Беги ж, вон там живет Трофим». -
«К Трофиму? Нет, боюсь и встретиться я с ним:
Он на меня с весны грозится за ягненка!»
«Ну, плохо ж! — Но авось тебя укроет Клим!»
«Ох, Вася, у него зарезал я теленка!»
«Что вижу, кум! Ты всем в деревне насолил, -
Сказал тут Васька Волку. -
Какую ж ты себе защиту здесь сулил?
Нет, в наших мужичках не столько мало толку,
Чтоб на свою беду тебя спасли они.
И правы, — сам себя вини:
Что ты посеял — то и жни»."""

# === 2. PARSER: разбивка по пустым строкам (как parser.py) ===
def clean_text(text):
    text = re.sub(r'\s+', ' ', text)
    return text.strip()

blocks = re.split(r'\n\s*\n', fable_text)
paragraphs = [clean_text(b) for b in blocks if clean_text(b)]

print("=" * 60)
print(f"ПАРСЕР: Найдено {len(paragraphs)} блоков текста")
print("=" * 60)
for i, p in enumerate(paragraphs):
    print(f"  Блок {i+1}: {p[:80]}...")
print()

# === 3. WORST CASE LLM: всё помечено как narrator ===
# Имитируем: LLM разбивает на строки и помечает всё как narrator
llm_segments = []
for block in paragraphs:
    llm_segments.append({
        "role": "narrator",
        "character_name": "",
        "gender": "",
        "text": block
    })

# Но в реальности LLM разбивает детальнее. Имитируем разбивку по отдельным элементам:
detailed_segments = []
for block in paragraphs:
    # Разбиваем по паттернам прямой речи и авторского текста
    parts = re.split(r'(?=— )|(?=«)', block)
    for part in parts:
        part = part.strip()
        if part:
            detailed_segments.append({
                "role": "narrator",
                "character_name": "",
                "gender": "",
                "text": part
            })

print("=" * 60)
print(f"LLM ВЫВОД (WORST CASE): {len(detailed_segments)} сегментов, ВСЕ narrator")
print("=" * 60)
print()

# === 4. ПОСТ-ПРОЦЕССОР: ловим диалоги ===
dialogue_pattern = re.compile(r'^\s*[\u2014\u2013\-]\s|^\s*[\u00ab"]')

unknown_counter = 0
processed = []
for seg in detailed_segments:
    text = seg.get("text", "").strip()
    role = seg.get("role", "narrator")
    
    if role == "narrator" and dialogue_pattern.match(text):
        unknown_counter += 1
        seg["role"] = "character"
        if not seg.get("character_name") or seg["character_name"].lower() in ("", "narrator"):
            seg["character_name"] = f"Персонаж_{unknown_counter}"
        if not seg.get("gender"):
            seg["gender"] = "male"
    
    processed.append(seg)

# === 5. РЕЗУЛЬТАТ ===
narrator_count = sum(1 for s in processed if s["role"] == "narrator")
character_count = sum(1 for s in processed if s["role"] == "character")
unique_characters = set(s["character_name"] for s in processed if s["role"] == "character")

print("=" * 60)
print("РЕЗУЛЬТАТ ПОСЛЕ ПОСТ-ПРОЦЕССОРА")
print("=" * 60)
print(f"  Narrator (автор): {narrator_count} реплик")
print(f"  Character (персонажи): {character_count} реплик")
print(f"  Уникальных персонажей: {len(unique_characters)}")
print()

print("=" * 60)
print("ДЕТАЛЬНАЯ РАСКЛАДКА:")
print("=" * 60)
for seg in processed:
    role_icon = "N" if seg["role"] == "narrator" else "C"
    name = seg.get("character_name", "") or "Автор"
    text_preview = seg["text"][:80]
    print(f"  [{role_icon}] [{name:15s}] {text_preview}")

print()
print("=" * 60)
print("ПЕРСОНАЖИ И ИХ РЕПЛИКИ:")
print("=" * 60)
for char_name in sorted(unique_characters):
    lines = [s["text"] for s in processed if s["character_name"] == char_name]
    print(f"\n  {char_name} ({len(lines)} реплик):")
    for line in lines:
        print(f"     -> {line[:100]}")
