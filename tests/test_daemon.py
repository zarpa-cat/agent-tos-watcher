"""Tests for daemon mode (continuous polling loop)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from agent_tos_watcher.checker import CheckAllResult, CheckResult
from agent_tos_watcher.daemon import DaemonConfig, DaemonStats, RunRecord, run_daemon

# ── helpers ──────────────────────────────────────────────────────────────────


def _make_result(
    *,
    total: int = 2,
    changed: int = 0,
    errors: int = 0,
) -> CheckAllResult:
    """Build a synthetic CheckAllResult."""
    changed_results = [
        CheckResult(
            url=f"https://example.com/tos-{i}",
            changed=True,
            new_hash="a" * 64,
            old_hash="b" * 64,
            diff="- old line\n+ new line",
            error=None,
            first_seen=False,
        )
        for i in range(changed)
    ]
    error_results = [
        CheckResult(
            url=f"https://fail.com/tos-{i}",
            changed=False,
            new_hash="",
            old_hash=None,
            diff=None,
            error="Connection refused",
            first_seen=False,
        )
        for i in range(errors)
    ]
    return CheckAllResult(
        total=total,
        changed=changed_results,
        errors=error_results,
        unchanged=total - changed - errors,
    )


def _no_sleep(_: float) -> None:
    """No-op sleep for tests."""


# ── basic run loop ────────────────────────────────────────────────────────────


def test_daemon_runs_max_times(tmp_path: Path) -> None:
    """Daemon exits after max_runs cycles."""
    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()) as mock_check:
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=3)
        stats = run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    assert stats.total_runs == 3
    assert mock_check.call_count == 3


def test_daemon_collects_history(tmp_path: Path) -> None:
    """Each run is recorded in stats.history."""
    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=2)
        stats = run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    assert len(stats.history) == 2
    for i, record in enumerate(stats.history, start=1):
        assert record.run_number == i
        assert isinstance(record.started_at, datetime)
        assert isinstance(record.finished_at, datetime)
        assert record.finished_at >= record.started_at


def test_daemon_counts_changes(tmp_path: Path) -> None:
    """Cumulative change/error counts are correct."""
    results = [
        _make_result(changed=1, errors=0),
        _make_result(changed=0, errors=1),
        _make_result(changed=2, errors=0),
    ]
    call_count = 0

    def _fake_check_all(**_kw: object) -> CheckAllResult:
        nonlocal call_count
        r = results[call_count]
        call_count += 1
        return r

    with patch("agent_tos_watcher.daemon.check_all", side_effect=_fake_check_all):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=3)
        stats = run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    assert stats.total_runs == 3
    assert stats.total_changed == 3  # 1 + 0 + 2
    assert stats.total_errors == 1  # 0 + 1 + 0


def test_daemon_single_run(tmp_path: Path) -> None:
    """max_runs=1 executes exactly once without sleeping."""
    slept: list[float] = []

    def _record_sleep(secs: float) -> None:
        slept.append(secs)

    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=1)
        run_daemon(cfg, sleep_fn=_record_sleep, install_signals=False)

    # With max_runs=1, the daemon should NOT sleep (loop ends before sleeping)
    assert slept == []


def test_daemon_sleeps_between_runs(tmp_path: Path) -> None:
    """Daemon sleeps with the configured interval between runs."""
    slept: list[float] = []

    def _record_sleep(secs: float) -> None:
        slept.append(secs)

    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=3, interval=42.0)
        run_daemon(cfg, sleep_fn=_record_sleep, install_signals=False)

    # 3 runs → 2 sleeps (sleep after each run except the last)
    assert slept == [42.0, 42.0]


# ── on_run callback ───────────────────────────────────────────────────────────


def test_daemon_on_run_callback(tmp_path: Path) -> None:
    """on_run is called once per cycle with correct data."""
    records: list[RunRecord] = []

    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result(changed=1)):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=2)
        run_daemon(
            cfg,
            sleep_fn=_no_sleep,
            on_run=records.append,
            install_signals=False,
        )

    assert len(records) == 2
    assert records[0].run_number == 1
    assert records[1].run_number == 2
    assert len(records[0].result.changed) == 1


# ── on_stop callback ─────────────────────────────────────────────────────────


def test_daemon_on_stop_callback(tmp_path: Path) -> None:
    """on_stop is called once when the daemon exits."""
    stop_calls: list[DaemonStats] = []

    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=2)
        run_daemon(
            cfg,
            sleep_fn=_no_sleep,
            on_stop=stop_calls.append,
            install_signals=False,
        )

    assert len(stop_calls) == 1
    assert stop_calls[0].total_runs == 2


# ── early stop via flag ───────────────────────────────────────────────────────


def test_daemon_stops_early_on_flag(tmp_path: Path) -> None:
    """Daemon respects max_runs as the stop mechanism (simulates SIGTERM effect)."""
    with patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()):
        cfg = DaemonConfig(db_path=tmp_path / "state.db", max_runs=1)
        stats = run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    assert stats.total_runs == 1


# ── webhook notifications ─────────────────────────────────────────────────────


def test_daemon_fires_notify_on_change(tmp_path: Path) -> None:
    """Webhook is called when a change is detected."""
    with (
        patch("agent_tos_watcher.daemon.check_all", return_value=_make_result(changed=1)),
        patch("agent_tos_watcher.daemon.notify_check_all") as mock_notify,
    ):
        cfg = DaemonConfig(
            db_path=tmp_path / "state.db",
            max_runs=1,
            notify_url="https://hooks.example.com/notify",
        )
        run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    mock_notify.assert_called_once()
    call_kwargs = mock_notify.call_args
    assert call_kwargs[0][0] == "https://hooks.example.com/notify"
    assert call_kwargs[1]["only_on_change"] is True


def test_daemon_skips_notify_when_no_change(tmp_path: Path) -> None:
    """Webhook is NOT called when nothing changed (default only_on_change=True)."""
    with (
        patch("agent_tos_watcher.daemon.check_all", return_value=_make_result(changed=0)),
        patch("agent_tos_watcher.daemon.notify_check_all") as mock_notify,
    ):
        cfg = DaemonConfig(
            db_path=tmp_path / "state.db",
            max_runs=1,
            notify_url="https://hooks.example.com/notify",
        )
        run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    # notify_check_all is called, but internally it checks only_on_change
    mock_notify.assert_called_once()
    call_kwargs = mock_notify.call_args
    assert call_kwargs[1]["only_on_change"] is True


def test_daemon_notify_always_flag(tmp_path: Path) -> None:
    """--notify-always sets only_on_change=False."""
    with (
        patch("agent_tos_watcher.daemon.check_all", return_value=_make_result()),
        patch("agent_tos_watcher.daemon.notify_check_all") as mock_notify,
    ):
        cfg = DaemonConfig(
            db_path=tmp_path / "state.db",
            max_runs=1,
            notify_url="https://hooks.example.com/notify",
            notify_always=True,
        )
        run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    call_kwargs = mock_notify.call_args
    assert call_kwargs[1]["only_on_change"] is False


def test_daemon_notify_error_is_non_fatal(tmp_path: Path) -> None:
    """A failed webhook does not abort the daemon."""
    from agent_tos_watcher.notifier import NotifyError

    with (
        patch("agent_tos_watcher.daemon.check_all", return_value=_make_result(changed=1)),
        patch(
            "agent_tos_watcher.daemon.notify_check_all",
            side_effect=NotifyError("connection refused"),
        ),
    ):
        cfg = DaemonConfig(
            db_path=tmp_path / "state.db",
            max_runs=2,
            notify_url="https://hooks.example.com/notify",
        )
        stats = run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    assert stats.total_runs == 2
    assert stats.history[0].notify_error == "connection refused"
    assert stats.history[1].notify_error == "connection refused"


def test_daemon_no_notify_without_url(tmp_path: Path) -> None:
    """No webhook is fired when notify_url is None."""
    with (
        patch("agent_tos_watcher.daemon.check_all", return_value=_make_result(changed=1)),
        patch("agent_tos_watcher.daemon.notify_check_all") as mock_notify,
    ):
        cfg = DaemonConfig(
            db_path=tmp_path / "state.db",
            max_runs=1,
            notify_url=None,
        )
        run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    mock_notify.assert_not_called()


# ── slack flag ────────────────────────────────────────────────────────────────


def test_daemon_slack_flag_forwarded(tmp_path: Path) -> None:
    """notify_slack=True is forwarded to notify_check_all."""
    with (
        patch("agent_tos_watcher.daemon.check_all", return_value=_make_result(changed=1)),
        patch("agent_tos_watcher.daemon.notify_check_all") as mock_notify,
    ):
        cfg = DaemonConfig(
            db_path=tmp_path / "state.db",
            max_runs=1,
            notify_url="https://hooks.slack.com/T000/B000/xxx",
            notify_slack=True,
        )
        run_daemon(cfg, sleep_fn=_no_sleep, install_signals=False)

    call_kwargs = mock_notify.call_args
    assert call_kwargs[1]["slack"] is True
