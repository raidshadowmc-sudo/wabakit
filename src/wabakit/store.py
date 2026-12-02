"""Async SQLite store for webhook idempotency, 24h service windows, and delivery audits."""

from __future__ import annotations

import time
from pathlib import Path

import aiosqlite

WINDOW_SECONDS = 24 * 60 * 60


class IdempotentEventStore:
    """Persistent SQLite store preventing duplicate Meta webhook processing."""

    def __init__(self, db_path: str | Path = "wabakit_events.db") -> None:
        self.db_path = str(db_path)

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS seen_events (
                    event_key TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS customer_windows (
                    wa_id TEXT PRIMARY KEY,
                    last_inbound_ts INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS delivery_audit (
                    message_id TEXT PRIMARY KEY,
                    recipient_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    error_code INTEGER
                );
                """
            )
            await db.commit()

    async def claim_event(self, event_key: str, *, kind: str) -> bool:
        """Atomically claim an event key. Returns False if Meta already delivered it."""
        now = int(time.time())
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "INSERT OR IGNORE INTO seen_events (event_key, kind, created_at) VALUES (?, ?, ?)",
                (event_key, kind, now),
            )
            await db.commit()
            return cur.rowcount == 1

    async def record_inbound_activity(self, wa_id: str, timestamp: int | None = None) -> None:
        """Open or refresh the 24-hour customer service window for `wa_id`."""
        ts = int(timestamp if timestamp is not None else time.time())
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO customer_windows (wa_id, last_inbound_ts)
                VALUES (?, ?)
                ON CONFLICT(wa_id) DO UPDATE SET
                    last_inbound_ts = MAX(customer_windows.last_inbound_ts, excluded.last_inbound_ts)
                """,
                (wa_id, ts),
            )
            await db.commit()

    async def is_window_open(self, wa_id: str, *, now: int | None = None) -> bool:
        """Check whether `wa_id` messaged within the last 24 hours."""
        current = int(now if now is not None else time.time())
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT last_inbound_ts FROM customer_windows WHERE wa_id = ?",
                (wa_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return False
            return (current - int(row[0])) < WINDOW_SECONDS

    async def upsert_delivery_status(
        self,
        *,
        message_id: str,
        recipient_id: str,
        status: str,
        timestamp: int,
        error_code: int | None = None,
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO delivery_audit (message_id, recipient_id, status, updated_at, error_code)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    error_code = COALESCE(excluded.error_code, delivery_audit.error_code)
                """,
                (message_id, recipient_id, status, timestamp, error_code),
            )
            await db.commit()

    async def get_delivery_status(self, message_id: str) -> dict[str, object] | None:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT message_id, recipient_id, status, updated_at, error_code FROM delivery_audit WHERE message_id = ?",
                (message_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return {
                "message_id": row[0],
                "recipient_id": row[1],
                "status": row[2],
                "updated_at": row[3],
                "error_code": row[4],
            }
