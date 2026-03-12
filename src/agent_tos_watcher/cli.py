"""CLI entry point for agent-tos-watcher."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from .checker import (
    add_watch,
    check_url,
    get_change_history,
    list_all,
    remove_url,
)
from .db import WatchEntry

app = typer.Typer(
    name="tos-watcher",
    help="Monitor ToS/policy pages for changes. Built for agents.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
console = Console()
err_console = Console(stderr=True)


def _db_option() -> typer.Option:
    return typer.Option(
        None, "--db", help="Path to SQLite state DB (default: ~/.tos-watcher/db.sqlite)"
    )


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
                f"[green]✓[/] Watching [bold]{url}[/] — baseline captured (hash: {result.new_hash[:12]}…)"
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
) -> None:
    """Check a single URL for changes right now."""
    result = check_url(url, db_path=db)

    if result.error:
        err_console.print(f"[red]Error:[/] {result.error}")
        raise typer.Exit(1)

    if result.first_seen:
        console.print(f"[blue]ℹ[/] First check — baseline captured for [bold]{url}[/]")
        console.print(f"  Hash: {result.new_hash[:12]}…")
    elif result.changed:
        console.print(f"[yellow]⚠  CHANGED:[/] [bold]{url}[/]")
        console.print(
            f"  Old: {result.old_hash[:12] if result.old_hash else 'none'}…  →  New: {result.new_hash[:12]}…"
        )
        if show_diff and result.diff:
            console.print("\n[dim]--- diff ---[/dim]")
            _print_diff(result.diff)
        raise typer.Exit(2)  # exit code 2 = changed (useful for scripting)
    else:
        console.print(f"[green]✓ No change:[/] [bold]{url}[/]  ({result.new_hash[:12]}…)")


@app.command()
def status(
    db: Annotated[Path | None, typer.Option("--db", help="Path to state DB")] = None,
) -> None:
    """Show all watched URLs and their current state."""
    entries: list[WatchEntry] = list_all(db_path=db)  # type: ignore[assignment]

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
) -> None:
    """Show change history for a URL."""
    records = get_change_history(url, db_path=db, limit=limit)

    if not records:
        console.print(f"[dim]No changes recorded for {url}[/]")
        return

    from .db import ChangeRecord

    for r in records:
        rec: ChangeRecord = r  # type: ignore[assignment]
        console.print(
            f"[yellow]{rec.detected_at.strftime('%Y-%m-%d %H:%M UTC')}[/]  "
            f"{rec.old_hash[:12]}… → {rec.new_hash[:12]}…"
        )
        if show_diff and rec.diff_text:
            _print_diff(rec.diff_text)
            console.print()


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


if __name__ == "__main__":
    app()
