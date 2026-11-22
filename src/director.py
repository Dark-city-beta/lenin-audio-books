import json
import re
from pydantic import BaseModel, Field
from typing import List
from llama_cpp import Llama
from src.memory import CharacterMemory

class AudioSegment(BaseModel):
    role: str = Field(description="Тип реплики: 'narrator' (рассказчик, авторский текст) или 'character' (прямая речь персонажа).")
    character_name: str = Field(description="Имя персонажа, который говорит. Если это рассказчик, оставьте поле пустым или напишите 'narrator'.", default="")
    gender: str = Field(description="Пол говорящего: 'male', 'female', или '' если пол неизвестен/неприменимо.", default="")
    text: str = Field(description="Сам текст реплики для озвучивания.")

class SceneScript(BaseModel):
    segments: List[AudioSegment]

class Director:
    """The AI Director that reads paragraphs and outputs structured scripts."""
    
    def __init__(self, model_path: str, memory: CharacterMemory, n_gpu_layers=-1, n_ctx=4096):
        print(f"[DIRECTOR] Загрузка LLM в видеопамять (GPU)...")
        # Инициализируем Llama-cpp с оффлоадом на GPU (n_gpu_layers=-1 означает все слои на GPU)
        self.llm = Llama(
            model_path=model_path,
            n_gpu_layers=n_gpu_layers,
            n_ctx=n_ctx,
            verbose=False # Можно поставить True для отладки
        )
        self.memory = memory
        print("[DIRECTOR] Модель успешно загружена в VRAM.")

    def analyze_paragraph(self, text: str) -> list[dict]:
        """Отправляет текст в LLM и возвращает список реплик с voice_id."""
        
        system_prompt = (
            "Ты — опытный Режиссер аудиокниг. Твоя задача брать отрывок текста книги на русском языке и разбивать его на сценарий для многоголосой озвучки.\n\n"
            "ПРАВИЛА РАЗБОРА ДИАЛОГОВ:\n"
            "1. ОБЯЗАТЕЛЬНО отделяй слова автора (narrator) от прямой речи персонажей (character).\n"
            "2. Все, что находится внутри кавычек («») или начинается с тире (—) — это ПРЯМАЯ РЕЧЬ (character).\n"
            "3. Описания действий и авторские ремарки («сказал он», «ответил волк» и т.п.) — это АВТОРСКИЙ ТЕКСТ (narrator).\n"
            "4. Внимательно следи за диалогами. Если реплики идут подряд (через кавычки или тире), это разговор двух или более персонажей. Чередуй их логически, даже если автор не пишет, кто именно это сказал.\n"
            "5. Понимай имя и пол персонажа из контекста всего отрывка.\n"
            "6. СОХРАНЯЙ ИСХОДНЫЙ ТЕКСТ ДОСЛОВНО. Не меняй ни одной буквы, не удаляй слова, не сокращай.\n"
            "7. Если в одном предложении есть и слова автора, и прямая речь (например: «Привет», — сказал он), разбивай это на ДВА отдельных объекта в JSON (сначала реплика персонажа, потом авторский текст).\n\n"
            "Верни результат СТРОГО в формате JSON списка объектов с полями: role, character_name, gender, text."
        )

        user_prompt = f"Отрывок для разбора:\n\n{text}"

        response = self.llm.create_chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            response_format={
                "type": "json_object",
                "schema": SceneScript.model_json_schema()
            },
            temperature=0.1, # Низкая температура для максимальной точности
            max_tokens=2048
        )

        try:
            result_json_str = response['choices'][0]['message']['content']
            scene_data = json.loads(result_json_str)
            segments = scene_data.get("segments", [])
        except Exception as e:
            print(f"[DIRECTOR] Ошибка парсинга ответа LLM: {e}")
            segments = [{"role": "narrator", "character_name": "", "gender": "", "text": text}]

        # Пост-обработка: ловим диалоги, которые LLM пропустила
        segments = self._post_process_segments(segments)
        
        # Дополняем каждый сегмент voice_id из памяти
        final_script = []
        for seg in segments:
            role = seg.get("role", "narrator")
            char_name = seg.get("character_name", "")
            
            if role == "character" and char_name and char_name.lower() != "narrator":
                gender = seg.get("gender", "male")
                voice_id = self.memory.get_or_assign_voice(char_name, gender)
            else:
                voice_id = self.memory.get_narrator_voice()
                role = "narrator"
                
            final_script.append({
                "role": role,
                "character_name": char_name,
                "voice_id": voice_id,
                "text": seg.get("text", "")
            })
            
        return final_script

    def _post_process_segments(self, segments: list) -> list:
        """Страховочная сетка: если LLM пометила прямую речь как narrator, исправляем.
        
        Логика: в диалогах обычно чередуются 2 собеседника. Если мы видим 
        подряд идущие реплики (через «» или —), мы чередуем их между 
        Персонаж_А и Персонаж_Б. Это гарантирует 3 голоса: автор + 2 персонажа.
        """
        # Паттерн для обнаружения прямой речи в русском тексте
        dialogue_pattern = re.compile(r'^\s*[—–\-]\s|^\s*[«"]')
        
        # Два чередующихся "неизвестных" персонажа
        speaker_a = "Персонаж_А"
        speaker_b = "Персонаж_Б"
        last_speaker = None  # Кто говорил последним
        
        processed = []
        for seg in segments:
            text = seg.get("text", "").strip()
            role = seg.get("role", "narrator")
            
            # Если LLM пометила как narrator, но текст начинается с маркера диалога
            if role == "narrator" and dialogue_pattern.match(text):
                seg["role"] = "character"
                
                # Если у LLM уже есть имя персонажа — используем его
                if seg.get("character_name") and seg["character_name"].lower() not in ("", "narrator"):
                    last_speaker = seg["character_name"]
                else:
                    # Чередуем между А и Б
                    if last_speaker == speaker_a:
                        seg["character_name"] = speaker_b
                        last_speaker = speaker_b
                    else:
                        seg["character_name"] = speaker_a
                        last_speaker = speaker_a
                        
                if not seg.get("gender"):
                    seg["gender"] = "male"
            else:
                # Narrator прерывает последовательность диалога — НЕ сбрасываем last_speaker,
                # чтобы после авторской ремарки ("сказал он") продолжить чередование корректно
                pass
                    
            processed.append(seg)
            
        return processed

    def unload_model(self):
        """Полностью выгружает LLM из видеопамяти, чтобы освободить место для TTS."""
        print("[DIRECTOR] Очистка видеопамяти: выгрузка LLM...")
        del self.llm
        self.llm = None
        # Вызов сборщика мусора (можно добавить gc.collect() если нужно)
        import gc
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        print("[DIRECTOR] VRAM очищена.")
