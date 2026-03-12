"""Generate readable diffs between two text versions."""

from __future__ import annotations

import difflib


def unified_diff(old_text: str, new_text: str, context: int = 3) -> str:
    """Return a unified diff string between old and new text."""
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile="previous",
            tofile="current",
            n=context,
        )
    )
    if not diff_lines:
        return ""
    return "".join(diff_lines)


def summarize_diff(diff_text: str, max_lines: int = 20) -> str:
    """Summarize a diff for notification purposes (first N lines)."""
    lines = diff_text.splitlines()
    if len(lines) <= max_lines:
        return diff_text
    head = lines[:max_lines]
    remaining = len(lines) - max_lines
    head.append(f"... ({remaining} more lines)")
    return "\n".join(head)


def has_meaningful_change(old_text: str, new_text: str, min_ratio: float = 0.001) -> bool:
    """True if the change is more than noise (whitespace/timestamp drift)."""
    if old_text == new_text:
        return False
    ratio = difflib.SequenceMatcher(None, old_text, new_text).ratio()
    # A ratio < 1.0 means change; we only suppress if similarity is very close (>99.9%)
    return (1.0 - ratio) >= min_ratio
