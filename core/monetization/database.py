"""SQLite schema and connection helpers for local monetization accounting."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from collections.abc import Iterator

DEFAULT_DB_PATH = ".data/monetization.sqlite3"


def database_path(path: str | Path | None = None) -> Path:
    value = path or os.getenv("MONETIZATION_DB_PATH", DEFAULT_DB_PATH)
    return Path(value).expanduser()


@contextmanager
def connect(path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    db_path = database_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        yield connection
    finally:
        connection.close()


def initialize_database(path: str | Path | None = None) -> None:
    """Create/migrate the local accounting schema; no payment processor is contacted."""
    with connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS developers (
                developer_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','suspended')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE TABLE IF NOT EXISTS agents (
                agent_id TEXT PRIMARY KEY,
                developer_id TEXT NOT NULL REFERENCES developers(developer_id),
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('draft','pending_review','approved','suspended')),
                developer_share_percent INTEGER NOT NULL CHECK(developer_share_percent = 80),
                platform_share_percent INTEGER NOT NULL CHECK(platform_share_percent = 20),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE TABLE IF NOT EXISTS clients (
                client_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                credits_balance INTEGER NOT NULL DEFAULT 0 CHECK(credits_balance >= 0),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE TABLE IF NOT EXISTS api_keys (
                key_id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(client_id),
                label TEXT NOT NULL,
                key_prefix TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                last_used_at TEXT,
                revoked_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_api_keys_client ON api_keys(client_id);
            CREATE TABLE IF NOT EXISTS credit_ledger (
                entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id TEXT NOT NULL REFERENCES clients(client_id),
                delta_credits INTEGER NOT NULL,
                reason TEXT NOT NULL,
                reference TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE INDEX IF NOT EXISTS idx_credit_ledger_client ON credit_ledger(client_id, entry_id);
            CREATE TABLE IF NOT EXISTS usage_events (
                request_id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(client_id),
                agent_id TEXT NOT NULL REFERENCES agents(agent_id),
                credits_charged INTEGER NOT NULL CHECK(credits_charged > 0),
                gross_microusd INTEGER NOT NULL CHECK(gross_microusd >= 0),
                developer_microusd INTEGER NOT NULL CHECK(developer_microusd >= 0),
                platform_microusd INTEGER NOT NULL CHECK(platform_microusd >= 0),
                status TEXT NOT NULL DEFAULT 'charged' CHECK(status IN ('reserved','charged','refunded')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                CHECK(gross_microusd = developer_microusd + platform_microusd)
            );
            CREATE INDEX IF NOT EXISTS idx_usage_agent ON usage_events(agent_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_usage_client ON usage_events(client_id, created_at);
            """
        )
        # Safe in-place migration for databases created by the first local prototype.
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(usage_events)")}
        if "status" not in columns:
            connection.execute(
                "ALTER TABLE usage_events ADD COLUMN status TEXT NOT NULL DEFAULT 'charged' "
                "CHECK(status IN ('reserved','charged','refunded'))"
            )
