from src.tts_engine import TTSEngine

engine = TTSEngine()
audio = engine._synthesize("Привет, это проверка Дмитрия", "dmitry")
print("Synthesized shape:", audio.shape)
print("SUCCESS!")
