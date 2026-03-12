"""Core check logic: fetch, compare, record."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .db import (
    connect,
    get_db_path,
    get_watch,
    record_change,
    upsert_watch,
)
from .differ import has_meaningful_change, unified_diff
from .fetcher import FetchError, fetch_and_hash


@dataclass
class CheckResult:
    url: str
    changed: bool
    new_hash: str
    old_hash: str | None
    diff: str | None
    error: str | None
    first_seen: bool  # True if this is the first time we've checked


def check_url(
    url: str,
    db_path: Path | None = None,
    timeout: float = 30.0,
) -> CheckResult:
    """Check a URL for changes. Updates state in DB."""
    path = get_db_path(db_path)

    try:
        new_text, new_hash = fetch_and_hash(url, timeout=timeout)
    except FetchError as exc:
        return CheckResult(
            url=url,
            changed=False,
            new_hash="",
            old_hash=None,
            diff=None,
            error=str(exc),
            first_seen=False,
        )

    with connect(path) as conn:
        existing = get_watch(conn, url)
        now = datetime.now(UTC)

        if existing is None or existing.last_hash is None:
            # First time seeing this URL
            upsert_watch(
                conn,
                url,
                last_hash=new_hash,
                last_text=new_text,
                last_checked=now,
            )
            return CheckResult(
                url=url,
                changed=False,
                new_hash=new_hash,
                old_hash=None,
                diff=None,
                error=None,
                first_seen=True,
            )

        old_hash = existing.last_hash
        old_text = existing.last_text or ""

        if new_hash == old_hash:
            upsert_watch(conn, url, last_checked=now)
            return CheckResult(
                url=url,
                changed=False,
                new_hash=new_hash,
                old_hash=old_hash,
                diff=None,
                error=None,
                first_seen=False,
            )

        # Content changed — but check if it's meaningful
        if not has_meaningful_change(old_text, new_text):
            upsert_watch(conn, url, last_hash=new_hash, last_text=new_text, last_checked=now)
            return CheckResult(
                url=url,
                changed=False,
                new_hash=new_hash,
                old_hash=old_hash,
                diff=None,
                error=None,
                first_seen=False,
            )

        diff = unified_diff(old_text, new_text)
        record_change(conn, url, old_hash, new_hash, diff_text=diff)
        upsert_watch(
            conn,
            url,
            last_hash=new_hash,
            last_text=new_text,
            last_checked=now,
            last_changed=now,
            increment_change=True,
        )

        return CheckResult(
            url=url,
            changed=True,
            new_hash=new_hash,
            old_hash=old_hash,
            diff=diff,
            error=None,
            first_seen=False,
        )


@dataclass
class CheckAllResult:
    total: int
    changed: list[CheckResult]
    errors: list[CheckResult]
    unchanged: int


def check_all(db_path: Path | None = None, timeout: float = 30.0) -> CheckAllResult:
    """Check every watched URL. Returns summary of changed/error/unchanged."""
    from .db import list_watches

    path = get_db_path(db_path)
    with connect(path) as conn:
        entries = list_watches(conn)

    urls = [e.url for e in entries]
    results: list[CheckResult] = []
    for url in urls:
        results.append(check_url(url, db_path=db_path, timeout=timeout))

    changed = [r for r in results if r.changed]
    errors = [r for r in results if r.error is not None]
    unchanged = len(results) - len(changed) - len(errors)

    return CheckAllResult(
        total=len(results),
        changed=changed,
        errors=errors,
        unchanged=unchanged,
    )


def add_watch(url: str, db_path: Path | None = None) -> None:
    """Register a URL to be watched (without fetching yet)."""
    path = get_db_path(db_path)
    with connect(path) as conn:
        existing = get_watch(conn, url)
        if existing is None:
            upsert_watch(conn, url)


def list_all(db_path: Path | None = None) -> list[object]:
    """Return all watch entries."""
    from .db import list_watches

    path = get_db_path(db_path)
    with connect(path) as conn:
        return list_watches(conn)


def get_change_history(url: str, db_path: Path | None = None, limit: int = 10) -> list[object]:
    """Return change history for a URL."""
    from .db import get_history

    path = get_db_path(db_path)
    with connect(path) as conn:
        return get_history(conn, url, limit=limit)


def remove_url(url: str, db_path: Path | None = None) -> bool:
    """Remove a URL from the watchlist."""
    from .db import remove_watch

    path = get_db_path(db_path)
    with connect(path) as conn:
        return remove_watch(conn, url)
