"""SQLite state storage for watched pages."""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_DB_PATH = Path.home() / ".tos-watcher" / "db.sqlite"


@dataclass
class WatchEntry:
    url: str
    last_hash: str | None
    last_text: str | None
    last_checked: datetime | None
    last_changed: datetime | None
    change_count: int


@dataclass
class ChangeRecord:
    url: str
    detected_at: datetime
    old_hash: str
    new_hash: str
    diff_text: str | None


def get_db_path(override: Path | None = None) -> Path:
    import os

    if override:
        return override
    env = os.environ.get("TOS_WATCHER_DB")
    if env:
        return Path(env)
    return DEFAULT_DB_PATH


@contextmanager
def connect(db_path: Path) -> Generator[sqlite3.Connection, None, None]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS watches (
            url         TEXT PRIMARY KEY,
            last_hash   TEXT,
            last_text   TEXT,
            last_checked TEXT,
            last_changed TEXT,
            change_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS changes (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            url         TEXT NOT NULL,
            detected_at TEXT NOT NULL,
            old_hash    TEXT NOT NULL,
            new_hash    TEXT NOT NULL,
            diff_text   TEXT
        );
    """)


def upsert_watch(
    conn: sqlite3.Connection,
    url: str,
    *,
    last_hash: str | None = None,
    last_text: str | None = None,
    last_checked: datetime | None = None,
    last_changed: datetime | None = None,
    increment_change: bool = False,
) -> None:
    existing = get_watch(conn, url)
    if existing is None:
        conn.execute(
            """
            INSERT INTO watches (url, last_hash, last_text, last_checked, last_changed, change_count)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                url,
                last_hash,
                last_text,
                last_checked.isoformat() if last_checked else None,
                last_changed.isoformat() if last_changed else None,
                1 if increment_change else 0,
            ),
        )
    else:
        change_count = existing.change_count + (1 if increment_change else 0)
        conn.execute(
            """
            UPDATE watches SET
                last_hash = COALESCE(?, last_hash),
                last_text = COALESCE(?, last_text),
                last_checked = COALESCE(?, last_checked),
                last_changed = COALESCE(?, last_changed),
                change_count = ?
            WHERE url = ?
            """,
            (
                last_hash,
                last_text,
                last_checked.isoformat() if last_checked else None,
                last_changed.isoformat() if last_changed else None,
                change_count,
                url,
            ),
        )


def get_watch(conn: sqlite3.Connection, url: str) -> WatchEntry | None:
    row = conn.execute("SELECT * FROM watches WHERE url = ?", (url,)).fetchone()
    if row is None:
        return None
    return _row_to_entry(row)


def list_watches(conn: sqlite3.Connection) -> list[WatchEntry]:
    rows = conn.execute("SELECT * FROM watches ORDER BY url").fetchall()
    return [_row_to_entry(r) for r in rows]


def record_change(
    conn: sqlite3.Connection,
    url: str,
    old_hash: str,
    new_hash: str,
    diff_text: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO changes (url, detected_at, old_hash, new_hash, diff_text)
        VALUES (?, ?, ?, ?, ?)
        """,
        (url, datetime.now(UTC).isoformat(), old_hash, new_hash, diff_text),
    )


def get_history(conn: sqlite3.Connection, url: str, limit: int = 10) -> list[ChangeRecord]:
    rows = conn.execute(
        "SELECT * FROM changes WHERE url = ? ORDER BY detected_at DESC LIMIT ?",
        (url, limit),
    ).fetchall()
    return [
        ChangeRecord(
            url=row["url"],
            detected_at=datetime.fromisoformat(row["detected_at"]),
            old_hash=row["old_hash"],
            new_hash=row["new_hash"],
            diff_text=row["diff_text"],
        )
        for row in rows
    ]


def remove_watch(conn: sqlite3.Connection, url: str) -> bool:
    cursor = conn.execute("DELETE FROM watches WHERE url = ?", (url,))
    return cursor.rowcount > 0


def _row_to_entry(row: sqlite3.Row) -> WatchEntry:
    return WatchEntry(
        url=row["url"],
        last_hash=row["last_hash"],
        last_text=row["last_text"],
        last_checked=datetime.fromisoformat(row["last_checked"]) if row["last_checked"] else None,
        last_changed=datetime.fromisoformat(row["last_changed"]) if row["last_changed"] else None,
        change_count=row["change_count"],
    )
