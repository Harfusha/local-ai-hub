from __future__ import annotations

import sqlite3
from contextlib import closing

from local_ai_hub.agent_diagnostics import project_aggregate_response
from local_ai_hub.json_utils import dumps as json_dumps
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.telemetry import _MAX_TELEMETRY_REPORT_BYTES


def test_error_report_counts_records_and_projects_request_overlap_without_ids(tmp_path) -> None:
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record_error("preprocess", "rag", TimeoutError("synthetic"), request_id="req_111111111111")
        store.record_error("preprocess", "rag", TimeoutError("synthetic"), request_id="req_111111111111")
        store.record_error("preprocess", "rag", TimeoutError("synthetic"), request_id="req_222222222222")
        store.record_error(
            "preprocess", "rag", RuntimeError("synthetic"), request_id="req_111111111111",
            error_type_override="QueueFullError",
        )
        # Sanitization trims trailing whitespace. This malformed ID collides
        # with a later canonical ID unless exactness is recorded before cleanup.
        store.record_error("preprocess", "rag", TimeoutError("synthetic"), request_id="req_333333333333 ")
        store.record_error(
            "preprocess", "rag", RuntimeError("synthetic"), request_id="req_333333333333",
            error_type_override="QueueFullError",
        )
        store.record_error("preprocess", "rag", TimeoutError("synthetic"))
        assert store.flush(10)

        report = store.report(days=30, scope="process", recent_errors=100)
        by_type = {row["error_type"]: row for row in report["error_fingerprints"]}
        timeout = by_type["TimeoutError"]
        queue_full = by_type["QueueFullError"]

        assert timeout["count"] == 5  # One row per record_error call, not per request or mirrored event.
        assert timeout["request_count"] == 2
        assert timeout["unattributed_events"] == 1
        assert timeout["unverified_request_id_events"] == 1
        assert timeout["first_seen"] <= timeout["last_seen"]
        assert queue_full["count"] == 2
        assert queue_full["request_count"] == 2
        assert queue_full["unattributed_events"] == 0
        assert queue_full["unverified_request_id_events"] == 0
        assert report["error_fingerprints_page"]["request_overlaps"] == [
            {"error_type_a": "QueueFullError", "error_type_b": "TimeoutError", "shared_requests": 1},
        ]
        assert all(
            request_id not in repr(report)
            for request_id in ("req_111111111111", "req_222222222222", "req_333333333333")
        )

        hidden = project_aggregate_response(report, enabled=False)
        assert "error_fingerprints" not in hidden
        assert "error_fingerprints_page" not in hidden

        first_page = store.report(days=30, scope="process", recent_errors=1, error_cursor="")
        first_page_info = first_page["error_fingerprints_page"]
        store.record_error("preprocess", "rag", TimeoutError("synthetic"), request_id="req_444444444444")
        store.record_error(
            "preprocess", "rag", RuntimeError("synthetic"), request_id="req_444444444444",
            error_type_override="QueueFullError",
        )
        assert store.flush(10)
        next_page = store.report(
            days=30, scope="process", recent_errors=1, error_cursor=first_page_info["next_cursor"],
        )
        assert next_page["error_fingerprints_page"]["request_overlaps"] == first_page_info["request_overlaps"]
        assert first_page_info["request_overlaps"] == [
            {"error_type_a": "QueueFullError", "error_type_b": "TimeoutError", "shared_requests": 1},
        ]
    finally:
        store.close()


def test_error_report_bounds_request_overlap_pairs(tmp_path) -> None:
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        for index in range(34):
            store.record_error(
                "preprocess", "rag", RuntimeError("synthetic"), request_id="req_555555555555",
                error_type_override=f"SyntheticError{index:02d}",
            )
        assert store.flush(10)

        report = store.report(days=30, scope="process", recent_errors=100)

        overlaps = report["error_fingerprints_page"]["request_overlaps"]
        assert len(overlaps) == 32
        assert all(row["shared_requests"] == 1 for row in overlaps)
        assert "req_555555555555" not in repr(report)
        assert len(json_dumps(report).encode("utf-8")) <= _MAX_TELEMETRY_REPORT_BYTES
    finally:
        store.close()


def test_prior_error_rows_migrate_as_unverified_request_ids(tmp_path) -> None:
    state_dir = tmp_path / "telemetry"
    store = TelemetryStore(state_dir, enabled=True)
    store.record_error("preprocess", "rag", TimeoutError("synthetic"), request_id="req_666666666666")
    assert store.flush(10)
    database = store.path
    store.close()

    with closing(sqlite3.connect(database)) as connection:
        connection.execute("DROP INDEX idx_errors_request_exact_created")
        connection.execute("ALTER TABLE errors DROP COLUMN request_id_exact")
        connection.commit()

    migrated = TelemetryStore(state_dir, enabled=True)
    try:
        with closing(sqlite3.connect(database)) as connection:
            old_row = connection.execute(
                "SELECT request_id,request_id_exact FROM errors"
            ).fetchone()
        assert old_row == ("req_666666666666", 0)
        report = migrated.report(days=30, scope="window", recent_errors=100)
        timeout = next(row for row in report["error_fingerprints"] if row["error_type"] == "TimeoutError")
        assert "req_666666666666" not in repr(report)
        assert timeout["request_count"] == 0
        assert timeout["unattributed_events"] == 0
        assert timeout["unverified_request_id_events"] == 1
        assert report["error_fingerprints_page"]["request_overlaps"] == []
    finally:
        migrated.close()


def test_event_request_id_exactness_rejects_sanitization_collisions() -> None:
    exact = TelemetryStore._clean_event({"event_type": "http", "request_id": "req_777777777777"})
    sanitized = TelemetryStore._clean_event({"event_type": "http", "request_id": "req_777777777777 "})

    assert exact["request_id"] == sanitized["request_id"] == "req_777777777777"
    assert exact["request_id_exact"] is True
    assert sanitized["request_id_exact"] is False
