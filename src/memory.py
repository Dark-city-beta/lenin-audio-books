import os
import json
import random

class CharacterMemory:
    """Manages the database of found characters and assigns persistent voices to them."""
    
    def __init__(self, db_path="characters_db.json"):
        self.db_path = db_path
        self.db = self._load()
        
        # Динамически ищем загруженные сэмплы в папке
        self.available_voices = {
            "male": [],
            "female": [],
            "narrator": ["silero_eugene", "silero_aidar"]
        }
        
        voices_dir = "voices"
        if os.path.exists(voices_dir):
            for filename in os.listdir(voices_dir):
                if filename.endswith(('.wav', '.mp3')):
                    base_name = os.path.splitext(filename)[0]
                    if base_name.startswith('male'):
                        if base_name not in self.available_voices["male"]:
                            self.available_voices["male"].append(base_name)
                    elif base_name.startswith('female'):
                        if base_name not in self.available_voices["female"]:
                            self.available_voices["female"].append(base_name)
                            
        # Если папка пуста, добавим заглушки, чтобы код не падал при random.choice
        if not self.available_voices["male"]:
            self.available_voices["male"] = ["male_1"]
        if not self.available_voices["female"]:
            self.available_voices["female"] = ["female_1"]

    def _load(self) -> dict:
        if os.path.exists(self.db_path):
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                print(f"Ошибка загрузки БД персонажей: {e}. Создана новая пустая БД.")
        return {"characters": {}}

    def _save(self):
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(self.db, f, ensure_ascii=False, indent=4)

    def get_or_assign_voice(self, name: str, gender: str) -> str:
        """Возвращает закрепленный голос для персонажа, или назначает новый."""
        name = name.strip().lower()
        
        if name in self.db["characters"]:
            return self.db["characters"][name]["voice_id"]
            
        print(f"[MEMORY] Обнаружен новый персонаж: {name.capitalize()} (Пол: {gender})")
        
        # Назначаем случайный доступный голос по полу
        if gender.lower() == "male":
            voice_id = random.choice(self.available_voices["male"])
        elif gender.lower() == "female":
            voice_id = random.choice(self.available_voices["female"])
        else:
            voice_id = random.choice(self.available_voices["male"] + self.available_voices["female"]) # Fallback
            
        self.db["characters"][name] = {
            "gender": gender,
            "voice_id": voice_id
        }
        
        self._save()
        return voice_id

    def get_narrator_voice(self) -> str:
        """Всегда возвращает основной голос рассказчика (по умолчанию - Eugene из Silero)."""
        return "silero_eugene"
