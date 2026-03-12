"""Tests for Phase 3: webhook/Slack notification module."""

from __future__ import annotations

import json

import httpx
import pytest
from pytest_httpx import HTTPXMock

from agent_tos_watcher.checker import CheckAllResult, CheckResult
from agent_tos_watcher.notifier import (
    NotifyError,
    _build_check_all_payload,
    _build_single_payload,
    _to_slack_blocks,
    notify_change,
    notify_check_all,
)

WEBHOOK_URL = "https://hooks.example.com/services/test"

# ── fixtures ─────────────────────────────────────────────────────────────────


def make_changed_result(url: str = "https://example.com/tos") -> CheckResult:
    return CheckResult(
        url=url,
        changed=True,
        new_hash="abc" * 20,
        old_hash="def" * 20,
        diff="- old line\n+ new line\n",
        error=None,
        first_seen=False,
    )


def make_unchanged_result(url: str = "https://example.com/tos") -> CheckResult:
    return CheckResult(
        url=url,
        changed=False,
        new_hash="abc" * 20,
        old_hash="abc" * 20,
        diff=None,
        error=None,
        first_seen=False,
    )


def make_error_result(url: str = "https://example.com/tos") -> CheckResult:
    return CheckResult(
        url=url,
        changed=False,
        new_hash="",
        old_hash=None,
        diff=None,
        error="HTTP 503",
        first_seen=False,
    )


def make_check_all_summary(
    *,
    changed: list[CheckResult] | None = None,
    errors: list[CheckResult] | None = None,
    unchanged_count: int = 0,
) -> CheckAllResult:
    changed = changed or []
    errors = errors or []
    return CheckAllResult(
        total=len(changed) + len(errors) + unchanged_count,
        changed=changed,
        errors=errors,
        unchanged=unchanged_count,
    )


# ── payload builders ──────────────────────────────────────────────────────────


def test_build_single_payload_structure() -> None:
    result = make_changed_result()
    payload = _build_single_payload(result)

    assert payload.event == "tos_changed"
    assert payload.url == result.url
    assert payload.old_hash == result.old_hash
    assert payload.new_hash == result.new_hash
    assert payload.diff == result.diff
    assert payload.changed_count == 1
    assert payload.urls_changed == [result.url]
    assert payload.error_count == 0


def test_build_check_all_payload_structure() -> None:
    r1 = make_changed_result("https://a.com")
    r2 = make_error_result("https://b.com")
    summary = make_check_all_summary(changed=[r1], errors=[r2], unchanged_count=3)

    payload = _build_check_all_payload(summary)

    assert payload.event == "tos_check_all"
    assert payload.changed_count == 1
    assert "https://a.com" in payload.urls_changed
    assert payload.error_count == 1
    assert "https://b.com" in payload.urls_errored


# ── slack blocks ──────────────────────────────────────────────────────────────


def test_slack_blocks_single_change() -> None:
    result = make_changed_result()
    payload = _build_single_payload(result)
    blocks = _to_slack_blocks(payload)

    assert "text" in blocks
    assert "blocks" in blocks
    assert isinstance(blocks["blocks"], list)
    # Header block
    header = blocks["blocks"][0]
    assert header["type"] == "header"
    assert "Change" in header["text"]["text"]
    # Body block contains URL
    body = blocks["blocks"][1]
    assert result.url in body["text"]["text"]


def test_slack_blocks_check_all_multiple() -> None:
    r1 = make_changed_result("https://a.com")
    r2 = make_changed_result("https://b.com")
    summary = make_check_all_summary(changed=[r1, r2], unchanged_count=1)
    payload = _build_check_all_payload(summary)
    blocks = _to_slack_blocks(payload)

    body_text = blocks["blocks"][1]["text"]["text"]
    assert "https://a.com" in body_text
    assert "https://b.com" in body_text


def test_slack_blocks_no_changes() -> None:
    summary = make_check_all_summary(unchanged_count=3)
    payload = _build_check_all_payload(summary)
    blocks = _to_slack_blocks(payload)

    body_text = blocks["blocks"][1]["text"]["text"]
    assert "unchanged" in body_text.lower() or "All" in body_text


def test_slack_diff_truncated_for_long_diffs() -> None:
    long_diff = "+" + "x" * 2000
    result = CheckResult(
        url="https://example.com",
        changed=True,
        new_hash="abc" * 20,
        old_hash="def" * 20,
        diff=long_diff,
        error=None,
        first_seen=False,
    )
    payload = _build_single_payload(result)
    blocks = _to_slack_blocks(payload)

    body_text = blocks["blocks"][1]["text"]["text"]
    assert "truncated" in body_text


# ── notify_change ─────────────────────────────────────────────────────────────


def test_notify_change_posts_json(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=200)
    result = make_changed_result()
    notify_change(WEBHOOK_URL, result)

    requests = httpx_mock.get_requests()
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert body["event"] == "tos_changed"
    assert body["url"] == result.url
    assert body["changed_count"] == 1


def test_notify_change_slack_format(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=200)
    result = make_changed_result()
    notify_change(WEBHOOK_URL, result, slack=True)

    requests = httpx_mock.get_requests()
    body = json.loads(requests[0].content)
    assert "blocks" in body
    assert "text" in body


def test_notify_change_http_error_raises(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=500, text="Server error")
    result = make_changed_result()

    with pytest.raises(NotifyError, match="500"):
        notify_change(WEBHOOK_URL, result)


def test_notify_change_network_error_raises(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_exception(httpx.ConnectError("refused"))
    result = make_changed_result()

    with pytest.raises(NotifyError, match="failed"):
        notify_change(WEBHOOK_URL, result)


# ── notify_check_all ──────────────────────────────────────────────────────────


def test_notify_check_all_fires_on_change(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=200)
    r1 = make_changed_result()
    summary = make_check_all_summary(changed=[r1], unchanged_count=2)

    notify_check_all(WEBHOOK_URL, summary)

    requests = httpx_mock.get_requests()
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert body["event"] == "tos_check_all"
    assert body["changed_count"] == 1


def test_notify_check_all_silent_when_nothing_changed(httpx_mock: HTTPXMock) -> None:
    summary = make_check_all_summary(unchanged_count=3)
    notify_check_all(WEBHOOK_URL, summary, only_on_change=True)

    # No requests should be made
    assert len(httpx_mock.get_requests()) == 0


def test_notify_check_all_fires_always_when_flag_off(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=200)
    summary = make_check_all_summary(unchanged_count=3)

    notify_check_all(WEBHOOK_URL, summary, only_on_change=False)

    assert len(httpx_mock.get_requests()) == 1


def test_notify_check_all_fires_on_errors(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=200)
    r1 = make_error_result()
    summary = make_check_all_summary(errors=[r1], unchanged_count=2)

    notify_check_all(WEBHOOK_URL, summary)

    assert len(httpx_mock.get_requests()) == 1
    body = json.loads(httpx_mock.get_requests()[0].content)
    assert body["error_count"] == 1


def test_notify_check_all_slack_format(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=200)
    r1 = make_changed_result()
    summary = make_check_all_summary(changed=[r1])

    notify_check_all(WEBHOOK_URL, summary, slack=True)

    body = json.loads(httpx_mock.get_requests()[0].content)
    assert "blocks" in body


def test_notify_check_all_error_raises(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=WEBHOOK_URL, method="POST", status_code=403, text="Forbidden")
    r1 = make_changed_result()
    summary = make_check_all_summary(changed=[r1])

    with pytest.raises(NotifyError, match="403"):
        notify_check_all(WEBHOOK_URL, summary)
