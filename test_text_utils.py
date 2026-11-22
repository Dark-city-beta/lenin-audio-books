from src.text_utils import split_into_chunks

# Короткий текст — без изменений
result = split_into_chunks("Привет мир.")
assert len(result) == 1
print("Тест 1 OK:", result)

# Длинный текст — разбивается по предложениям
long_text = "Первое предложение. " * 50  # ~1000 символов
result = split_into_chunks(long_text, max_length=200)
print(f"Тест 2 OK: {len(result)} чанков, макс длина = {max(len(c) for c in result)}")
assert all(len(c) <= 200 for c in result)

# Запятые и предлинная строка без точек
comma_text = "Вот длинная строчка, " * 50
result = split_into_chunks(comma_text, max_length=150)
print(f"Тест 3 OK: {len(result)} чанков, макс длина = {max(len(c) for c in result)}")
assert all(len(c) <= 150 for c in result)

# Пустой текст
result = split_into_chunks("")
assert result == []
print("Тест 4 OK: пустой текст")

print("Все тесты пройдены!")
