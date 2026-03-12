"""Tests for database layer."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from agent_tos_watcher.db import (
    connect,
    get_history,
    get_watch,
    list_watches,
    record_change,
    remove_watch,
    upsert_watch,
)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.sqlite"


def test_schema_creates_tables(db_path: Path) -> None:
    with connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert "watches" in tables
    assert "changes" in tables


def test_upsert_and_get_watch(db_path: Path) -> None:
    url = "https://example.com/terms"
    now = datetime(2026, 3, 12, 0, 0, 0)

    with connect(db_path) as conn:
        upsert_watch(conn, url, last_hash="abc123", last_checked=now)
        entry = get_watch(conn, url)

    assert entry is not None
    assert entry.url == url
    assert entry.last_hash == "abc123"
    assert entry.last_checked == now
    assert entry.change_count == 0


def test_get_watch_returns_none_for_unknown(db_path: Path) -> None:
    with connect(db_path) as conn:
        result = get_watch(conn, "https://notexist.com")
    assert result is None


def test_upsert_updates_existing(db_path: Path) -> None:
    url = "https://example.com/terms"
    t1 = datetime(2026, 3, 12, 0, 0, 0)
    t2 = datetime(2026, 3, 12, 1, 0, 0)

    with connect(db_path) as conn:
        upsert_watch(conn, url, last_hash="hash1", last_checked=t1)
        upsert_watch(conn, url, last_hash="hash2", last_checked=t2)
        entry = get_watch(conn, url)

    assert entry is not None
    assert entry.last_hash == "hash2"
    assert entry.last_checked == t2


def test_increment_change_count(db_path: Path) -> None:
    url = "https://example.com/terms"

    with connect(db_path) as conn:
        upsert_watch(conn, url, last_hash="hash1", increment_change=True)
        upsert_watch(conn, url, last_hash="hash2", increment_change=True)
        entry = get_watch(conn, url)

    assert entry is not None
    assert entry.change_count == 2


def test_list_watches(db_path: Path) -> None:
    with connect(db_path) as conn:
        upsert_watch(conn, "https://a.com/tos")
        upsert_watch(conn, "https://b.com/privacy")
        entries = list_watches(conn)

    assert len(entries) == 2
    urls = {e.url for e in entries}
    assert "https://a.com/tos" in urls
    assert "https://b.com/privacy" in urls


def test_record_and_get_history(db_path: Path) -> None:
    url = "https://example.com/terms"

    with connect(db_path) as conn:
        record_change(conn, url, "old_hash", "new_hash", diff_text="--- a\n+++ b")
        records = get_history(conn, url)

    assert len(records) == 1
    r = records[0]
    assert r.url == url
    assert r.old_hash == "old_hash"
    assert r.new_hash == "new_hash"
    assert r.diff_text == "--- a\n+++ b"


def test_history_limit(db_path: Path) -> None:
    url = "https://example.com/terms"

    with connect(db_path) as conn:
        for i in range(5):
            record_change(conn, url, f"old{i}", f"new{i}")
        records = get_history(conn, url, limit=3)

    assert len(records) == 3


def test_remove_watch(db_path: Path) -> None:
    url = "https://example.com/terms"

    with connect(db_path) as conn:
        upsert_watch(conn, url)
        removed = remove_watch(conn, url)
        entry = get_watch(conn, url)

    assert removed is True
    assert entry is None


def test_remove_nonexistent_returns_false(db_path: Path) -> None:
    with connect(db_path) as conn:
        removed = remove_watch(conn, "https://nothere.com")
    assert removed is False
