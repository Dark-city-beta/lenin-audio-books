"""
Парсер FB2 файлов для Lenin Books 0.3.
FB2 — это XML-формат. Извлекаем текст, оглавление, метаданные книги и обложку.
"""
from lxml import etree
from typing import List, Dict, Optional
import os
import re
import base64
import io

try:
    from PIL import Image
except ImportError:
    Image = None

# Пространство имён FB2
FB2_NS = "http://www.gribuser.ru/xml/fictionbook/2.0"
NS = {"fb": FB2_NS}


def parse_fb2(filepath: str) -> List[Dict]:
    """
    Парсит FB2 файл и возвращает список параграфов.
    
    Каждый параграф — словарь:
    {"type": "chapter_title" | "paragraph" | "empty_line", "text": "..."}
    """
    tree = etree.parse(filepath)
    root = tree.getroot()
    
    paragraphs = []
    
    bodies = root.findall(f".//{{{FB2_NS}}}body")
    
    for body in bodies:
        body_name = body.get("name", "")
        if body_name in ("notes", "footnotes"):
            continue
        _process_sections(body, paragraphs)
    
    paragraphs = [p for p in paragraphs if p["text"].strip()]
    return paragraphs


def extract_fb2_metadata(filepath: str) -> Dict[str, str]:
    """Извлекает название книги и автора из <description> FB2."""
    meta = {"title": "", "author": "Неизвестный автор"}
    try:
        tree = etree.parse(filepath)
        root = tree.getroot()
        
        # Название
        book_title = root.find(f".//{{{FB2_NS}}}book-title")
        if book_title is not None and book_title.text:
            meta["title"] = book_title.text.strip()
            
        # Автор
        first_name = root.find(f".//{{{FB2_NS}}}author/{{{FB2_NS}}}first-name")
        last_name = root.find(f".//{{{FB2_NS}}}author/{{{FB2_NS}}}last-name")
        author_parts = []
        if first_name is not None and first_name.text:
            author_parts.append(first_name.text.strip())
        if last_name is not None and last_name.text:
            author_parts.append(last_name.text.strip())
            
        if author_parts:
            meta["author"] = " ".join(author_parts)
    except Exception as e:
        print(f"  [FB2 META] Ошибка чтения метаданных: {e}", flush=True)

    if not meta["title"]:
        meta["title"] = os.path.splitext(os.path.basename(filepath))[0]

    return meta


def extract_fb2_cover(filepath: str, output_image_path: str) -> Optional[str]:
    """
    Извлекает изображение обложки из FB2, конвертирует в валидный JPEG
    (макс 1000x1000 RGB) и сохраняет в output_image_path.
    """
    try:
        tree = etree.parse(filepath)
        root = tree.getroot()

        # 1. Ищем id обложки в coverpage
        cover_id = None
        cover_image = root.find(f".//{{{FB2_NS}}}coverpage/{{{FB2_NS}}}image")
        if cover_image is not None:
            href = cover_image.get("{http://www.w3.org/1999/xlink}href", "")
            if href.startswith("#"):
                cover_id = href[1:]

        # 2. Ищем элемент <binary>
        binary_elem = None
        if cover_id:
            binary_elem = root.find(f".//{{{FB2_NS}}}binary[@id='{cover_id}']")

        if binary_elem is None:
            # Fallback: ищем любой binary с 'cover' в id
            for b in root.findall(f".//{{{FB2_NS}}}binary"):
                bid = b.get("id", "").lower()
                if "cover" in bid:
                    binary_elem = b
                    break

        if binary_elem is None or not binary_elem.text:
            return None

        # 3. Декодируем base64
        raw_b64 = re.sub(r"\s+", "", binary_elem.text)
        img_bytes = base64.b64decode(raw_b64)

        if Image:
            # Валидация и нормализация через Pillow
            img = Image.open(io.BytesIO(img_bytes))
            if img.mode != "RGB":
                img = img.convert("RGB")
            # Ограничиваем размер до 1000x1000
            img.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
            os.makedirs(os.path.dirname(output_image_path) or ".", exist_ok=True)
            img.save(output_image_path, format="JPEG", quality=90)
        else:
            with open(output_image_path, "wb") as f:
                f.write(img_bytes)

        print(f"  [FB2 COVER] Обложка успешно извлечена: {output_image_path}", flush=True)
        return output_image_path
    except Exception as e:
        print(f"  [FB2 COVER] Предупреждение: не удалось извлечь обложку: {e}", flush=True)
        return None


def _get_all_text(element) -> str:
    text = "".join(element.itertext())
    return _clean_text(text)


def _process_sections(element, paragraphs: list):
    for child in element:
        tag = child.tag
        if tag.startswith("{"):
            tag = tag.split("}")[1]
            
        if tag == "section":
            _process_sections(child, paragraphs)
        elif tag == "title":
            text = _get_all_text(child)
            if text:
                paragraphs.append({"type": "chapter_title", "text": text})
        elif tag == "p":
            text = _get_all_text(child)
            if text:
                paragraphs.append({"type": "paragraph", "text": text})
        elif tag == "empty-line":
            paragraphs.append({"type": "empty_line", "text": ""})
        elif tag == "poem":
            poem_lines = []
            for stanza in child.findall(f".//{{{FB2_NS}}}stanza"):
                for v in stanza.findall(f".//{{{FB2_NS}}}v"):
                    text = _get_all_text(v)
                    if text:
                        poem_lines.append(text)
            if poem_lines:
                paragraphs.append({"type": "paragraph", "text": "\n".join(poem_lines)})
        elif tag == "epigraph":
            for p in child.findall(f".//{{{FB2_NS}}}p"):
                text = _get_all_text(p)
                if text:
                    paragraphs.append({"type": "paragraph", "text": text})


def _clean_text(text: str) -> str:
    text = re.sub(r'\s+', ' ', text)
    return text.strip()
