import json
from contextlib import closing
import sqlite3
import time
from types import SimpleNamespace

from local_ai_hub.retrieval_fallback_metrics import record_retrieval_fallback, retrieval_fallback_summary
from local_ai_hub.search_modes import run_rag_search_with_fallback


def test_fallback_events_are_counted_by_day_and_reason(tmp_path):
    path = tmp_path / "telemetry.sqlite3"
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE snapshots (created_at REAL, name TEXT, metrics_json TEXT)")
        def snapshot(name, metrics):
            con.execute("INSERT INTO snapshots VALUES (?, ?, ?)", (time.time(), name, json.dumps(metrics, separators=(",", ":"))))
        telemetry = SimpleNamespace(path=path, record_snapshot=snapshot)
        record_retrieval_fallback(telemetry, "adaptive_to_deterministic", "adaptive_deadline_empty")
        record_retrieval_fallback(telemetry, "adaptive_to_deterministic", "adaptive_deadline_empty")
        record_retrieval_fallback(telemetry, "semantic_to_lexical", "private text")
        con.commit()
    result = retrieval_fallback_summary(telemetry, 7)
    assert result["available"] and result["total"] == 3
    counts = {(row["kind"], row["reason"]): row["count"] for row in result["daily"]}
    assert counts == {("adaptive_to_deterministic", "adaptive_deadline_empty"): 2,
                      ("semantic_to_lexical", "other"): 1}


def test_only_actual_lexical_fallback_is_recorded():
    events = []
    telemetry = SimpleNamespace(record_snapshot=lambda name, metrics: events.append((name, metrics)))
    responses = iter([{"fallback": "deadline_exceeded", "success": False, "degraded": True},
                      {"success": True, "results": [{"path": "a.py"}]}])
    result = run_rag_search_with_fallback(lambda *args, **kwargs: next(responses), "query", {},
                                          time.perf_counter() + 10, telemetry=telemetry)
    assert result["semantic_fallback_used"]
    fallback_events = [event for event in events if event[0] == "retrieval_fallback"]
    assert len(fallback_events) == 1
    assert fallback_events[0][1]["kind"] == "semantic_to_lexical"
    assert fallback_events[0][1]["reason"] == "deadline_exceeded"
    assert fallback_events[0][1]["trace_id"] == result["retrieval_trace_id"]


def test_empty_lexical_attempt_retains_semantic_trace_without_counting_fallback():
    events = []
    telemetry = SimpleNamespace(record_snapshot=lambda name, metrics: events.append((name, metrics)))
    semantic = {"success": True, "fallback": "deadline_exceeded", "results": [{"path": "a.py"}]}
    responses = iter([semantic, {"success": True, "results": []}])
    result = run_rag_search_with_fallback(lambda *args, **kwargs: next(responses), "query", {},
                                          time.perf_counter() + 10, telemetry=telemetry)
    assert result["results"] == semantic["results"]
    assert result["retrieval_trace_id"]
    assert "semantic_fallback_used" not in result
    assert not any(name == "retrieval_fallback" for name, _ in events)
    details = [metrics for name, metrics in events if name == "retrieval_detail"]
    assert {item["backend"] for item in details} == {"rag", "lexical"}
    assert all(item["trace_id"] == result["retrieval_trace_id"] for item in details)


def test_missing_telemetry_is_unavailable(tmp_path):
    assert not retrieval_fallback_summary(SimpleNamespace(path=tmp_path / "missing"), 1)["available"]
