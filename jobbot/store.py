"""SQLite history. Upgrades the old `jobs` table in place."""
from __future__ import annotations

import sqlite3

from .models import Job, canonical_url


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            url TEXT PRIMARY KEY, title TEXT, source TEXT, image_url TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
        if "fingerprint" not in columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN fingerprint TEXT")
        if "status" not in columns:
            self.db.execute("ALTER TABLE jobs ADD COLUMN status TEXT DEFAULT 'posted'")
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_fp ON jobs(fingerprint)")
        # Old rows stored raw URLs; add the canonical form so they still match.
        for (url,) in self.db.execute("SELECT url FROM jobs WHERE fingerprint IS NULL").fetchall():
            self.db.execute("UPDATE OR IGNORE jobs SET url = ?, fingerprint = '' WHERE url = ?",
                            (canonical_url(url) if "#" not in url else url, url))
        self.db.commit()

    def seen(self, job: Job) -> bool:
        if self.db.execute("SELECT 1 FROM jobs WHERE url = ?", (job.url,)).fetchone():
            return True
        return bool(job.fingerprint and self.db.execute(
            "SELECT 1 FROM jobs WHERE fingerprint = ? AND created_at > datetime('now', '-45 days')",
            (job.fingerprint,)).fetchone())

    def save(self, job: Job, status: str = "posted") -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO jobs (url, title, source, image_url, fingerprint, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (job.url, job.title, job.source, job.image_url, job.fingerprint, status))
        self.db.commit()

    def close(self) -> None:
        self.db.close()
