"""Durable append-only event journal for autonomous-agent recovery and audit."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4


@runtime_checkable
class EventStore(Protocol):
    """Append-only persistence contract used by the paper engine.

    Implementations must preserve append order, reject duplicate event IDs,
    and return events in append order for a correlation ID. A future external
    database adapter can implement this contract without changing trading logic.
    """

    def append(
        self,
        event_type: str,
        correlation_id: str,
        payload: dict[str, Any],
        *,
        occurred_at: datetime | None = None,
        event_id: str | None = None,
    ) -> AgentEvent: ...

    def read(self, correlation_id: str) -> tuple[AgentEvent, ...]: ...


class EventStoreError(RuntimeError):
    """Raised when an event cannot be safely persisted or decoded."""


@dataclass(frozen=True)
class AgentEvent:
    event_id: str
    event_type: str
    occurred_at: datetime
    correlation_id: str
    payload: dict[str, Any]


class SQLiteEventStore:
    """SQLite WAL-backed append-only event journal; no broker or network access."""

    def __init__(self, database_path: str | Path):
        if str(database_path) == ":memory:":
            raise ValueError("Use a file-backed SQLite database so events survive restarts")
        resolved_path = Path(database_path).expanduser().resolve()
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        self.database_path = str(resolved_path)
        self._initialise()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        # Persist each committed journal transaction to durable storage.
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialise(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    correlation_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_agent_events_correlation "
                "ON agent_events(correlation_id, sequence)"
            )

    def append(
        self,
        event_type: str,
        correlation_id: str,
        payload: dict[str, Any],
        *,
        occurred_at: datetime | None = None,
        event_id: str | None = None,
    ) -> AgentEvent:
        if not event_type.strip() or not correlation_id.strip():
            raise ValueError("event_type and correlation_id are required")
        stamp = occurred_at or datetime.now(timezone.utc)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        identifier = event_id or str(uuid4())
        try:
            payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise EventStoreError(f"event payload is not safe JSON: {exc}") from exc
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO agent_events "
                    "(event_id, event_type, occurred_at, correlation_id, payload_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (identifier, event_type, stamp.isoformat(), correlation_id, payload_json),
                )
        except sqlite3.IntegrityError as exc:
            raise EventStoreError("duplicate event_id; event was not appended") from exc
        return AgentEvent(identifier, event_type, stamp, correlation_id, payload)

    def read(self, correlation_id: str) -> tuple[AgentEvent, ...]:
        if not correlation_id.strip():
            raise ValueError("correlation_id is required")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT event_id, event_type, occurred_at, correlation_id, payload_json "
                "FROM agent_events WHERE correlation_id = ? ORDER BY sequence",
                (correlation_id,),
            ).fetchall()
        events: list[AgentEvent] = []
        for row in rows:
            try:
                stamp = datetime.fromisoformat(row["occurred_at"])
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise EventStoreError("stored event is corrupt") from exc
            events.append(
                AgentEvent(
                    row["event_id"], row["event_type"], stamp,
                    row["correlation_id"], payload,
                )
            )
        return tuple(events)
