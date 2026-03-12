"""Tests for Phase 2 features: check-all, JSON output, --since filter."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytest_httpx import HTTPXMock
from typer.testing import CliRunner

from agent_tos_watcher.checker import (
    CheckAllResult,
    add_watch,
    check_all,
    check_url,
)
from agent_tos_watcher.cli import app

runner = CliRunner()

URL_A = "https://example.com/terms"
URL_B = "https://example.com/privacy"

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

PRIVACY_V1 = """
<html><body>
<h1>Privacy Policy</h1>
<p>We collect minimal data. We do not track you across sites.</p>
</body></html>
"""


# ── check_all() function ──────────────────────────────────────────────────────


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "test.sqlite"


def test_check_all_empty(db: Path) -> None:
    result = check_all(db_path=db)
    assert isinstance(result, CheckAllResult)
    assert result.total == 0
    assert result.changed == []
    assert result.errors == []
    assert result.unchanged == 0


def test_check_all_no_changes(httpx_mock: HTTPXMock, db: Path) -> None:
    # Seed baselines
    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    httpx_mock.add_response(url=URL_B, text=PRIVACY_V1)
    check_url(URL_A, db_path=db)
    check_url(URL_B, db_path=db)

    # check-all: no changes
    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    httpx_mock.add_response(url=URL_B, text=PRIVACY_V1)
    result = check_all(db_path=db)

    assert result.total == 2
    assert result.unchanged == 2
    assert result.changed == []
    assert result.errors == []


def test_check_all_detects_change(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    httpx_mock.add_response(url=URL_B, text=PRIVACY_V1)
    check_url(URL_A, db_path=db)
    check_url(URL_B, db_path=db)

    # URL_A changed, URL_B unchanged
    httpx_mock.add_response(url=URL_A, text=TERMS_V2)
    httpx_mock.add_response(url=URL_B, text=PRIVACY_V1)
    result = check_all(db_path=db)

    assert result.total == 2
    assert len(result.changed) == 1
    assert result.changed[0].url == URL_A
    assert result.unchanged == 1
    assert result.errors == []


def test_check_all_records_errors(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)  # baseline

    httpx_mock.add_response(url=URL_A, status_code=503)
    result = check_all(db_path=db)

    assert result.total == 1
    assert len(result.errors) == 1
    assert result.errors[0].url == URL_A
    assert result.unchanged == 0


# ── CLI: check-all command ────────────────────────────────────────────────────


def test_cli_check_all_exits_0_no_changes(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)

    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    result = runner.invoke(app, ["check-all", "--db", str(db)])
    assert result.exit_code == 0


def test_cli_check_all_exits_2_on_change(httpx_mock: HTTPXMock, db: Path) -> None:
    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)

    httpx_mock.add_response(url=URL_A, text=TERMS_V2)
    result = runner.invoke(app, ["check-all", "--db", str(db)])
    assert result.exit_code == 2


def test_cli_check_all_json_output(httpx_mock: HTTPXMock, db: Path) -> None:
    import json

    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)

    httpx_mock.add_response(url=URL_A, text=TERMS_V2)
    result = runner.invoke(app, ["check-all", "--db", str(db), "--json"])
    assert result.exit_code == 2

    data = json.loads(result.output)
    assert data["total"] == 1
    assert len(data["changed"]) == 1
    assert data["changed"][0]["url"] == URL_A


def test_cli_check_all_empty_watchlist(db: Path) -> None:
    result = runner.invoke(app, ["check-all", "--db", str(db)])
    assert result.exit_code == 0
    assert "No URLs" in result.output


# ── CLI: status --json ────────────────────────────────────────────────────────


def test_cli_status_json(httpx_mock: HTTPXMock, db: Path) -> None:
    import json

    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)

    result = runner.invoke(app, ["status", "--db", str(db), "--json"])
    assert result.exit_code == 0

    data = json.loads(result.output)
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["url"] == URL_A
    assert "last_checked" in data[0]
    assert "change_count" in data[0]


# ── CLI: history --json + --since ─────────────────────────────────────────────


def test_cli_history_json(httpx_mock: HTTPXMock, db: Path) -> None:
    import json

    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)
    httpx_mock.add_response(url=URL_A, text=TERMS_V2)
    check_url(URL_A, db_path=db)

    result = runner.invoke(app, ["history", URL_A, "--db", str(db), "--json"])
    assert result.exit_code == 0

    data = json.loads(result.output)
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["url"] == URL_A
    assert "detected_at" in data[0]
    assert "diff_text" in data[0]


def test_cli_history_since_filters(httpx_mock: HTTPXMock, db: Path) -> None:
    import json

    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)
    httpx_mock.add_response(url=URL_A, text=TERMS_V2)
    check_url(URL_A, db_path=db)

    # --since future date → no results
    future = "2099-01-01"
    result = runner.invoke(app, ["history", URL_A, "--db", str(db), "--since", future, "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data == []


def test_cli_history_since_past_shows_all(httpx_mock: HTTPXMock, db: Path) -> None:
    import json

    httpx_mock.add_response(url=URL_A, text=TERMS_V1)
    check_url(URL_A, db_path=db)
    httpx_mock.add_response(url=URL_A, text=TERMS_V2)
    check_url(URL_A, db_path=db)

    past = "2000-01-01"
    result = runner.invoke(app, ["history", URL_A, "--db", str(db), "--since", past, "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert len(data) == 1


def test_cli_history_since_invalid_date(db: Path) -> None:
    add_watch(URL_A, db_path=db)
    result = runner.invoke(app, ["history", URL_A, "--db", str(db), "--since", "not-a-date"])
    assert result.exit_code == 1
