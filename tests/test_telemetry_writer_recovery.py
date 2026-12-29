import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event

from local_ai_hub.telemetry import TelemetryStore


def test_busy_exhaustion_preserves_loss_and_resets_next_batch_retries(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    original_flush = store._flush_batch
    attempts = 0

    def flush_with_contention(batch) -> None:
        nonlocal attempts
        attempts += 1
        # Exhaust the initial attempt and ten retries, then lock the next batch once.
        if attempts <= 12:
            raise sqlite3.OperationalError("database is locked")
        original_flush(batch)

    store._flush_batch = flush_with_contention
    try:
        store.record(event_type="inference", action="lost", success=True)
        first = store.flush_status(timeout=10)
        assert first["drained"] and not first["timed_out"] and not first["durable"]
        assert first["accepted_target"] == first["processed"] == first["lost_after_acceptance"] == 1
        assert first["written"] == 0
        assert attempts == 11

        store.record(event_type="inference", action="recovered", success=True)
        second = store.flush_status(timeout=5)
        assert second["drained"] and not second["timed_out"] and not second["durable"]
        assert second["accepted_target"] == second["processed"] == 2
        assert second["written"] == second["lost_after_acceptance"] == 1

        writer = store._writer_snapshot()
        assert attempts == 13
        assert writer["writer_errors"] == 12
        assert writer["attempted"] == writer["accepted"] == 2
        assert writer["dropped"] == 1
        assert writer["pending"] == writer["rejected_overflow"] == 0
        assert writer["accounting_balanced"] is True
        with closing(sqlite3.connect(store.path)) as connection:
            assert connection.execute("SELECT action FROM events").fetchall() == [("recovered",)]
    finally:
        store.close()


def test_shutdown_timeout_reports_pending_until_sqlite_unlocks(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.05)
    entered = Event()
    original_flush = store._flush_batch

    def signal_flush(batch) -> None:
        entered.set()
        original_flush(batch)

    store._flush_batch = signal_flush
    try:
        with closing(sqlite3.connect(store.path)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            store.record(event_type="inference", action="pending", success=True)
            assert entered.wait(5)
            assert store.close() is False
            writer = store._writer_snapshot()
            assert writer["pending"] == 1
            assert writer["lost_after_acceptance"] == 0
            assert store.record(event_type="inference", action="late", success=True) is False
            blocker.rollback()

        assert store.flush(timeout=5)
        assert store.close() is True
        with closing(sqlite3.connect(store.path)) as connection:
            assert connection.execute("SELECT action FROM events").fetchall() == [("pending",)]
    finally:
        store.close()


def test_shutdown_keeps_arrivals_out_of_exhausted_batch(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.05)
    entered = Event()
    original_flush = store._flush_batch
    sizes = []

    def fail_first_batch(batch) -> None:
        sizes.append(len(batch))
        if len(sizes) == 1:
            entered.set()
            store._stop.wait(5)
        if len(sizes) <= 3:
            raise sqlite3.OperationalError("database is locked")
        original_flush(batch)

    store._flush_batch = fail_first_batch
    try:
        store.record(event_type="inference", action="lost", success=True)
        assert entered.wait(5)
        store.record(event_type="inference", action="saved", success=True)
        assert store.close() is False
        assert store.flush_status(timeout=5)["drained"]
        assert sizes == [1, 1, 1, 1]
        writer = store._writer_snapshot()
        assert writer["lost_after_acceptance"] == writer["written"] == 1
        assert writer["pending"] == 0
        assert writer["accounting_balanced"]
        assert store.close() is False
        with closing(sqlite3.connect(store.path)) as connection:
            assert connection.execute("SELECT action FROM events").fetchall() == [("saved",)]
    finally:
        store.close()
