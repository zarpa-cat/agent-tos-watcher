"""Daemon mode: continuous polling loop for ToS change detection."""

from __future__ import annotations

import signal
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .checker import CheckAllResult, check_all
from .notifier import NotifyError, notify_check_all


@dataclass
class DaemonConfig:
    """Configuration for the polling daemon."""

    interval: float = 3600.0  # seconds between checks
    db_path: Path | None = None
    notify_url: str | None = None
    notify_slack: bool = False
    notify_always: bool = False
    max_runs: int = 0  # 0 = infinite
    fetch_timeout: float = 30.0


@dataclass
class RunRecord:
    """Result of a single daemon polling cycle."""

    run_number: int
    started_at: datetime
    finished_at: datetime
    result: CheckAllResult
    notify_error: str | None = None


@dataclass
class DaemonStats:
    """Cumulative stats across all daemon runs."""

    total_runs: int = 0
    total_changed: int = 0
    total_errors: int = 0
    history: list[RunRecord] = field(default_factory=list)


# Type alias for the sleep function (injectable for tests)
SleepFn = Callable[[float], None]


class DaemonStopSignal(Exception):
    """Raised when SIGINT/SIGTERM is received to cleanly exit the run loop."""


def _install_signal_handlers(stop_fn: Callable[[], None]) -> None:
    """Install SIGINT/SIGTERM handlers that call stop_fn."""

    def _handler(signum: int, frame: object) -> None:
        stop_fn()

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)


def run_daemon(
    config: DaemonConfig,
    *,
    sleep_fn: SleepFn = time.sleep,
    on_run: Callable[[RunRecord], None] | None = None,
    on_stop: Callable[[DaemonStats], None] | None = None,
    install_signals: bool = True,
) -> DaemonStats:
    """Run the polling daemon.

    Args:
        config: Daemon configuration.
        sleep_fn: Function used to sleep (injectable for tests).
        on_run: Optional callback fired after each polling cycle.
        on_stop: Optional callback fired when daemon exits cleanly.
        install_signals: Whether to install SIGINT/SIGTERM handlers.

    Returns:
        Cumulative stats from all runs.
    """
    stats = DaemonStats()
    stopped = False

    def _stop() -> None:
        nonlocal stopped
        stopped = True

    if install_signals:
        _install_signal_handlers(_stop)

    run_number = 0
    while True:
        if stopped:
            break
        if config.max_runs > 0 and run_number >= config.max_runs:
            break

        run_number += 1
        started_at = datetime.now(UTC)

        result = check_all(db_path=config.db_path, timeout=config.fetch_timeout)

        finished_at = datetime.now(UTC)
        notify_err: str | None = None

        # Fire webhook if configured
        if config.notify_url:
            try:
                notify_check_all(
                    config.notify_url,
                    result,
                    slack=config.notify_slack,
                    only_on_change=not config.notify_always,
                )
            except NotifyError as exc:
                notify_err = str(exc)

        record = RunRecord(
            run_number=run_number,
            started_at=started_at,
            finished_at=finished_at,
            result=result,
            notify_error=notify_err,
        )
        stats.total_runs += 1
        stats.total_changed += len(result.changed)
        stats.total_errors += len(result.errors)
        stats.history.append(record)

        if on_run:
            on_run(record)

        # Sleep unless we're done
        if stopped:
            break
        if config.max_runs > 0 and run_number >= config.max_runs:
            break

        sleep_fn(config.interval)

        # Check stopped flag again after waking (signal may have arrived during sleep)
        if stopped:
            break

    if on_stop:
        on_stop(stats)

    return stats
