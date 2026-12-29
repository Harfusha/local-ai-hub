import time
from pathlib import Path

from local_ai_hub.telemetry import TelemetryStore


def _store_without_writer(tmp_path: Path) -> TelemetryStore:
    store = TelemetryStore(tmp_path / "telemetry", enabled=False, queue_size=100)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store._init_db_with_recovery()
    store.enabled = True
    return store


def test_overflow_is_rejected_without_counting_as_accepted(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    for index in range(100):
        assert store._enqueue("test", {"index": index}) is True
    assert store._enqueue("test", {"index": 100}) is False

    writer = store._writer_snapshot()

    assert writer["attempted"] == 101
    assert writer["accepted"] == writer["queued"] == 100
    assert writer["rejected_overflow"] == 1
    assert writer["lost_after_acceptance"] == 0
    assert writer["pending"] == 100
    assert writer["accounting_balanced"] is True
    assert writer["scope"] == "current_process"


def test_writer_abandonment_is_separate_from_enqueue_rejection(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    for index in range(3):
        assert store._enqueue("test", {"index": index}) is True

    store._queue.get_nowait()
    store._queue.get_nowait()
    store._record_writer_abandonment(2)
    writer = store._writer_snapshot()

    assert writer["accepted"] == 3
    assert writer["processed"] == 2
    assert writer["lost_after_acceptance"] == writer["dropped"] == 2
    assert writer["pending"] == 1
    assert writer["rejected_overflow"] == 0
    assert writer["writer_errors_unit"].startswith("caught writer exception attempts")
    assert writer["accounting_balanced"] is True


def test_zero_attempts_have_null_rates_and_unobserved_activity(tmp_path: Path) -> None:
    writer = _store_without_writer(tmp_path)._writer_snapshot()

    assert writer["attempted"] == 0
    assert writer["activity_observed"] is False
    assert writer["accepted_rate"] is None
    assert writer["overflow_rejection_rate"] is None
    assert writer["post_acceptance_loss_rate"] is None
    assert writer["interval_seconds"] >= 0
    assert writer["process_started_at"] <= writer["snapshot_end_at"]
    detail = _store_without_writer(tmp_path / "detail")._detail_status(
        truncated=False, flush_complete=True, writer=writer
    )
    assert detail["status"] == "incomplete"
    assert "writer_activity_unobserved" in detail["omitted_sections"]


def test_unbalanced_writer_counters_make_detail_incomplete(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    writer = {
        "activity_observed": True,
        "accounting_balanced": False,
    }

    detail = store._detail_status(truncated=False, flush_complete=True, writer=writer)

    assert detail["status"] == "incomplete"
    assert "writer_accounting_unbalanced" in detail["omitted_sections"]


def test_cached_summary_refreshes_writer_and_marks_new_rejection_incomplete(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    with store._stats_lock:
        store._stats.update(attempted=1, accepted=1, queued=1, processed=1, written=1)
    previous = store._writer_snapshot()
    data = {
        "detail": store._detail_status(truncated=False, flush_complete=True, writer=previous),
        "decision_grade": {"detail": {}},
    }
    for index in range(100):
        store._queue.put_nowait(("test", {"index": index}))
    assert store._enqueue("test", {"overflow": True}) is False

    refreshed = store._refresh_cached_writer_status(data, previous)

    assert refreshed["writer"]["rejected_overflow"] == 1
    assert refreshed["summary_cache_stale"] is True
    assert refreshed["detail"]["status"] == "incomplete"
    assert "cached_summary_data" in refreshed["detail"]["omitted_sections"]
    assert refreshed["decision_grade"]["detail"] == refreshed["detail"]


def test_cached_staleness_persists_when_writer_counters_stop_changing(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    empty_snapshot = store._writer_snapshot()
    with store._stats_lock:
        store._stats.update(attempted=1, accepted=1, queued=1, processed=1, written=1)
    stale = store._refresh_cached_writer_status(
        {"detail": {"truncated": False}}, empty_snapshot
    )

    refreshed_again = store._refresh_cached_writer_status(
        stale, stale["writer"]
    )

    assert refreshed_again["summary_cache_stale"] is True
    assert refreshed_again["detail"]["status"] == "incomplete"
    assert "cached_summary_data" in refreshed_again["detail"]["omitted_sections"]


def test_report_preserves_stale_cached_summary_detail(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    with store._stats_lock:
        store._stats.update(attempted=1, accepted=1, queued=1, processed=1, written=1)
    writer = store._writer_snapshot()
    stale_summary = {
        "writer": writer,
        "summary_cache_stale": True,
        "detail": {"truncated": False, "incomplete": True,
                   "omitted_sections": ["cached_summary_data"]},
        "decision_grade": {"detail": {"omitted_sections": ["cached_summary_data"]}},
    }
    store.summary = lambda days, *, scope, _flush: stale_summary  # type: ignore[method-assign]

    report = store.report(_flush=False)

    assert report["summary_cache_stale"] is True
    assert report["detail"]["status"] == "incomplete"
    assert "cached_summary_data" in report["detail"]["omitted_sections"]


def test_event_report_and_realtime_cache_hits_refresh_writer_status(tmp_path: Path) -> None:
    store = _store_without_writer(tmp_path)
    with store._stats_lock:
        store._stats.update(attempted=1, accepted=1, queued=1, processed=1, written=1)
    previous = store._writer_snapshot()
    summary = {
        "writer": previous,
        "detail": store._detail_status(truncated=False, flush_complete=True, writer=previous),
        "decision_grade": {"detail": {}},
        "scope": "window",
    }
    key = (30, "window")
    store._event_report_cache[key] = {"summary": summary}
    store._event_report_cache_at[key] = time.monotonic()
    for index in range(100):
        store._queue.put_nowait(("test", {"index": index}))
    assert store._enqueue("test", {"overflow": True}) is False

    report = store.cached_event_report(30, scope="window")
    live = store.realtime_summary(scope="window")

    assert report["summary"]["summary_cache_stale"] is True
    assert report["summary"]["detail"]["status"] == "incomplete"
    assert live["summary_cache_stale"] is True
    assert live["detail"]["status"] == "incomplete"


def test_reset_preserves_state_when_writer_cannot_drain(tmp_path: Path, monkeypatch) -> None:
    store = _store_without_writer(tmp_path)
    assert store._enqueue("test", {"index": 1}) is True
    before = dict(store._stats)
    monkeypatch.setattr(store, "flush", lambda timeout: False)

    assert store.reset() is False
    assert store._stats == before
    assert store._queue.qsize() == 1


def test_writer_recovers_after_transient_sqlite_busy_error(tmp_path: Path) -> None:
    import sqlite3

    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    original_flush_batch = store._flush_batch
    flush_attempts = 0

    def fail_once_then_flush(batch) -> None:
        nonlocal flush_attempts
        flush_attempts += 1
        if flush_attempts == 1:
            raise sqlite3.OperationalError("database is locked")
        original_flush_batch(batch)

    store._flush_batch = fail_once_then_flush
    try:
        store.record(event_type="inference", action="test", success=True)

        assert store.flush(timeout=2.0) is True

        writer = store._writer_snapshot()
        assert flush_attempts >= 2
        assert writer["writer_errors"] == 1
        assert writer["accepted"] == 1
        assert writer["written"] == 1
        assert writer["lost_after_acceptance"] == 0
        assert writer["accounting_balanced"] is True

        connection = sqlite3.connect(store.path)
        try:
            stored_rows = connection.execute(
                "SELECT event_type, action, success FROM events"
            ).fetchall()
        finally:
            connection.close()
        assert stored_rows == [("inference", "test", 1)]
    finally:
        store.close()
