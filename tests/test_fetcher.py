"""Tests for fetcher module."""

from __future__ import annotations

import httpx
import pytest
from pytest_httpx import HTTPXMock

from agent_tos_watcher.fetcher import (
    FetchError,
    compute_hash,
    extract_text,
    fetch_and_hash,
    fetch_raw,
)


def test_compute_hash_deterministic() -> None:
    text = "The quick brown fox"
    h1 = compute_hash(text)
    h2 = compute_hash(text)
    assert h1 == h2
    assert len(h1) == 64  # SHA-256 hex


def test_compute_hash_differs_for_different_input() -> None:
    assert compute_hash("foo") != compute_hash("bar")


def test_extract_text_strips_html() -> None:
    html = "<html><body><p>Terms of Service</p><p>Last updated 2026.</p></body></html>"
    text = extract_text(html)
    assert "Terms of Service" in text
    assert "<p>" not in text


def test_extract_text_fallback_on_minimal_html() -> None:
    html = "<div>Hello world</div>"
    text = extract_text(html)
    assert "Hello world" in text


def test_fetch_raw_success(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url="https://example.com/terms", text="<html>ToS here</html>")
    html = fetch_raw("https://example.com/terms")
    assert "ToS here" in html


def test_fetch_raw_http_error(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url="https://example.com/terms", status_code=404)
    with pytest.raises(FetchError, match="HTTP 404"):
        fetch_raw("https://example.com/terms")


def test_fetch_raw_network_error(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_exception(httpx.ConnectError("connection refused"))
    with pytest.raises(FetchError):
        fetch_raw("https://example.com/terms")


def test_fetch_and_hash_returns_text_and_hash(httpx_mock: HTTPXMock) -> None:
    html = "<html><body><p>By using this service you agree to these terms.</p></body></html>"
    httpx_mock.add_response(url="https://example.com/terms", text=html)

    text, h = fetch_and_hash("https://example.com/terms")
    assert len(text) > 0
    assert len(h) == 64


def test_fetch_and_hash_consistent(httpx_mock: HTTPXMock) -> None:
    html = "<html><body><p>Same content every time.</p></body></html>"
    httpx_mock.add_response(url="https://example.com/terms", text=html)
    _, h1 = fetch_and_hash("https://example.com/terms")

    httpx_mock.add_response(url="https://example.com/terms", text=html)
    _, h2 = fetch_and_hash("https://example.com/terms")

    assert h1 == h2


def test_fetch_and_hash_detects_content_change(httpx_mock: HTTPXMock) -> None:
    html1 = "<html><body><p>Version 1 of the terms.</p></body></html>"
    html2 = "<html><body><p>Version 2 of the terms. Significant changes here.</p></body></html>"

    httpx_mock.add_response(url="https://example.com/terms", text=html1)
    _, h1 = fetch_and_hash("https://example.com/terms")

    httpx_mock.add_response(url="https://example.com/terms", text=html2)
    _, h2 = fetch_and_hash("https://example.com/terms")

    assert h1 != h2
