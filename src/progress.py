"""
Lenin Audio Books 0.4: разбор вывода main.py в проценты и оставшееся время (для бота и веба).

Веса этапов: чтение 0-5%, роли 5-10%, синтез 10-85%, сборка 85-100%.
"""
import re
import time
from typing import Optional

_TTS_RE = re.compile(r"^\[(\d+)/(\d+)\]")
_ASM_RE = re.compile(r"Собрано (\d+)/(\d+)")
_LLM_RE = re.compile(r"\[LLM\] Разметка (\d+)/(\d+)")
_HOMO_RE = re.compile(r"Омографы: (\d+) из (\d+)")

STAGE_TITLES = {
    0: "Запуск",
    1: "Этап 1/4: чтение книги",
    2: "Этап 2/4: разметка персонажей",
    3: "Этап 3/4: синтез речи",
    4: "Этап 4/4: сборка аудиокниги",
    5: "Готово",
}


def format_eta(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    seconds = int(seconds)
    if seconds < 60:
        return "меньше минуты"
    if seconds < 3600:
        return f"~{(seconds + 59) // 60} мин"
    h, m = divmod((seconds + 59) // 60, 60)
    return f"~{h} ч {m:02d} мин"


class ProgressTracker:
    def __init__(self):
        self.stage = 0
        self.percent = 0.0
        self.done = 0
        self.total = 0
        self.started = time.time()
        self.stage_started = {0: self.started}
        self.tts_rate = None  # долей синтеза в секунду
        self.sub = ""  # подшаг этапа в подписи: «омографы» до первой реплики ESpeech

    def _enter(self, stage: int, percent: float):
        if stage > self.stage:
            self.stage = stage
            self.stage_started[stage] = time.time()
            self.done = self.total = 0
        self.percent = max(self.percent, percent)

    def feed(self, line: str) -> bool:
        """Обработать строку вывода. Возвращает True, если прогресс изменился."""
        before = (self.stage, int(self.percent))
        s = line.strip()
        if "ЭТАП 1" in s:
            self._enter(1, 1)
        elif "ЭТАП 2" in s or "Загрузка сценария" in s:
            self._enter(2, 5)
        elif "ЭТАП 3" in s:
            self._enter(3, 10)
        elif "ЭТАП 4" in s:
            self._enter(4, 85)
        elif "ГОТОВО" in s:
            self._enter(5, 100)
        else:
            m = _LLM_RE.search(s)
            if m and self.stage == 2:
                self.done, self.total = int(m.group(1)), int(m.group(2))
                self.percent = max(self.percent, 5 + 5 * self.done / max(self.total, 1))
                return True  # счётчик фрагментов меняется даже без смены целого процента
            if self.stage == 3 and s.startswith("Омографы:"):
                # Шаг омографов (ESpeech) идёт до первой реплики: скорость синтеза для оценки времени
                # считаем после него, иначе первые часы «осталось» сильно завышено
                self.stage_started[3] = time.time()
                m = _HOMO_RE.match(s)
                self.sub, self.done, self.total = ("омографы ", int(m.group(1)), int(m.group(2))) if m else ("", 0, 0)
                return True
            m = _TTS_RE.match(s)
            if m and self.stage == 3:
                self.sub = ""
                self.done, self.total = int(m.group(1)), int(m.group(2))
                frac = self.done / max(self.total, 1)
                self.percent = 10 + 75 * frac
                elapsed = time.time() - self.stage_started[3]
                if frac > 0 and elapsed > 0:
                    self.tts_rate = frac / elapsed
            m = _ASM_RE.search(s)
            if m and self.stage == 4:
                self.done, self.total = int(m.group(1)), int(m.group(2))
                self.percent = 85 + 12 * self.done / max(self.total, 1)
            elif "M4B" in s and self.stage == 4:
                self.percent = max(self.percent, 97)
        return before != (self.stage, int(self.percent))

    def eta_seconds(self) -> Optional[float]:
        """Оценка оставшегося времени (только когда данных достаточно)."""
        if self.stage == 2 and self.total and self.done:
            elapsed = time.time() - self.stage_started[2]
            return elapsed / self.done * (self.total - self.done)  # только разметка, без синтеза
        if self.stage == 3 and self.total and self.tts_rate:
            frac = self.done / self.total
            elapsed = time.time() - self.stage_started[3]
            if frac < 0.02 or elapsed < 10:
                return None
            tts_left = (1 - frac) / self.tts_rate
            return tts_left + max(15.0, elapsed / frac * 0.08)  # сборка ~ несколько % от синтеза
        if self.stage == 4 and self.total:
            frac = self.done / self.total
            elapsed = time.time() - self.stage_started[4]
            if frac > 0.05:
                return elapsed / frac * (1 - frac) + 20  # + экспорт MP3/M4B
        return None

    def snapshot(self) -> dict:
        eta = self.eta_seconds()
        detail = ""
        if self.total and self.stage == 2:
            detail = f"ИИ: {self.done}/{self.total} фрагментов"
        elif self.total and self.stage in (3, 4):
            detail = f"{self.sub}{self.done}/{self.total}"
        return {
            "stage": self.stage,
            "title": STAGE_TITLES.get(self.stage, ""),
            "percent": int(self.percent),
            "detail": detail,
            "eta_sec": int(eta) if eta is not None else None,
            "eta_text": format_eta(eta),
            "elapsed_sec": int(time.time() - self.started),
        }

    def text(self) -> str:
        snap = self.snapshot()
        parts = [f"{snap['title']}: {snap['percent']}%"]
        if snap["detail"]:
            parts.append(f"({snap['detail']})")
        if snap["eta_text"]:
            what = "до конца разметки" if snap["stage"] == 2 else ""
            parts.append(f"\nОсталось {snap['eta_text']} {what}".rstrip())
        return " ".join(parts)
