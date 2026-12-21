"""تخزين المهام في SQLite لتبقى حالتها بعد إعادة تشغيل الخادم."""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ACTIVE = ("queued", "downloading", "processing")
_FIELDS = {"title", "thumbnail", "status", "progress", "speed", "eta",
           "filename", "filesize", "error", "attempts"}


class Store:
    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, url TEXT NOT NULL, option_id TEXT NOT NULL,
                    title TEXT, thumbnail TEXT, status TEXT NOT NULL,
                    progress REAL DEFAULT 0, speed REAL, eta INTEGER,
                    filename TEXT, filesize INTEGER, error TEXT,
                    attempts INTEGER DEFAULT 0, created_at REAL, updated_at REAL)"""
            )
            self._conn.commit()

    def create(self, url: str, option_id: str, title: str | None, thumbnail: str | None) -> dict:
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs(id,url,option_id,title,thumbnail,status,created_at,updated_at)"
                " VALUES(?,?,?,?,?,'queued',?,?)",
                (job_id, url, option_id, title, thumbnail, now, now),
            )
            self._conn.commit()
        return self.get(job_id)  # type: ignore[return-value]

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(statuses))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM jobs WHERE status IN ({marks})", statuses
            ).fetchall()
        return [dict(r) for r in rows]

    def update(self, job_id: str, **fields: Any) -> None:
        self.update_if(job_id, None, **fields)

    def update_if(self, job_id: str, from_statuses: tuple[str, ...] | None, **fields: Any) -> bool:
        """تحديث مشروط بالحالة الحالية؛ يعيد True إن تم التحديث (يمنع تعارض السباقات)."""
        bad = set(fields) - _FIELDS
        if bad:
            raise ValueError(f"حقول غير مسموحة: {bad}")
        sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
        params: list[Any] = [*fields.values(), time.time(), job_id]
        sql = f"UPDATE jobs SET {sets} WHERE id=?"
        if from_statuses:
            sql += " AND status IN (%s)" % ",".join("?" * len(from_statuses))
            params += list(from_statuses)
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.rowcount > 0

    def delete(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            self._conn.commit()
