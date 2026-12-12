"""
Озвучка ESpeech на ноутбуке из веба: кнопки «Подключить» и «Отключить».

Freeman заходит на ноутбук по SSH (config.LAPTOP_SSH_HOST, вход под darkc) и:
- «Подключить»: запускает задачу планировщика Windows config.LAPTOP_TASK_NAME. Она поднимает сервер ESpeech,
  сервер RVC и туннель на Freeman (D:\\tts_lab\\start_espeech.ps1) в сеансе darkc, без окна; та же задача
  запускается сама при входе в Windows (после перезагрузки). Создаёт её
  tools/espeech_laptop/register_espeech_task.ps1.
- «Отключить»: скрипт config.LAPTOP_STOP_SCRIPT гасит всё это по командной строке (освободить видеокарту).
Ответ Windows приходит в кодировке консоли (cp866), поэтому байты, а не текст.
"""
import subprocess
from typing import Tuple

import config


def _decode(b: bytes) -> str:
    for enc in ("utf-8", "cp866"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def _ssh(command: str, timeout: int) -> Tuple[bool, str]:
    """(успех, вывод). Предупреждения самого ssh (строки с «**») отбрасываются."""
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", config.LAPTOP_SSH_HOST, command]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"ноутбук не ответил по SSH за {timeout} с"
    except OSError as e:
        return False, f"не запустился ssh: {e}"
    text = "\n".join(line for line in (_decode(r.stdout) + "\n" + _decode(r.stderr)).splitlines()
                     if line.strip() and not line.startswith("**"))
    if r.returncode == 255:
        return False, "нет связи с ноутбуком по SSH (выключен, спит или не в сети)"
    return r.returncode == 0, text.strip()


def start() -> Tuple[bool, str]:
    return _ssh(f'schtasks /run /tn "{config.LAPTOP_TASK_NAME}"', timeout=40)


def stop() -> Tuple[bool, str]:
    return _ssh(f'powershell -NoProfile -ExecutionPolicy Bypass -File "{config.LAPTOP_STOP_SCRIPT}"', timeout=90)
