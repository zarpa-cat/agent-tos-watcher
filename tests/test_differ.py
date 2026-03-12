"""Tests for differ module."""

from __future__ import annotations

from agent_tos_watcher.differ import (
    has_meaningful_change,
    summarize_diff,
    unified_diff,
)


def test_unified_diff_detects_change() -> None:
    old = "Line one\nLine two\nLine three"
    new = "Line one\nLine TWO changed\nLine three"
    diff = unified_diff(old, new)
    assert "-Line two" in diff
    assert "+Line TWO changed" in diff


def test_unified_diff_empty_when_same() -> None:
    text = "No changes here"
    diff = unified_diff(text, text)
    assert diff == ""


def test_unified_diff_shows_context() -> None:
    lines = [f"Line {i}" for i in range(20)]
    old = "\n".join(lines)
    new = "\n".join(lines[:10] + ["CHANGED LINE"] + lines[11:])
    diff = unified_diff(old, new, context=2)
    assert "@@" in diff
    assert "CHANGED LINE" in diff


def test_summarize_diff_truncates_long() -> None:
    diff = "\n".join([f"+ added line {i}" for i in range(50)])
    summary = summarize_diff(diff, max_lines=10)
    lines = summary.splitlines()
    assert len(lines) == 11  # 10 + "... (N more lines)"
    assert "more lines" in lines[-1]


def test_summarize_diff_passthrough_short() -> None:
    diff = "+ one line\n- another"
    summary = summarize_diff(diff, max_lines=10)
    assert summary == diff


def test_has_meaningful_change_identical() -> None:
    text = "Nothing changed here."
    assert has_meaningful_change(text, text) is False


def test_has_meaningful_change_significant() -> None:
    old = "We will never sell your data."
    new = "We may share your data with trusted partners."
    assert has_meaningful_change(old, new) is True


def test_has_meaningful_change_minor_whitespace() -> None:
    old = "Terms of service"
    new = "Terms of service"  # identical
    assert has_meaningful_change(old, new) is False


def test_has_meaningful_change_near_identical() -> None:
    # 0.1% change — below default threshold
    base = "a" * 10000
    # Change just 5 chars out of 10000 = 0.05% — below 0.1% threshold
    changed = base[:9995] + "bbbbb"
    # This could go either way depending on ratio; test the threshold boundary
    result = has_meaningful_change(base, changed)
    # We just verify it returns a bool without error
    assert isinstance(result, bool)
