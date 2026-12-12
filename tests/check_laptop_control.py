"""Кнопки «Подключить» / «Отключить» ноутбука в вебе: venv/bin/python3 tests/check_laptop_control.py
Без ноутбука и SSH: команды, которые уходят на ноутбук, разбор ответа Windows, ответы веба, запрет отключать
ноутбук во время озвучки на нём, кнопки на странице."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import config
from src import laptop_control, espeech_link, jobs

fails = []


def check(ok, msg):
    print(("  ok  " if ok else "  НЕТ ") + msg)
    if not ok:
        fails.append(msg)


class Done:
    def __init__(self, code, out=b"", err=b""):
        self.returncode, self.stdout, self.stderr = code, out, err


calls = []
real_run = subprocess.run


def fake(code, out=b"", err=b"", exc=None):
    def run(cmd, **kw):
        calls.append((cmd, kw))
        if exc:
            raise exc
        return Done(code, out, err)
    return run


# 1. Команды на ноутбук
subprocess.run = fake(0, "УСПЕХ: задача запущена".encode("cp866"),
                      b"** WARNING: connection is not using a post-quantum key exchange algorithm.\n")
ok, out = laptop_control.start()
cmd = calls[-1][0]
check(cmd[:2] == ["ssh", "-o"] and "BatchMode=yes" in cmd and cmd[-2] == config.LAPTOP_SSH_HOST,
      f"«Подключить» идёт по SSH на {config.LAPTOP_SSH_HOST} без вопросов пароля")
check(cmd[-1] == f'schtasks /run /tn "{config.LAPTOP_TASK_NAME}"', f"запускается задача планировщика: {cmd[-1]}")
check(ok and out == "УСПЕХ: задача запущена", f"ответ Windows (cp866) читается, предупреждения ssh убраны: {out!r}")
ok, out = laptop_control.stop()
check(calls[-1][0][-1].startswith("powershell -NoProfile -ExecutionPolicy Bypass -File")
      and config.LAPTOP_STOP_SCRIPT in calls[-1][0][-1], "«Отключить» запускает скрипт остановки")
subprocess.run = fake(255, err=b"ssh: connect to host 192.168.31.139 port 22: Connection timed out")
ok, out = laptop_control.start()
check(not ok and "нет связи с ноутбуком" in out, f"ноутбук выключен: понятная причина ({out})")
subprocess.run = fake(0, exc=subprocess.TimeoutExpired("ssh", 40))
ok, out = laptop_control.start()
check(not ok and "не ответил по SSH" in out, f"SSH завис: {out}")
subprocess.run = fake(1, "ОСТАЛИСЬ ПРОЦЕССЫ: 2".encode("utf-8"))
ok, out = laptop_control.stop()
check(not ok and "ОСТАЛИСЬ ПРОЦЕССЫ" in out, "скрипт остановки не смог погасить всё: это видно")
subprocess.run = real_run

# 2. Веб
import web

client = web.app.test_client()
state = {"online": False, "start": (True, ""), "stop": (True, ""), "active": []}
espeech_link.online = lambda: state["online"]
laptop_control.start = lambda: (calls.append("start") or state["start"])
laptop_control.stop = lambda: (calls.append("stop") or state["stop"])
jobs.active = lambda **kw: state["active"]

calls.clear()
state["online"] = True
d = client.post("/laptop/connect").get_json()
check(d["ok"] and d["online"] and "start" not in calls, "уже на связи: задача не запускается повторно")
state["online"] = False
d = client.post("/laptop/connect").get_json()
check(d["ok"] and not d["online"] and calls == ["start"] and "2 минут" in d["message"], f"запуск: {d}")
state["start"] = (False, "нет связи с ноутбуком по SSH")
d = client.post("/laptop/connect").get_json()
check(not d["ok"] and "нет связи" in d["error"], f"ошибка запуска видна на странице: {d['error']}")

calls.clear()
state["active"] = [{"id": 140, "kind": "synth", "params": {"synth": "espeech"}}]
d = client.post("/laptop/disconnect").get_json()
check(not d["ok"] and "#140" in d["error"] and "stop" not in calls, "во время озвучки на ноутбуке не отключается")
state["active"] = [{"id": 141, "kind": "synth", "params": {"synth": "silero"}}]
d = client.post("/laptop/disconnect").get_json()
check(d["ok"] and calls == ["stop"], "озвучка Silero на Freeman отключению ноутбука не мешает")
state["stop"] = (False, "ОСТАЛИСЬ ПРОЦЕССЫ: 1")
d = client.post("/laptop/disconnect").get_json()
check(not d["ok"] and "ОСТАЛИСЬ" in d["error"], "неполная остановка видна на странице")
check(client.post("/laptop/reboot").status_code == 404, "другие действия не принимаются")
check(client.get("/laptop/connect").status_code == 405, "только POST: ссылка или предзагрузка не запускает")

html = client.get("/").get_data(as_text=True)
check('id="laptopConnect"' in html and 'id="laptopDisconnect"' in html and "function laptopAction" in html,
      "кнопки и обработчик на странице")
check("start_espeech.cmd (папка tts_lab" not in html, "старая подсказка «должен работать start_espeech.cmd» убрана")

print("ВСЁ ХОРОШО" if not fails else f"ОШИБКИ: {len(fails)}")
sys.exit(1 if fails else 0)
