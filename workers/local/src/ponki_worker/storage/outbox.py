"""Durable SQLite WAL outbox for idempotent benchmark result sync (ADR-0027).

Guarantees that temporary loss of connectivity with FastAPI / Vercel / Neon never
destroys benchmark evidence or results. Sync retries are strictly separated from
model inference retries.
"""

import json
import os
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class OutboxEntry:
    id: int
    event_uid: str
    run_id: str
    payload: dict[str, Any]
    status: str  # pending | sent | failed
    attempts: int
    next_attempt_at: float
    last_error: str | None
    created_at: str


SyncCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


class OutboxStore:
    """SQLite-backed durable outbox with crash recovery, batch flush, and retention."""

    def __init__(
        self,
        db_path: Path,
        *,
        max_attempts: int = 8,
        retention_days: int = 30,
        max_db_bytes: int = 256 * 1024 * 1024,
    ) -> None:
        self.db_path = db_path
        self.max_attempts = max_attempts
        self.retention_days = retention_days
        self.max_db_bytes = max_db_bytes
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS benchmark_outbox (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_uid       TEXT    NOT NULL UNIQUE,
                    run_id          TEXT    NOT NULL,
                    payload_json    TEXT    NOT NULL,
                    status          TEXT    NOT NULL DEFAULT 'pending',
                    attempts        INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL    NOT NULL DEFAULT 0,
                    last_error      TEXT,
                    created_at      TEXT    NOT NULL,
                    sent_at         TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_outbox_status_next "
                "ON benchmark_outbox (status, next_attempt_at, id)"
            )
        if self.db_path.exists():
            os.chmod(self.db_path, 0o600)

    def enqueue(
        self,
        run_id: str,
        payload: dict[str, Any],
        *,
        event_uid: str | None = None,
    ) -> str:
        uid = event_uid or f"obx-{uuid.uuid4().hex}"
        now_iso = datetime.now(UTC).isoformat()
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO benchmark_outbox (
                    event_uid, run_id, payload_json, status, attempts, next_attempt_at, created_at
                )
                VALUES (?, ?, ?, 'pending', 0, 0, ?)
                """,
                (uid, run_id, raw, now_iso),
            )
        return uid

    def list_pending(self, *, limit: int = 25, now_ts: float | None = None) -> list[OutboxEntry]:
        ts = time.time() if now_ts is None else now_ts
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, event_uid, run_id, payload_json, status, attempts,
                       next_attempt_at, last_error, created_at
                FROM benchmark_outbox
                WHERE status = 'pending' AND next_attempt_at <= ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (ts, limit),
            ).fetchall()
        return [
            OutboxEntry(
                id=int(r["id"]),
                event_uid=str(r["event_uid"]),
                run_id=str(r["run_id"]),
                payload=json.loads(r["payload_json"]),
                status=str(r["status"]),
                attempts=int(r["attempts"]),
                next_attempt_at=float(r["next_attempt_at"]),
                last_error=r["last_error"],
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def mark_sent(self, entry_id: int) -> None:
        now_iso = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE benchmark_outbox SET status = 'sent', sent_at = ?, "
                "last_error = NULL WHERE id = ?",
                (now_iso, entry_id),
            )

    def mark_retry_or_failed(
        self, entry_id: int, error: str, *, now_ts: float | None = None
    ) -> str:
        ts = time.time() if now_ts is None else now_ts
        with self._connect() as conn:
            row = conn.execute(
                "SELECT attempts FROM benchmark_outbox WHERE id = ?", (entry_id,)
            ).fetchone()
            attempts = (int(row["attempts"]) if row else 0) + 1
            if attempts >= self.max_attempts:
                status = "failed"
                next_at = ts
            else:
                status = "pending"
                backoff = min(2.0 ** (attempts - 1) * 5.0, 600.0)
                next_at = ts + backoff
            conn.execute(
                """
                UPDATE benchmark_outbox
                SET status = ?, attempts = ?, next_attempt_at = ?, last_error = ?
                WHERE id = ?
                """,
                (status, attempts, next_at, error[:500], entry_id),
            )
            return status

    def counts(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, count(*) AS n FROM benchmark_outbox GROUP BY status"
            ).fetchall()
        out = {"pending": 0, "sent": 0, "failed": 0}
        for r in rows:
            out[str(r["status"])] = int(r["n"])
        return out

    def prune_old(self) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=self.retention_days)).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM benchmark_outbox WHERE status = 'sent' AND created_at < ?",
                (cutoff,),
            )
            return cur.rowcount

    async def flush(self, sync_fn: SyncCallback, *, limit: int = 25) -> dict[str, int]:
        """Deliver pending outbox batches idempotently to FastAPI."""
        sent = 0
        failed = 0
        retried = 0
        for entry in self.list_pending(limit=limit):
            try:
                await sync_fn(entry.run_id, entry.payload)
            except Exception as exc:
                new_status = self.mark_retry_or_failed(entry.id, f"{type(exc).__name__}: {exc}")
                if new_status == "failed":
                    failed += 1
                else:
                    retried += 1
            else:
                self.mark_sent(entry.id)
                sent += 1
        return {"sent": sent, "retried": retried, "failed": failed}
