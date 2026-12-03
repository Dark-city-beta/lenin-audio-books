#!/usr/bin/env python3
"""
ДИАГНОСТИЧЕСКИЙ ТЕСТ: Проверяет каждый шаг пайплайна на басне.
Запуск: python3 test_pipeline.py
НУЛЕВЫЕ ЗАВИСИМОСТИ — не нужны bs4, torch, llama, ничего.
"""
import re
import json
import os

print("=" * 70)
print("ДИАГНОСТИКА ПАЙПЛАЙНА Lenin Audio Books")
print("=" * 70)

# ============================================================
# ШАГ 0: ЧИТАЕМ ФАЙЛ КАК ЕСТЬ
# ============================================================
filepath = "test_fable.txt"
if not os.path.exists(filepath):
    print(f"ОШИБКА: файл {filepath} не найден!")
    exit(1)

with open(filepath, "r", encoding="utf-8") as f:
    raw_content = f.read()

print(f"\nФайл: {filepath}")
print(f"Размер: {len(raw_content)} байт")
print(f"Строк всего: {len(raw_content.splitlines())}")

# Покажем первые символы каждой строки для отладки
print("\nСЫРЫЕ СТРОКИ ФАЙЛА (первые 60 символов, коды символов в начале):")
for i, line in enumerate(raw_content.splitlines()):
    if line.strip():
        first_chars = [f"U+{ord(c):04X}({c})" for c in line[:3]]
        print(f"  Строка {i+1:2d}: [{' '.join(first_chars)}...] {line[:60]}")
    else:
        print(f"  Строка {i+1:2d}: [пустая]")

# ============================================================
# ШАГ 1: ПАРСЕР (встроенная копия _split_dialogue_lines)
# ============================================================
print("\n" + "=" * 70)
print("ШАГ 1: ПАРСЕР (_split_dialogue_lines)")
print("=" * 70)

dialogue_marker = re.compile(r'^\s*[—–\-]\s|^\s*[«"]')

lines = raw_content.split('\n')
result = []
narrator_buffer = []

for line in lines:
    stripped = line.strip()
    if not stripped:
        if narrator_buffer:
            result.append(' '.join(narrator_buffer))
            narrator_buffer = []
        continue
    
    if dialogue_marker.match(stripped):
        if narrator_buffer:
            result.append(' '.join(narrator_buffer))
            narrator_buffer = []
        result.append(stripped)
    else:
        narrator_buffer.append(stripped)

if narrator_buffer:
    result.append(' '.join(narrator_buffer))

paragraphs = [p.strip() for p in result if p.strip()]

print(f"\nПарсер нашёл {len(paragraphs)} параграфов:\n")
for i, p in enumerate(paragraphs):
    is_dialogue = dialogue_marker.match(p)
    tag = "ДИАЛОГ " if is_dialogue else "АВТОР  "
    print(f"  [{i+1:2d}] {tag}: {p[:80]}")

# ============================================================
# ШАГ 2: НАЗНАЧЕНИЕ РОЛЕЙ
# ============================================================
print("\n" + "=" * 70)
print("ШАГ 2: НАЗНАЧЕНИЕ РОЛЕЙ (чередование А/Б)")
print("=" * 70)

speaker_a = "Персонаж_А"
speaker_b = "Персонаж_Б"
last_speaker = None

full_script = []

for para in paragraphs:
    text = para.strip()
    if not text:
        continue
    
    if dialogue_marker.match(text):
        if last_speaker == speaker_a:
            char_name = speaker_b
        else:
            char_name = speaker_a
        last_speaker = char_name
        
        full_script.append({
            "role": "character",
            "character_name": char_name,
            "voice_id": "aidar" if char_name == speaker_a else "baya",
            "text": text
        })
    else:
        full_script.append({
            "role": "narrator",
            "character_name": "",
            "voice_id": "silero_eugene",
            "text": text
        })

print(f"\nИтоговый сценарий ({len(full_script)} записей):\n")
for i, seg in enumerate(full_script):
    role = seg["role"]
    name = seg.get("character_name", "") or "Автор"
    voice = seg.get("voice_id", "?")
    icon = "N" if role == "narrator" else "C"
    print(f"  [{icon}] голос={voice:15s} [{name:12s}] {seg['text'][:65]}")

narr = sum(1 for s in full_script if s["role"] == "narrator")
char = sum(1 for s in full_script if s["role"] == "character")
chars_a = sum(1 for s in full_script if s.get("character_name") == speaker_a)
chars_b = sum(1 for s in full_script if s.get("character_name") == speaker_b)

print(f"\n  ИТОГО: Автор(eugene)={narr}, Персонаж_А(aidar)={chars_a}, Персонаж_Б(baya)={chars_b}")

os.makedirs("output", exist_ok=True)
with open("output/test_script.json", "w", encoding="utf-8") as f:
    json.dump(full_script, f, ensure_ascii=False, indent=4)
print(f"  Сохранено в output/test_script.json")

print("\n" + "=" * 70)
if char > 0:
    print("РЕЗУЛЬТАТ: ДИАЛОГИ НАЙДЕНЫ! Если TTS всё равно одним голосом —")
    print("           проблема в TTS-движке, не в парсере.")
else:
    print("РЕЗУЛЬТАТ: ДИАЛОГИ НЕ НАЙДЕНЫ! Проблема в парсере/regex.")
    print("           Проверьте кодировку файла и символы тире/кавычек.")
print("=" * 70)
