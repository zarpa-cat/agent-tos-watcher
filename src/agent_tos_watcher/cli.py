"""CLI entry point for agent-tos-watcher."""

from __future__ import annotations

import json as _json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from .checker import (
    CheckAllResult,
    CheckResult,
    add_watch,
    check_all,
    check_url,
    get_change_history,
    list_all,
    remove_url,
)
from .daemon import DaemonConfig, DaemonStats, RunRecord, run_daemon
from .db import ChangeRecord, WatchEntry
from .notifier import NotifyError, notify_change, notify_check_all

# Env var for default notify URL (avoids passing --notify every time)
_NOTIFY_ENV = "TOS_WATCHER_NOTIFY_URL"

app = typer.Typer(
    name="tos-watcher",
    help="Monitor ToS/policy pages for changes. Built for agents.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
console = Console()
err_console = Console(stderr=True)


@app.command()
def watch(
    url: Annotated[str, typer.Argument(help="URL to add to watchlist")],
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
    check_now: Annotated[
        bool, typer.Option("--check-now/--no-check-now", help="Fetch immediately after adding")
    ] = True,
) -> None:
    """Add a URL to the watchlist and optionally fetch its initial state."""
    add_watch(url, db_path=db)

    if check_now:
        result = check_url(url, db_path=db)
        if result.error:
            err_console.print(f"[red]Error fetching {url}:[/] {result.error}")
            raise typer.Exit(1)
        if result.first_seen:
            console.print(
                f"[green]✓[/] Watching [bold]{url}[/] — baseline captured "
                f"(hash: {result.new_hash[:12]}…)"
            )
        else:
            console.print(f"[green]✓[/] Already watching [bold]{url}[/] — no change")
    else:
        console.print(f"[green]✓[/] Added [bold]{url}[/] to watchlist (not yet fetched)")


@app.command()
def check(
    url: Annotated[str, typer.Argument(help="URL to check")],
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
    show_diff: Annotated[
        bool, typer.Option("--diff/--no-diff", help="Print diff if changed")
    ] = True,
    output_json: Annotated[
        bool, typer.Option("--json", help="Output result as JSON (agent-friendly)")
    ] = False,
    notify: Annotated[
        str | None,
        typer.Option(
            "--notify",
            envvar=_NOTIFY_ENV,
            help="Webhook URL to POST to when a change is detected (env: TOS_WATCHER_NOTIFY_URL)",
        ),
    ] = None,
    notify_slack: Annotated[
        bool, typer.Option("--notify-slack", help="Format webhook payload as Slack Block Kit")
    ] = False,
) -> None:
    """Check a single URL for changes right now."""
    result = check_url(url, db_path=db)

    # Fire webhook if change detected
    if result.changed and notify:
        _fire_notify(notify, result=result, slack=notify_slack)

    if output_json:
        _print_result_json(result)
        if result.error:
            raise typer.Exit(1)
        if result.changed:
            raise typer.Exit(2)
        return

    if result.error:
        err_console.print(f"[red]Error:[/] {result.error}")
        raise typer.Exit(1)

    if result.first_seen:
        console.print(f"[blue]ℹ[/] First check — baseline captured for [bold]{url}[/]")
        console.print(f"  Hash: {result.new_hash[:12]}…")
    elif result.changed:
        console.print(f"[yellow]⚠  CHANGED:[/] [bold]{url}[/]")
        console.print(
            f"  Old: {result.old_hash[:12] if result.old_hash else 'none'}…"
            f"  →  New: {result.new_hash[:12]}…"
        )
        if show_diff and result.diff:
            console.print("\n[dim]--- diff ---[/dim]")
            _print_diff(result.diff)
        raise typer.Exit(2)  # exit code 2 = changed (useful for scripting)
    else:
        console.print(f"[green]✓ No change:[/] [bold]{url}[/]  ({result.new_hash[:12]}…)")


@app.command(name="check-all")
def check_all_cmd(
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
    output_json: Annotated[
        bool, typer.Option("--json", help="Output results as JSON (agent-friendly)")
    ] = False,
    show_diff: Annotated[
        bool, typer.Option("--diff/--no-diff", help="Print diffs for changed URLs")
    ] = False,
    notify: Annotated[
        str | None,
        typer.Option(
            "--notify",
            envvar=_NOTIFY_ENV,
            help="Webhook URL to POST to when changes are detected (env: TOS_WATCHER_NOTIFY_URL)",
        ),
    ] = None,
    notify_slack: Annotated[
        bool, typer.Option("--notify-slack", help="Format webhook payload as Slack Block Kit")
    ] = False,
    notify_always: Annotated[
        bool,
        typer.Option(
            "--notify-always",
            help="Fire webhook even when nothing changed (default: only on change/error)",
        ),
    ] = False,
) -> None:
    """Check all watched URLs. Exits 2 if any changed, 1 if any errors."""
    summary = check_all(db_path=db)

    # Fire webhook if any changes or errors
    if notify:
        _fire_notify_all(
            notify,
            summary=summary,
            slack=notify_slack,
            only_on_change=not notify_always,
        )

    if output_json:
        data = {
            "total": summary.total,
            "unchanged": summary.unchanged,
            "changed": [_result_to_dict(r) for r in summary.changed],
            "errors": [_result_to_dict(r) for r in summary.errors],
        }
        console.print_json(_json.dumps(data))
        if summary.errors:
            raise typer.Exit(1)
        if summary.changed:
            raise typer.Exit(2)
        return

    if summary.total == 0:
        console.print(
            "[dim]No URLs being watched. Use [bold]tos-watcher watch <url>[/] to add one.[/]"
        )
        return

    # Print summary line
    changed_count = len(summary.changed)
    error_count = len(summary.errors)
    if changed_count == 0 and error_count == 0:
        console.print(f"[green]✓[/] All {summary.total} URL(s) checked — no changes")
    else:
        console.print(
            f"Checked {summary.total} URL(s): "
            f"[yellow]{changed_count} changed[/], "
            f"[red]{error_count} errors[/], "
            f"{summary.unchanged} unchanged"
        )

    for r in summary.errors:
        err_console.print(f"  [red]✗ Error:[/] {r.url} — {r.error}")

    for r in summary.changed:
        console.print(f"  [yellow]⚠  Changed:[/] {r.url}")
        if show_diff and r.diff:
            _print_diff(r.diff)

    if summary.errors:
        raise typer.Exit(1)
    if summary.changed:
        raise typer.Exit(2)


@app.command()
def status(
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
    output_json: Annotated[
        bool, typer.Option("--json", help="Output as JSON (agent-friendly)")
    ] = False,
) -> None:
    """Show all watched URLs and their current state."""
    entries: list[WatchEntry] = list_all(db_path=db)  # type: ignore[assignment]

    if output_json:
        data = [_entry_to_dict(e) for e in entries]
        console.print_json(_json.dumps(data))
        return

    if not entries:
        console.print(
            "[dim]No URLs being watched. Use [bold]tos-watcher watch <url>[/] to add one.[/]"
        )
        return

    table = Table(box=box.SIMPLE, header_style="bold", show_edge=False)
    table.add_column("URL", no_wrap=False, max_width=60)
    table.add_column("Last checked", no_wrap=True)
    table.add_column("Last changed", no_wrap=True)
    table.add_column("Changes", justify="right")
    table.add_column("Hash", no_wrap=True)

    for e in entries:
        checked = e.last_checked.strftime("%Y-%m-%d %H:%M") if e.last_checked else "[dim]never[/]"
        changed = e.last_changed.strftime("%Y-%m-%d %H:%M") if e.last_changed else "[dim]—[/]"
        hash_str = (e.last_hash[:12] + "…") if e.last_hash else "[dim]none[/]"
        change_style = "yellow" if e.change_count > 0 else "dim"
        table.add_row(
            e.url,
            checked,
            changed,
            f"[{change_style}]{e.change_count}[/]",
            f"[dim]{hash_str}[/]",
        )

    console.print(table)


@app.command()
def history(
    url: Annotated[str, typer.Argument(help="URL to show history for")],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Number of changes to show")] = 10,
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
    show_diff: Annotated[bool, typer.Option("--diff/--no-diff", help="Show diffs inline")] = False,
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            help="Only show changes after this date (ISO 8601, e.g. 2026-01-01 or 2026-03-01T09:00Z)",
        ),
    ] = None,
    output_json: Annotated[
        bool, typer.Option("--json", help="Output as JSON (agent-friendly)")
    ] = False,
) -> None:
    """Show change history for a URL."""
    records: list[ChangeRecord] = get_change_history(url, db_path=db, limit=limit)  # type: ignore[assignment]

    # Apply --since filter
    if since is not None:
        try:
            since_dt = _parse_since(since)
            records = [r for r in records if r.detected_at >= since_dt]
        except ValueError as exc:
            err_console.print(f"[red]Invalid --since value:[/] {exc}")
            raise typer.Exit(1) from exc

    if output_json:
        data = [_change_to_dict(r) for r in records]
        console.print_json(_json.dumps(data))
        return

    if not records:
        console.print(f"[dim]No changes recorded for {url}[/]")
        return

    for r in records:
        console.print(
            f"[yellow]{r.detected_at.strftime('%Y-%m-%d %H:%M UTC')}[/]  "
            f"{r.old_hash[:12]}… → {r.new_hash[:12]}…"
        )
        if show_diff and r.diff_text:
            _print_diff(r.diff_text)
            console.print()


@app.command()
def daemon(
    interval: Annotated[
        float,
        typer.Option("--interval", "-i", help="Seconds between polling cycles (default: 3600)"),
    ] = 3600.0,
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
    notify: Annotated[
        str | None,
        typer.Option(
            "--notify",
            envvar=_NOTIFY_ENV,
            help="Webhook URL to POST to on change (env: TOS_WATCHER_NOTIFY_URL)",
        ),
    ] = None,
    notify_slack: Annotated[
        bool, typer.Option("--notify-slack", help="Format webhook payload as Slack Block Kit")
    ] = False,
    notify_always: Annotated[
        bool,
        typer.Option(
            "--notify-always",
            help="Fire webhook every cycle, not just on change",
        ),
    ] = False,
    max_runs: Annotated[
        int,
        typer.Option(
            "--max-runs",
            help="Stop after N polling cycles (0 = run forever, default: 0)",
        ),
    ] = 0,
    json_log: Annotated[
        bool,
        typer.Option("--json", help="Log each cycle result as a JSON line (agent-friendly)"),
    ] = False,
) -> None:
    """Run continuous polling daemon. Checks all watched URLs every --interval seconds.

    Press Ctrl-C or send SIGTERM to stop cleanly.
    Exit code 0 on clean stop; 1 if any errors occurred across all runs.
    """
    import json as _json_mod

    if not json_log:
        console.print(
            f"[bold]tos-watcher daemon[/] — interval [cyan]{interval}s[/]"
            + (f", notify: {notify}" if notify else "")
            + (f", max-runs: {max_runs}" if max_runs > 0 else "")
        )
        console.print("[dim]Press Ctrl-C to stop.[/]")

    def _on_run(record: RunRecord) -> None:
        r = record.result
        ts = record.started_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        changed_count = len(r.changed)
        error_count = len(r.errors)

        if json_log:
            line = {
                "run": record.run_number,
                "started_at": record.started_at.isoformat(),
                "finished_at": record.finished_at.isoformat(),
                "total": r.total,
                "changed": changed_count,
                "errors": error_count,
                "unchanged": r.unchanged,
                "urls_changed": [x.url for x in r.changed],
                "urls_errored": [x.url for x in r.errors],
                "notify_error": record.notify_error,
            }
            console.print(_json_mod.dumps(line))
        else:
            if changed_count == 0 and error_count == 0:
                console.print(
                    f"[dim][run {record.run_number}] {ts} — {r.total} checked, no changes[/]"
                )
            else:
                msg = f"[run {record.run_number}] {ts} — "
                if changed_count:
                    msg += f"[yellow]{changed_count} changed[/] "
                if error_count:
                    msg += f"[red]{error_count} errors[/] "
                msg += f"({r.unchanged} unchanged)"
                console.print(msg)
                for x in r.changed:
                    console.print(f"  [yellow]⚠ CHANGED:[/] {x.url}")
                for x in r.errors:
                    err_console.print(f"  [red]✗ ERROR:[/] {x.url} — {x.error}")
            if record.notify_error:
                err_console.print(f"  [yellow]Notify failed:[/] {record.notify_error}")

    def _on_stop(stats: DaemonStats) -> None:
        if not json_log:
            console.print(
                f"\n[bold]Daemon stopped.[/] "
                f"{stats.total_runs} runs, "
                f"{stats.total_changed} changes detected, "
                f"{stats.total_errors} errors."
            )

    cfg = DaemonConfig(
        interval=interval,
        db_path=db,
        notify_url=notify,
        notify_slack=notify_slack,
        notify_always=notify_always,
        max_runs=max_runs,
    )

    stats = run_daemon(cfg, on_run=_on_run, on_stop=_on_stop)

    if stats.total_errors > 0:
        raise typer.Exit(1)


@app.command(name="remove")
def remove(
    url: Annotated[str, typer.Argument(help="URL to remove from watchlist")],
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
) -> None:
    """Remove a URL from the watchlist."""
    removed = remove_url(url, db_path=db)
    if removed:
        console.print(f"[green]✓[/] Removed [bold]{url}[/]")
    else:
        err_console.print(f"[yellow]Not found:[/] {url}")
        raise typer.Exit(1)


# ── helpers ──────────────────────────────────────────────────────────────────


def _print_diff(diff_text: str) -> None:
    """Print a diff with color coding."""
    for line in diff_text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            console.print(f"[bold]{line}[/]")
        elif line.startswith("+"):
            console.print(f"[green]{line}[/]")
        elif line.startswith("-"):
            console.print(f"[red]{line}[/]")
        elif line.startswith("@@"):
            console.print(f"[cyan]{line}[/]")
        else:
            console.print(f"[dim]{line}[/]")


def _parse_since(value: str) -> datetime:
    """Parse an ISO 8601 date/datetime string into a timezone-aware datetime."""
    # Try full datetime first, then date-only
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value, fmt)
            return dt.replace(tzinfo=UTC)
        except ValueError:
            continue
    # Let fromisoformat handle the rest (Python 3.11+)
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _result_to_dict(r: CheckResult) -> dict[str, object]:
    return {
        "url": r.url,
        "changed": r.changed,
        "first_seen": r.first_seen,
        "new_hash": r.new_hash,
        "old_hash": r.old_hash,
        "error": r.error,
        "has_diff": r.diff is not None,
    }


def _entry_to_dict(e: WatchEntry) -> dict[str, object]:
    return {
        "url": e.url,
        "last_hash": e.last_hash,
        "last_checked": e.last_checked.isoformat() if e.last_checked else None,
        "last_changed": e.last_changed.isoformat() if e.last_changed else None,
        "change_count": e.change_count,
    }


def _change_to_dict(r: ChangeRecord) -> dict[str, object]:
    return {
        "url": r.url,
        "detected_at": r.detected_at.isoformat(),
        "old_hash": r.old_hash,
        "new_hash": r.new_hash,
        "diff_text": r.diff_text,
    }


def _print_result_json(r: CheckResult) -> None:
    console.print_json(_json.dumps(_result_to_dict(r)))


def _fire_notify(webhook_url: str, result: CheckResult, *, slack: bool = False) -> None:
    """Fire a webhook for a single changed result. Prints warning on failure (non-fatal)."""
    try:
        notify_change(webhook_url, result, slack=slack)
        console.print(f"[dim]↗  Notified: {webhook_url}[/]")
    except NotifyError as exc:
        err_console.print(f"[yellow]Notify failed:[/] {exc}")


def _fire_notify_all(
    webhook_url: str,
    summary: CheckAllResult,
    *,
    slack: bool = False,
    only_on_change: bool = True,
) -> None:
    """Fire a webhook for a check-all summary. Prints warning on failure (non-fatal)."""
    try:
        notify_check_all(webhook_url, summary, slack=slack, only_on_change=only_on_change)
        if summary.changed or summary.errors or not only_on_change:
            console.print(f"[dim]↗  Notified: {webhook_url}[/]")
    except NotifyError as exc:
        err_console.print(f"[yellow]Notify failed:[/] {exc}")


if __name__ == "__main__":
    app()
