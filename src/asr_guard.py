"""
Проверка озвучки ESpeech распознаванием речи (08.12.2026).

ESpeech (F5) иногда глотает слова: «из-за путя собой воплощала» вместо «из-за путешествия, которое она
собой воплощала», «эту горем отравленную, погладил» без «девушку, нежно по руке». Владелец проекта услышал
это на прослушке, faster-whisper нашёл те же места. Поэтому каждая новая реплика ESpeech распознаётся
(faster-whisper small на CPU Freeman, фоном: распознавание втрое быстрее озвучки и книгу не тормозит).
Если в распознанном не хватает куска текста (слова подряд, вместе на DROP_CHARS букв и больше) или кусок
повторён дважды («Работая руками, работая руками»), после
основного прохода реплика переозвучивается до ASR_MAX_RETRY раз, и в книгу идёт лучший вариант.

Распознавание работает в отдельном процессе со своим окружением (config.ASR_PYTHON, там стоит
faster-whisper), Lenin общается с ним строками JSON (tools/asr_worker.py). Нет окружения или модели:
проверка пропускается, озвучка идёт как раньше. Итог проверки реплики лежит рядом с её wav в кэше
(<кэш>.wav.asr), повторно она не проверяется.
"""
import difflib
import json
import os
import queue
import re
import subprocess
import threading
from typing import Dict, List, Optional

DROP_CHARS = 7  # «путешествия, которое она» -> «путя»: 19; «девушку, нежно по руке» пропало: 19
_W = re.compile(r"[а-яё]+")
WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "asr_worker.py")


def words(text: str) -> List[str]:
    return _W.findall(text.lower().replace("ё", "е").replace("+", ""))


def _spell_numbers(heard: str) -> str:
    """whisper пишет числа цифрами («47», «50%»), а в тексте реплики они уже словами: переводим так же,
    как Lenin переводит текст книги, иначе «сорок семь» считалось бы пропуском."""
    if not re.search(r"[0-9]", heard):
        return heard
    try:
        from src.text_utils import normalize_text_for_speech
        return normalize_text_for_speech(heard)
    except Exception:
        return heard


def find_drops(ref_text: str, heard: str) -> List[list]:
    """Куски текста, которых нет в распознанном: [текст, что услышано вместо, сколько букв пропало].
    Слитное написание («за пустяки» -> «запустяки») и ошибки в именах не считаются: там букв столько же."""
    ref, hyp = words(ref_text), words(_spell_numbers(heard))
    out = []
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False).get_opcodes():
        if op not in ("delete", "replace"):
            continue
        deficit = sum(map(len, ref[a0:a1])) - sum(map(len, hyp[b0:b1]))
        is_tail = (a1 == len(ref) and b1 == len(hyp) and len(ref) >= 2)
        tail_drop = is_tail and ((b0 == b1 and deficit >= 2) or (deficit >= 3 and a1 - a0 == 1))
        if (deficit >= DROP_CHARS and (a1 - a0 >= 2 or b1 == b0)) or tail_drop:
            out.append([" ".join(ref[a0:a1]), " ".join(hyp[b0:b1]), max(deficit, DROP_CHARS) if tail_drop else deficit])
    return out + find_repeats(ref, hyp)


def find_repeats(ref: List[str], hyp: List[str]) -> List[list]:
    """Лишние слова, которые повторяют соседний текст: F5 иногда начинает фразу дважды («Работая руками,
    работая руками, плечами», 08.12.2026). Кусок считается повтором, если его слова есть в тексте рядом
    и вместе в них от DROP_CHARS букв. Формат как у пропуска: [«(повтор)», что услышано, сколько букв]."""
    out = []
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False).get_opcodes():
        if op not in ("insert", "replace"):
            continue
        extra = sum(map(len, hyp[b0:b1])) - sum(map(len, ref[a0:a1]))
        near = set(ref[max(0, a0 - 6):a1 + 6])
        rep = [w for w in hyp[b0:b1] if w in near]
        if extra >= DROP_CHARS and sum(map(len, rep)) >= DROP_CHARS:
            out.append(["(повтор)", " ".join(hyp[b0:b1]), extra])
    return out


def lost(drops: List[list]) -> int:
    return sum(d[2] for d in drops)


class Recognizer:
    """Процесс faster-whisper: одна строка JSON {"wav": путь} -> {"text": распознанное}."""

    def __init__(self, python: str, model: str, threads: int):
        env = dict(os.environ, HF_HUB_OFFLINE="1")
        self.p = subprocess.Popen([python, WORKER, model, str(threads)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                  encoding="utf-8", env=env, bufsize=1)
        ready = self.p.stdout.readline()
        if not ready or not json.loads(ready).get("ready"):
            self.close()
            raise RuntimeError("процесс распознавания не запустился")
        self.lock = threading.Lock()

    def __call__(self, wav: str) -> str:
        with self.lock:
            self.p.stdin.write(json.dumps({"wav": wav}) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("процесс распознавания завершился")
        res = json.loads(line)
        if "error" in res:
            raise RuntimeError(res["error"])
        return res["text"]

    def close(self) -> None:
        try:
            self.p.stdin.close()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


class Guard:
    """Фоновая проверка: submit() после каждой новой реплики, finish() ждёт очередь, suspects: что чинить."""

    def __init__(self, rec: Recognizer):
        self.rec = rec
        self.q: "queue.Queue[Optional[Dict]]" = queue.Queue()
        self.suspects: List[Dict] = []
        self.checked = 0
        self.failed = 0
        threading.Thread(target=self._run, daemon=True).start()

    @classmethod
    def start(cls, config) -> Optional["Guard"]:
        python = getattr(config, "ASR_PYTHON", "")
        if not getattr(config, "ASR_CHECK", False) or not python or not os.path.exists(python):
            return None
        try:
            return cls(Recognizer(python, getattr(config, "ASR_MODEL", "small"), getattr(config, "ASR_THREADS", 4)))
        except Exception as e:
            print(f"[Проверка] распознавание недоступно ({e}), пропуски слов не проверяются", flush=True)
            return None

    @staticmethod
    def done(cache_file: str) -> bool:
        return os.path.exists(cache_file + ".asr")

    @staticmethod
    def mark(cache_file: str, heard: str, drops: List[list]) -> None:
        dst = cache_file + ".asr"
        tmp = dst + ".tmp"
        with open(tmp, "w", encoding="utf-8") as _af:
            json.dump({"heard": heard, "drops": drops}, _af, ensure_ascii=False)
        os.replace(tmp, dst)

    def submit(self, item: Dict) -> None:
        self.q.put(item)

    def check(self, wav: str, text: str):
        heard = self.rec(wav)
        return heard, find_drops(text, heard)

    def _run(self) -> None:
        while True:
            it = self.q.get()
            try:
                if it is None:
                    return
                heard, drops = self.check(it["cache_file"], it["text"])
                self.checked += 1
                if drops:
                    self.suspects.append(dict(it, drops=drops))
                else:
                    self.mark(it["cache_file"], heard, drops)
            except Exception as e:
                self.failed += 1
                if self.failed <= 3:
                    print(f"[Проверка] part_{it.get('part_id') if it else '?'}: {e}", flush=True)
            finally:
                self.q.task_done()

    def finish(self) -> None:
        self.q.join()

    def close(self) -> None:
        self.q.put(None)
        self.rec.close()
