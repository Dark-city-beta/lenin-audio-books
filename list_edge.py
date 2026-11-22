import asyncio
import edge_tts

async def main():
    voices = await edge_tts.list_voices()
    ru = [v for v in voices if v["Locale"].startswith("ru")]
    for v in ru:
        print(f"{v['ShortName']} | {v['Gender']}")

asyncio.run(main())
