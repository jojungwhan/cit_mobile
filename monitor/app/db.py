"""SQLite persistence layer (WAL mode) with strict Section 05 schema."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stations (
    station_alias TEXT PRIMARY KEY,
    phone_alias TEXT,
    state TEXT NOT NULL DEFAULT 'offline',
    last_heartbeat_utc TEXT,
    last_live_check_utc TEXT,
    last_component_flags_json TEXT,
    last_error_category TEXT NOT NULL DEFAULT 'none',
    last_action_code TEXT NOT NULL DEFAULT 'init',
    retries INTEGER NOT NULL DEFAULT 0,
    consecutive_bad_checks INTEGER NOT NULL DEFAULT 0,
    consecutive_healthy_checks INTEGER NOT NULL DEFAULT 0,
    blocker_category TEXT,
    blocker_reported_by TEXT,
    blocker_since_utc TEXT,
    maintenance INTEGER NOT NULL DEFAULT 0,
    maintenance_by TEXT,
    maintenance_reason TEXT,
    maintenance_since_utc TEXT,
    active_incident_id INTEGER,
    updated_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS minute_buckets (
    station_alias TEXT NOT NULL,
    minute_epoch INTEGER NOT NULL,
    status TEXT NOT NULL,
    report_count INTEGER NOT NULL DEFAULT 1,
    first_seen_utc TEXT NOT NULL,
    last_seen_utc TEXT NOT NULL,
    PRIMARY KEY (station_alias, minute_epoch)
);

CREATE INDEX IF NOT EXISTS idx_minute_buckets_station_epoch
    ON minute_buckets (station_alias, minute_epoch);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_alias TEXT NOT NULL,
    utc_time TEXT NOT NULL,
    state TEXT NOT NULL,
    component_flags_json TEXT,
    retries INTEGER NOT NULL DEFAULT 0,
    error_category TEXT NOT NULL DEFAULT 'none',
    action_code TEXT NOT NULL,
    operator_alias TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_station_time
    ON events (station_alias, utc_time);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_alias TEXT NOT NULL,
    opened_utc TEXT NOT NULL,
    category TEXT NOT NULL,
    state TEXT NOT NULL,
    summary TEXT NOT NULL,
    initial_alert_sent INTEGER NOT NULL DEFAULT 0,
    offline_alert_sent INTEGER NOT NULL DEFAULT 0,
    acked_utc TEXT,
    acked_by TEXT,
    escalated_utc TEXT,
    healthy_streak_since_open INTEGER NOT NULL DEFAULT 0,
    returned_healthy_utc TEXT,
    post_recovery_live_check_id INTEGER,
    closed_utc TEXT,
    closed_by_live_check_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_incidents_station_open
    ON incidents (station_alias, closed_utc);

CREATE TABLE IF NOT EXISTS live_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_alias TEXT NOT NULL,
    utc_time TEXT NOT NULL,
    operator_alias TEXT NOT NULL,
    time_to_control_sec REAL NOT NULL,
    windows_locked_prior INTEGER NOT NULL DEFAULT 0,
    harmless_tap_ok INTEGER NOT NULL DEFAULT 1,
    notes_redacted TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_live_checks_station_time
    ON live_checks (station_alias, utc_time);
"""


class Database:
    """Thread-safe SQLite wrapper."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.RLock()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self.transaction() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()
