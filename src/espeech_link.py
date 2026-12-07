"""
Где сейчас сервер ESpeech ноутбука. Ноутбук открывает обратный ssh-туннель на первый свободный порт
из config.ESPEECH_PORTS: если после обрыва связи старый туннель ещё держит порт на Freeman (sshd замечает
пропажу клиента не сразу), занимается следующий. Здесь порты перебираются по очереди.
"""
import json
import urllib.request
from typing import Optional, Tuple

import config


def find(timeout: float = 5.0) -> Tuple[Optional[str], dict]:
    """(адрес сервера, ответ /health) или (None, {})."""
    for port in config.ESPEECH_PORTS:
        base = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(base + "/health", timeout=timeout) as r:
                if r.status == 200:
                    return base, json.loads(r.read().decode("utf-8"))
        except Exception:
            continue
    return None, {}


def online() -> bool:
    return find(timeout=3.0)[0] is not None
