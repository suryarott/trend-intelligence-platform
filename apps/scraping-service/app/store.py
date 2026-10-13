"""Jobs and their results, in SQLite on a volume: a restart loses nothing, and items that were running go back in the queue.

One job is many items (one per keyword or address). The worker claims items one at a time, oldest job first. All access goes through one
connection and one lock: SQLite is fast enough for this and there is nothing to run next to it.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, name TEXT, status TEXT NOT NULL, spec TEXT NOT NULL, total INTEGER NOT NULL,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL, error TEXT);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, ordinal INTEGER NOT NULL,
  keyword TEXT, url TEXT, status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0, http_status INTEGER,
  proxy TEXT, error TEXT, rows TEXT, finished_at REAL);
CREATE INDEX IF NOT EXISTS ix_items_queue ON items(status, job_id, ordinal);
CREATE INDEX IF NOT EXISTS ix_items_job ON items(job_id, ordinal);
"""


@dataclass
class Claimed:
    id: int
    job_id: str
    keyword: str | None
    url: str | None
    spec: dict


class Store:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(SCHEMA)
            if "cost_usd" not in {r["name"] for r in self._db.execute("PRAGMA table_info(items)")}:  # a database made before paid sources
                self._db.execute("ALTER TABLE items ADD COLUMN cost_usd REAL NOT NULL DEFAULT 0")
            # items that were being fetched when the service stopped are fetched again
            self._db.execute("UPDATE items SET status='queued' WHERE status='running'")

    def _q(self, sql: str, args: tuple = ()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def create_job(self, name: str | None, spec: dict, items: list[dict]) -> str:
        job_id = uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("INSERT INTO jobs (id, name, status, spec, total, created_at) VALUES (?, ?, 'queued', ?, ?, ?)",
                                 (job_id, name, json.dumps(spec), len(items), now))
                self._db.executemany("INSERT INTO items (job_id, ordinal, keyword, url) VALUES (?, ?, ?, ?)",
                                     [(job_id, i, it.get("keyword"), it.get("url")) for i, it in enumerate(items)])
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return job_id

    def claim_next(self) -> Claimed | None:
        """The oldest queued item of a job that is still wanted, now marked running; None when there is nothing to do."""
        with self._lock:
            row = self._db.execute(
                "UPDATE items SET status='running' WHERE id = (SELECT i.id FROM items i JOIN jobs j ON j.id = i.job_id "
                "WHERE i.status='queued' AND j.status IN ('queued','running') ORDER BY j.created_at, j.rowid, i.ordinal LIMIT 1) "
                "RETURNING id, job_id, keyword, url"
            ).fetchone()
            if row is None:
                return None
            self._db.execute("UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'", (time.time(), row["job_id"]))
            spec = json.loads(self._db.execute("SELECT spec FROM jobs WHERE id=?", (row["job_id"],)).fetchone()["spec"])
        return Claimed(row["id"], row["job_id"], row["keyword"], row["url"], spec)

    def finish_item(self, item_id: int, job_id: str, *, ok: bool, http_status: int | None, proxy: str | None, error: str | None,
                    rows: list[dict] | None, attempts: int, cost_usd: float = 0.0) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE items SET status=?, attempts=?, http_status=?, proxy=?, error=?, rows=?, finished_at=?, cost_usd=? WHERE id=?",
                ("done" if ok else "failed", attempts, http_status, proxy, error, json.dumps(rows) if rows is not None else None, time.time(), cost_usd, item_id),
            )
            self._close_if_finished(job_id)

    def job_cost(self, job_id: str) -> float:
        """What the paid source has spent on this job so far."""
        return float(self._q("SELECT COALESCE(SUM(cost_usd), 0) FROM items WHERE job_id=?", (job_id,))[0][0])

    def _close_if_finished(self, job_id: str) -> None:
        job = self._db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None or job["status"] != "running":
            return
        left, done = self._db.execute(
            "SELECT SUM(status IN ('queued','running')), SUM(status='done') FROM items WHERE job_id=?", (job_id,)
        ).fetchone()
        if not left:
            self._db.execute("UPDATE jobs SET status=?, finished_at=? WHERE id=?", ("completed" if done else "failed", time.time(), job_id))

    def cancel_job(self, job_id: str) -> bool:
        """Queued items are cancelled at once; an item being fetched finishes. False when the job is unknown or already over."""
        with self._lock:
            job = self._db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None or job["status"] not in ("queued", "running"):
                return False
            self._db.execute("UPDATE items SET status='cancelled' WHERE job_id=? AND status='queued'", (job_id,))
            self._db.execute("UPDATE jobs SET status='cancelled', finished_at=? WHERE id=?", (time.time(), job_id))
            return True

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM jobs WHERE id=?", (job_id,)).rowcount > 0

    def _job(self, row: sqlite3.Row) -> dict:
        counts = {s: 0 for s in ("queued", "running", "done", "failed", "cancelled")}
        for status, n in self._db.execute("SELECT status, COUNT(*) FROM items WHERE job_id=? GROUP BY status", (row["id"],)).fetchall():
            counts[status] = n
        spec = json.loads(row["spec"])
        cost = self._db.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM items WHERE job_id=?", (row["id"],)).fetchone()[0]
        return {"id": row["id"], "name": row["name"], "status": row["status"], "total": row["total"], "counts": counts,
                "created_at": row["created_at"], "started_at": row["started_at"], "finished_at": row["finished_at"], "error": row["error"],
                "target": spec["target"], "options": spec["options"], "skipped": spec.get("skipped", 0), "cost_usd": round(cost, 6)}

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return self._job(row) if row else None

    def list_jobs(self, limit: int, offset: int) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM jobs ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
            return [self._job(r) for r in rows]

    def results(self, job_id: str, limit: int, offset: int) -> list[dict]:
        rows = self._q(
            "SELECT keyword, url, status, http_status, error, proxy, rows, cost_usd FROM items WHERE job_id=? ORDER BY ordinal LIMIT ? OFFSET ?",
            (job_id, limit, offset))
        return [{"keyword": r["keyword"], "url": r["url"], "status": r["status"], "http_status": r["http_status"], "error": r["error"],
                 "proxy": r["proxy"], "rows": json.loads(r["rows"]) if r["rows"] else [], "cost_usd": r["cost_usd"]} for r in rows]

    def queue_depth(self) -> dict:
        queued, running = self._q("SELECT COALESCE(SUM(status='queued'),0), COALESCE(SUM(status='running'),0) FROM items")[0]
        return {"queued": queued, "running": running}

    def purge_older_than(self, days: int) -> int:
        """Delete finished jobs (and their items) last touched more than `days` days ago."""
        cutoff = time.time() - days * 86400
        with self._lock:
            return self._db.execute(
                "DELETE FROM jobs WHERE status IN ('completed','failed','cancelled') AND COALESCE(finished_at, created_at) < ?", (cutoff,)
            ).rowcount
