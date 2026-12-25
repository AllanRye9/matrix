"""Run history shared between the bot and the status page."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone

KEEP = 200


class EventCapture(logging.Handler):
    """Keeps the warnings and errors of one run."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.events: list[dict] = []

    def emit(self, record):
        if len(self.events) < 50:
            self.events.append({"level": record.levelname, "message": record.getMessage()[:500]})


def _connect(path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
    return db


def record(path, **data) -> None:
    data.setdefault("at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    db = _connect(path)
    try:
        with db:
            db.execute("INSERT INTO runs (data) VALUES (?)", (json.dumps(data),))
            db.execute("DELETE FROM runs WHERE id <= (SELECT MAX(id) FROM runs) - ?", (KEEP,))
    finally:
        db.close()


def recent(path, limit: int = 20) -> list[dict]:
    db = _connect(path)
    try:
        rows = db.execute("SELECT data FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        db.close()
    return [json.loads(row[0]) for row in rows]
