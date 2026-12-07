"""Подбор нижней границы длительности коротких реплик ESpeech: сколько в ответе речи при разных границах."""
import io, json, urllib.request
import numpy as np, soundfile as sf

LINES = [("aidar", "Брат?", "Бр+ат?"), ("ru_alexandr", "Ариман?", "Арим+ан?"), ("ru_alexandr", "Пожалуйста.", "Пож+алуйста."),
         ("ru_alexandr", "Отец?", "От+ец?"), ("ru_alexandr", "Нет!", "Нет!"), ("ru_alexandr", "подумал он.", "под+умал он."),
         ("ru_alexandr", "Отдай.", "Отд+ай."), ("ru_alexandr", "Хелекфон?", "Хелекф+он?")]
V = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")


def speech(data):
    x, sr = sf.read(io.BytesIO(data), dtype="float32")
    win = int(sr * 0.02)
    fr = x[: len(x) // win * win].reshape(-1, win)
    act = np.nonzero(np.sqrt((fr ** 2).mean(axis=1)) > 0.02)[0]
    return len(x) / sr, ((act[-1] - act[0] + 1) * 0.02 if len(act) else 0.0)


for name, fl in [("A 0.3+0.2/с, мин 0.7", {"base": 0.3, "syl": 0.2, "min": 0.7}),
                 ("B 0.4+0.25/с, мин 1.0", {"base": 0.4, "syl": 0.25, "min": 1.0}),
                 ("C 0.5+0.3/с, мин 1.2", {"base": 0.5, "syl": 0.3, "min": 1.2})]:
    rates = []
    print("=====", name)
    for voice, text, stressed in LINES:
        body = json.dumps({"voice": voice, "text": text, "stressed": stressed, "floor": fl}, ensure_ascii=False).encode()
        req = urllib.request.Request("http://127.0.0.1:8792/tts", data=body, headers={"Content-Type": "application/json"})
        dur, sp = speech(urllib.request.urlopen(req, timeout=120).read())
        syl = sum(c in V for c in text)
        rates.append(sp / syl)
        print(f"  {text:13s} всего {dur:.2f} с, речь {sp:.2f} с, {sp / syl:.2f} с на слог")
    print(f"  в среднем {np.mean(rates):.2f} с на слог (обычная речь в длинных репликах около 0.17)")
