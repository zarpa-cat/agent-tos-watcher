"""Fetch and extract text from ToS/policy pages."""

from __future__ import annotations

import hashlib
import re

import httpx
import trafilatura

USER_AGENT = "agent-tos-watcher/0.1.0 (+https://github.com/zarpa-cat/agent-tos-watcher)"

# Sections to target when extracting text (trafilatura is main path)
_WHITESPACE_RE = re.compile(r"\s+")


class FetchError(Exception):
    """Raised when a page cannot be fetched."""


def fetch_raw(url: str, timeout: float = 30.0) -> str:
    """Fetch raw HTML for a URL."""
    try:
        resp = httpx.get(
            url,
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        return resp.text
    except httpx.HTTPStatusError as exc:
        raise FetchError(f"HTTP {exc.response.status_code} for {url}") from exc
    except httpx.RequestError as exc:
        raise FetchError(f"Request failed for {url}: {exc}") from exc


def extract_text(html: str) -> str:
    """Extract readable text from HTML, stripping nav/footer/boilerplate."""
    extracted = trafilatura.extract(
        html,
        include_comments=False,
        include_tables=True,
        no_fallback=False,
        favor_recall=True,
    )
    if extracted:
        # Normalize whitespace
        return _WHITESPACE_RE.sub(" ", extracted).strip()

    # Fallback: crude tag stripper
    no_tags = re.sub(r"<[^>]+>", " ", html)
    return _WHITESPACE_RE.sub(" ", no_tags).strip()


def compute_hash(text: str) -> str:
    """SHA-256 of normalized text content."""
    return hashlib.sha256(text.encode()).hexdigest()


def fetch_and_hash(url: str, timeout: float = 30.0) -> tuple[str, str]:
    """Fetch a URL, extract text, return (text, hash)."""
    html = fetch_raw(url, timeout=timeout)
    text = extract_text(html)
    return text, compute_hash(text)
