from contextlib import closing
import sqlite3
import time
from types import SimpleNamespace

from local_ai_hub.retrieval_observability import (
    BackendTimings, emit_detail, retained_retrieval_summary, rollup_retrieval_batch,
)


def test_daily_rollups_backfill_and_do_not_double_count(tmp_path):
    path = tmp_path / "telemetry.sqlite3"
    old = {"created_at": time.time() - 86400, "name": "retrieval_fallback",
           "metrics_json": '{"kind":"semantic_to_lexical","reason":"deadline_exceeded"}'}
    new = {"created_at": time.time(), "name": "retrieval_detail",
           "metrics_json": '{"backend":"request","state":"used","reason":"empty","cache":"miss","duration_ms":12,"evidence_count":0}'}
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE snapshots(created_at REAL, name TEXT, metrics_json TEXT)")
        con.execute("INSERT INTO snapshots VALUES (:created_at,:name,:metrics_json)", old)
        rollup_retrieval_batch(con, [new])
        con.execute("INSERT INTO snapshots VALUES (:created_at,:name,:metrics_json)", new)
        rollup_retrieval_batch(con, [new])
    summary = retained_retrieval_summary(SimpleNamespace(path=path), 7)
    assert summary["total"] == 1
    assert summary["details"][0]["count"] == 2
    assert summary["details"][0]["mean_latency_ms"] == 12
    assert summary["details"][0]["mean_evidence"] == 0


def test_backend_timing_and_telemetry_failure_do_not_change_results():
    timings = BackendTimings()
    assert timings.call("rag", lambda: 42) == 42
    assert timings.snapshot()["rag"] >= 0
    emit_detail(SimpleNamespace(record_snapshot=lambda *args: 1 / 0), "rag", "failed", "error")


def test_real_telemetry_writer_and_reset(tmp_path):
    from local_ai_hub.telemetry import TelemetryStore
    from local_ai_hub.retrieval_fallback_metrics import record_retrieval_fallback
    store = TelemetryStore(tmp_path)
    try:
        record_retrieval_fallback(store, "adaptive_to_deterministic", "adaptive_deadline_empty")
        emit_detail(store, "request", "used", duration_ms=25, evidence_count=0, cache="miss")
        assert store.flush()
        summary = retained_retrieval_summary(store, 7)
        assert summary["total"] == 1
        assert summary["details"][0]["mean_latency_ms"] == 25
        assert store.reset()
        assert retained_retrieval_summary(store, 7)["total"] == 0
    finally:
        store.close()

