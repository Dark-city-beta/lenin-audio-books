import os
import re
from bs4 import BeautifulSoup

class TextParser:
    """Class for parsing text from txt and fb2 files into clean paragraphs."""
    
    def __init__(self):
        pass
        
    def clean_text(self, text: str) -> str:
        # Убираем лишние пробелы (но НЕ переводы строк — они важны для диалогов)
        text = re.sub(r'[^\S\n]+', ' ', text)  # заменяем пробелы/табы, но не \n
        return text.strip()

    def _split_dialogue_lines(self, text: str) -> list[str]:
        """Разбивает текст на отдельные реплики и блоки авторского текста.
        
        Каждая строка, начинающаяся с маркера диалога (—, –, -, «, ") 
        становится отдельным параграфом. Строки без маркеров группируются в блоки.
        """
        lines = text.split('\n')
        result = []
        narrator_buffer = []
        
        dialogue_marker = re.compile(r'^\s*[—–\-]\s|^\s*[«"]')
        
        for line in lines:
            stripped = line.strip()
            if not stripped:
                # Пустая строка — сброс буфера рассказчика
                if narrator_buffer:
                    result.append(' '.join(narrator_buffer))
                    narrator_buffer = []
                continue
            
            if dialogue_marker.match(stripped):
                # Это диалог — сначала сбрасываем буфер рассказчика
                if narrator_buffer:
                    result.append(' '.join(narrator_buffer))
                    narrator_buffer = []
                # Добавляем реплику как отдельный параграф
                result.append(stripped)
            else:
                # Это авторский текст — пакуем в буфер
                narrator_buffer.append(stripped)
        
        # Сброс остатков буфера
        if narrator_buffer:
            result.append(' '.join(narrator_buffer))
        
        return result

    def parse_txt(self, filepath: str) -> list[str]:
        paras = []
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
            
            # Шаг 1: Разбиваем каждую строку с диалоговым маркером в отдельный параграф
            raw_paragraphs = self._split_dialogue_lines(content)
            
            for p in raw_paragraphs:
                cleaned = p.strip()
                if cleaned:
                    paras.append(cleaned)
        return paras

    def parse_fb2(self, filepath: str) -> list[str]:
        paras = []
        with open(filepath, 'r', encoding='utf-8') as f:
            # Использование lxml/xml-парсера более надежно извлекает все теги 'p', игнорируя неймспейсы
            soup = BeautifulSoup(f, 'lxml-xml')
            
        # Текст обычно лежит в body, исключая body name="notes" (сноски)
        bodies = soup.find_all('body')
        for body in bodies:
            if body.get('name') == 'notes':
                continue
            
            for p_tag in body.find_all('p'):
                text = p_tag.get_text()
                cleaned = self.clean_text(text)
                if cleaned:
                    paras.append(cleaned)
                    
        return paras
        
    def parse_file(self, filepath: str) -> list[str]:
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Файл не найден: {filepath}")
            
        ext = os.path.splitext(filepath)[1].lower()
        if ext == '.txt':
            return self.parse_txt(filepath)
        elif ext == '.fb2':
            return self.parse_fb2(filepath)
        else:
            raise ValueError(f"Неподдерживаемый формат: {ext}. Ожидается .txt или .fb2")

if __name__ == "__main__":
    # Тестовый блок при запуске напрямую
    print("Парсер готов к работе.")
