"""Webhook and Slack notifications for ToS changes."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from .checker import CheckAllResult, CheckResult

logger = logging.getLogger(__name__)

# Default timeout for outbound webhook calls (seconds)
NOTIFY_TIMEOUT = 10.0


@dataclass
class WebhookPayload:
    """Generic webhook payload sent on change detection."""

    event: str  # "tos_changed" | "tos_check_all"
    detected_at: str  # ISO 8601
    changed_count: int
    urls_changed: list[str]
    error_count: int
    urls_errored: list[str]
    # Present when a single URL changed
    url: str | None = None
    old_hash: str | None = None
    new_hash: str | None = None
    diff: str | None = None


class NotifyError(Exception):
    """Raised when a webhook call fails."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _build_single_payload(result: CheckResult) -> WebhookPayload:
    return WebhookPayload(
        event="tos_changed",
        detected_at=_now_iso(),
        changed_count=1,
        urls_changed=[result.url],
        error_count=0,
        urls_errored=[],
        url=result.url,
        old_hash=result.old_hash,
        new_hash=result.new_hash,
        diff=result.diff,
    )


def _build_check_all_payload(summary: CheckAllResult) -> WebhookPayload:
    return WebhookPayload(
        event="tos_check_all",
        detected_at=_now_iso(),
        changed_count=len(summary.changed),
        urls_changed=[r.url for r in summary.changed],
        error_count=len(summary.errors),
        urls_errored=[r.url for r in summary.errors],
    )


def _to_slack_blocks(payload: WebhookPayload) -> dict[str, object]:
    """Convert a WebhookPayload to Slack Block Kit format."""
    if payload.changed_count == 1 and payload.url:
        header_text = "⚠️ ToS Change Detected"
        body_lines = [
            f"*URL:* <{payload.url}>",
            f"*Detected:* {payload.detected_at}",
        ]
        if payload.old_hash and payload.new_hash:
            body_lines.append(
                f"*Hash:* `{payload.old_hash[:12]}…` → `{payload.new_hash[:12]}…`"
            )
        if payload.diff:
            # Truncate diff for Slack (3000 char block limit)
            diff_preview = payload.diff[:1000]
            if len(payload.diff) > 1000:
                diff_preview += "\n…(truncated)"
            body_lines.append(f"\n```{diff_preview}```")
        fallback = f"⚠️ ToS change detected: {payload.url}"
    else:
        header_text = "⚠️ ToS Check Summary"
        body_lines = [f"*Checked:* {payload.detected_at}"]
        if payload.changed_count:
            changed_list = "\n".join(f"  • <{u}>" for u in payload.urls_changed)
            body_lines.append(f"*Changed ({payload.changed_count}):*\n{changed_list}")
        if payload.error_count:
            error_list = "\n".join(f"  • <{u}>" for u in payload.urls_errored)
            body_lines.append(f"*Errors ({payload.error_count}):*\n{error_list}")
        if not payload.changed_count and not payload.error_count:
            body_lines.append("All URLs unchanged.")
        fallback = (
            f"⚠️ {payload.changed_count} changed, {payload.error_count} errors"
        )

    return {
        "text": fallback,
        "blocks": [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": header_text, "emoji": True},
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "\n".join(body_lines)},
            },
        ],
    }


def _send(webhook_url: str, body: dict[str, object], timeout: float = NOTIFY_TIMEOUT) -> None:
    """POST JSON body to webhook_url. Raises NotifyError on failure."""
    try:
        response = httpx.post(
            webhook_url,
            json=body,
            timeout=timeout,
            headers={"Content-Type": "application/json"},
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise NotifyError(
            f"Webhook returned {exc.response.status_code}: {exc.response.text[:200]}"
        ) from exc
    except httpx.RequestError as exc:
        raise NotifyError(f"Webhook request failed: {exc}") from exc


def notify_change(
    webhook_url: str,
    result: CheckResult,
    *,
    slack: bool = False,
    timeout: float = NOTIFY_TIMEOUT,
) -> None:
    """Send a webhook notification for a single changed URL.

    Args:
        webhook_url: HTTP(S) URL to POST to.
        result: The CheckResult with changed=True.
        slack: If True, format as Slack Block Kit message.
        timeout: Request timeout in seconds.
    """
    payload = _build_single_payload(result)
    if slack:
        body = _to_slack_blocks(payload)
    else:
        body = {k: v for k, v in asdict(payload).items() if v is not None}
    _send(webhook_url, body, timeout=timeout)


def notify_check_all(
    webhook_url: str,
    summary: CheckAllResult,
    *,
    slack: bool = False,
    only_on_change: bool = True,
    timeout: float = NOTIFY_TIMEOUT,
) -> None:
    """Send a webhook notification summarising a check-all run.

    Args:
        webhook_url: HTTP(S) URL to POST to.
        summary: The CheckAllResult.
        slack: If True, format as Slack Block Kit message.
        only_on_change: Only fire if at least one URL changed or errored (default True).
        timeout: Request timeout in seconds.
    """
    if only_on_change and not summary.changed and not summary.errors:
        return

    payload = _build_check_all_payload(summary)
    if slack:
        body = _to_slack_blocks(payload)
    else:
        body = {k: v for k, v in asdict(payload).items() if v is not None}
    _send(webhook_url, body, timeout=timeout)
