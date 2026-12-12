"""
Lenin Audio Books 0.6: очередь заданий (SQLite, data/lenin.db).

Бот и веб только ставят задания и читают их состояние; выполняет их сервис worker.py.
Поэтому перезапуск бота или веба не обрывает озвучку, а прерванное перезапуском worker
задание автоматически ставится заново (части уже в кэше, повтор быстрый).

Виды заданий: 'analyze' (разметка книги, main.py --review) и 'synth' (озвучка).
Статусы: queued -> running -> done | error | cancelled.
"""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Dict, List, Optional

import config

DB_PATH = os.path.join(getattr(config, "DATA_DIR", os.path.join(config.PROJECT_ROOT, "data")), "lenin.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    source TEXT NOT NULL,
    user_id INTEGER,
    chat_id INTEGER,
    message_id INTEGER,
    book TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL,
    started REAL,
    finished REAL,
    percent INTEGER NOT NULL DEFAULT 0,
    stage TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    eta TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    log_path TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, kind);
"""

FINISHED = ("done", "error", "cancelled")


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=15000")
    return c


@contextmanager
def _db():
    c = _conn()
    try:
        yield c
    finally:
        c.close()


_initialized = False


def init() -> None:
    global _initialized
    if _initialized:
        return
    with _db() as c:
        c.executescript(SCHEMA)
    _initialized = True


def _row(r: Optional[sqlite3.Row]) -> Optional[Dict]:
    if r is None:
        return None
    d = dict(r)
    d["params"] = json.loads(d.get("params") or "{}")
    d["result"] = json.loads(d.get("result") or "{}")
    return d


def enqueue(kind: str, source: str, book: str, params: Dict, user_id: Optional[int] = None,
            chat_id: Optional[int] = None, message_id: Optional[int] = None) -> int:
    init()
    with _db() as c:
        cur = c.execute(
            "INSERT INTO jobs(kind, source, book, params, user_id, chat_id, message_id, created, stage) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (kind, source, book, json.dumps(params, ensure_ascii=False), user_id, chat_id, message_id,
             time.time(), "В очереди"),
        )
        return cur.lastrowid


def get(job_id: int) -> Optional[Dict]:
    init()
    with _db() as c:
        return _row(c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())


def update(job_id: int, **fields) -> None:
    if not fields:
        return
    for k in ("params", "result"):
        if k in fields and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields)
    with _db() as c:
        c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))


def claim_next(kind: str) -> Optional[Dict]:
    """Атомарно берёт самое старое задание вида kind в работу."""
    init()
    with _db() as c:
        r = c.execute(
            "UPDATE jobs SET status='running', started=?, attempts=attempts+1, stage='Запуск' "
            "WHERE id=(SELECT id FROM jobs WHERE status='queued' AND kind=? ORDER BY id LIMIT 1) RETURNING *",
            (time.time(), kind),
        ).fetchone()
        return _row(r)


def queue_position(job_id: int) -> int:
    """Сколько заданий того же вида стоит впереди (0 = следующее или уже выполняется)."""
    j = get(job_id)
    if not j or j["status"] != "queued":
        return 0
    with _db() as c:
        return c.execute("SELECT COUNT(*) FROM jobs WHERE kind=? AND status IN ('queued','running') AND id<?",
                         (j["kind"], job_id)).fetchone()[0]


def active(source: Optional[str] = None, user_id: Optional[int] = None, kind: Optional[str] = None) -> List[Dict]:
    """Незавершённые задания (в очереди или в работе)."""
    init()
    q, args = "SELECT * FROM jobs WHERE status IN ('queued','running')", []
    for col, val in (("source", source), ("user_id", user_id), ("kind", kind)):
        if val is not None:
            q += f" AND {col}=?"
            args.append(val)
    with _db() as c:
        return [_row(r) for r in c.execute(q + " ORDER BY id", args).fetchall()]


def undelivered(source: str) -> List[Dict]:
    """Задания источника, результат которых ещё не сообщён пользователю (для возобновления после рестарта)."""
    init()
    with _db() as c:
        return [_row(r) for r in c.execute(
            "SELECT * FROM jobs WHERE source=? AND delivered=0 AND created>? ORDER BY id",
            (source, time.time() - 7 * 86400)).fetchall()]


def cancel(job_id: int) -> bool:
    with _db() as c:
        n = c.execute("UPDATE jobs SET status='cancelled', finished=?, stage='Отменено' "
                      "WHERE id=? AND status IN ('queued','running')", (time.time(), job_id)).rowcount
        return n > 0


def requeue_interrupted(max_attempts: int = 3) -> List[int]:
    """При старте worker: задания, оборванные его перезапуском, снова в очередь (или ошибка после 3 попыток)."""
    init()
    with _db() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM jobs WHERE status='running'").fetchall()]
        c.execute("UPDATE jobs SET status='queued', stage='В очереди (после перезапуска)' "
                  "WHERE status='running' AND attempts<?", (max_attempts,))
        c.execute("UPDATE jobs SET status='error', finished=?, error='Прервано перезапусками несколько раз' "
                  "WHERE status='running'", (time.time(),))
        return ids


def status_text(j: Dict) -> str:
    """Короткий текст состояния для бота и веба."""
    if j["status"] == "queued":
        pos = queue_position(j["id"])
        return "В очереди" + (f", впереди заданий: {pos}" if pos else ", начнётся сейчас")
    if j["status"] == "running":
        txt = f"{j['stage']}: {j['percent']}%"
        if j["detail"]:
            txt += f" ({j['detail']})"
        if j["eta"]:
            txt += f"\nОсталось {j['eta']}"
        return txt
    if j["status"] == "done":
        silent = (j.get("result") or {}).get("silent_lines")
        return f"Готово, но {silent} реплик не озвучено (вместо них тишина 1 с), см. журнал" if silent else "Готово"
    if j["status"] == "cancelled":
        return "Отменено"
    return "Ошибка: " + (j["error"] or "подробности в логе")
