"""Замер утечки серверов ESpeech и RVC на ноутбуке: одна и та же серия реплик, до и после, память и дескрипторы.
Запуск: D:\\tts_lab\\python\\cpython-3.12-windows-x86_64-none\\python.exe -I leak_probe.py <метка> [реплик]"""
import json
import subprocess
import sys
import time
import urllib.request

LABEL = sys.argv[1] if len(sys.argv) > 1 else "probe"
N = int(sys.argv[2]) if len(sys.argv) > 2 else 40
TEXTS = [
    "Он молча кивнул и отвернулся к окну.",
    "Ветер гнал по равнине сухую пыль, и небо над горами темнело с каждой минутой.",
    "Нет!",
    "Ты действительно думаешь, что это что-то изменит? Посмотри вокруг: всё, что мы строили, давно стало пеплом.",
    "Корабль вздрогнул, свет мигнул, и где-то в глубине палубы завыла сирена.",
]
VOICES = ["ru_alexandr", "ru_alexandr", "ru_alexandr", "ork_boy"]  # ork_boy идёт ещё и через сервер RVC


def mem():
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
          "Where-Object { $_.CommandLine -match 'espeech_server|rvc_server' -and $_.CommandLine -notmatch 'venv_' } | "
          "ForEach-Object { $g = Get-Process -Id $_.ProcessId; "
          "'{0}|{1}|{2}|{3}' -f ($(if ($_.CommandLine -match 'rvc_server') {'rvc'} else {'espeech'})), "
          "[int]($g.PrivateMemorySize64/1MB), $g.HandleCount, $g.Threads.Count }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
    res = {}
    for line in out.split():
        name, priv, h, t = line.split("|")
        res[name] = {"private_mb": int(priv), "handles": int(h), "threads": int(t)}
    return res


def tts(voice, text):
    body = json.dumps({"voice": voice, "text": text, "stressed": text}).encode("utf-8")
    req = urllib.request.Request("http://127.0.0.1:8792/tts", body, {"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        data = r.read()
    return time.time() - t, (len(data) - 44) / 4 / 48000


rows = [{"done": 0, **{k: v for k, v in mem().items()}}]
audio = synth = 0.0
for i in range(1, N + 1):
    took, dur = tts(VOICES[i % len(VOICES)], TEXTS[i % len(TEXTS)])
    synth += took
    audio += dur
    if i % 10 == 0 or i == N:
        rows.append({"done": i, **mem()})
        print(f"{i}/{N}: " + ", ".join(f"{k} {v['private_mb']} МБ / {v['handles']} дескр. / {v['threads']} потоков"
                                     for k, v in rows[-1].items() if k != "done"), flush=True)
first, last = rows[0], rows[-1]
summary = {"label": LABEL, "lines": N, "audio_s": round(audio, 1), "synth_s": round(synth, 1),
           "speed_x": round(audio / synth, 3), "rows": rows}
for k in ("espeech", "rvc"):
    if k in first and k in last:
        summary[k + "_per_line"] = {"private_mb": round((last[k]["private_mb"] - first[k]["private_mb"]) / N, 2),
                                    "handles": round((last[k]["handles"] - first[k]["handles"]) / N, 2)}
print(json.dumps({x: summary[x] for x in summary if x != "rows"}, ensure_ascii=False))
with open(f"leak_{LABEL}.json", "w", encoding="utf-8") as f:
    json.dump(summary, f, ensure_ascii=False, indent=1)
