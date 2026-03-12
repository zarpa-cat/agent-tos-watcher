"""Tests for checker module (integration with db + fetcher)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytest_httpx import HTTPXMock

from agent_tos_watcher.checker import (
    add_watch,
    check_url,
    get_change_history,
    list_all,
    remove_url,
)

TOS_URL = "https://example.com/terms"

TERMS_V1 = """
<html><body>
<h1>Terms of Service</h1>
<p>By using our service you agree to the following terms.</p>
<p>We will never sell your data to third parties.</p>
<p>You may cancel your subscription at any time.</p>
</body></html>
"""

TERMS_V2 = """
<html><body>
<h1>Terms of Service</h1>
<p>By using our service you agree to the following terms.</p>
<p>We may share your data with trusted advertising partners.</p>
<p>Cancellation is subject to a 30-day notice period.</p>
</body></html>
"""


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "test.sqlite"


def test_first_check_returns_first_seen(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    result = check_url(TOS_URL, db_path=db)

    assert result.first_seen is True
    assert result.changed is False
    assert result.error is None
    assert len(result.new_hash) == 64


def test_second_check_no_change(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    check_url(TOS_URL, db_path=db)  # baseline

    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    result = check_url(TOS_URL, db_path=db)

    assert result.changed is False
    assert result.first_seen is False
    assert result.error is None


def test_check_detects_change(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    r1 = check_url(TOS_URL, db_path=db)

    httpx_mock.add_response(url=TOS_URL, text=TERMS_V2)
    r2 = check_url(TOS_URL, db_path=db)

    assert r1.first_seen is True
    assert r2.changed is True
    assert r2.diff is not None
    assert r2.old_hash == r1.new_hash


def test_check_records_history_on_change(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    check_url(TOS_URL, db_path=db)

    httpx_mock.add_response(url=TOS_URL, text=TERMS_V2)
    check_url(TOS_URL, db_path=db)

    history = get_change_history(TOS_URL, db_path=db)
    assert len(history) == 1


def test_check_fetch_error_returns_error(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=TOS_URL, status_code=503)
    result = check_url(TOS_URL, db_path=db)

    assert result.error is not None
    assert result.changed is False


def test_add_watch_then_list(db: Path) -> None:
    add_watch(TOS_URL, db_path=db)
    add_watch("https://stripe.com/privacy", db_path=db)

    entries = list_all(db_path=db)
    assert len(entries) == 2
    urls = {e.url for e in entries}  # type: ignore[union-attr]
    assert TOS_URL in urls


def test_add_watch_idempotent(db: Path) -> None:
    add_watch(TOS_URL, db_path=db)
    add_watch(TOS_URL, db_path=db)  # second call should not error

    entries = list_all(db_path=db)
    assert len(entries) == 1


def test_remove_url(db: Path) -> None:
    add_watch(TOS_URL, db_path=db)
    removed = remove_url(TOS_URL, db_path=db)
    assert removed is True

    entries = list_all(db_path=db)
    assert len(entries) == 0


def test_remove_nonexistent_url(db: Path) -> None:
    removed = remove_url("https://nothere.com", db_path=db)
    assert removed is False


def test_multiple_changes_tracked(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    check_url(TOS_URL, db_path=db)

    httpx_mock.add_response(url=TOS_URL, text=TERMS_V2)
    check_url(TOS_URL, db_path=db)

    httpx_mock.add_response(url=TOS_URL, text=TERMS_V1)
    check_url(TOS_URL, db_path=db)

    history = get_change_history(TOS_URL, db_path=db)
    assert len(history) == 2
