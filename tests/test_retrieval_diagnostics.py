from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from local_ai_hub.retrieval_observability import BackendTimings, emit_detail
from local_ai_hub.retrieval_quality_observation import record_reviewed_quality
from local_ai_hub.retrieval_trace import retrieval_operation, retrieval_trace_page
from local_ai_hub.retrieval_fallback_metrics import retrieval_fallback_summary
from local_ai_hub.telemetry import TelemetryStore


def test_trace_histograms_quality_and_reset(tmp_path):
    store = TelemetryStore(tmp_path)
    review = SimpleNamespace(get=lambda *args: {
        "status": "reviewed", "review": {"query": "q", "judgments": {"a": "relevant", "b": "nonrelevant"}},
    })
    try:
        @retrieval_operation
        def operation():
            emit_detail(store, "rag", "used", duration_ms=13, queue_ms=3)
            return {}

        result = operation()
        trace = result["retrieval_trace_id"]
        quality = record_reviewed_quality(store, review, None, "root", "candidate", "q",
                                          ["b", "a"], trace_id=trace, k=2)
        assert quality["recall_at_k"] == 1
        assert quality["precision_at_k"] == .5
        assert store.flush()
        summary = retrieval_fallback_summary(store, 7)
        p95 = {(r["backend"], r["metric"]): r for r in summary["latency_percentiles"]}
        assert p95["rag", "duration_ms"]["p95_upper_ms"] == 16
        assert p95["rag", "queue_ms"]["p99_upper_ms"] == 4
        assert summary["reviewed_quality"][0]["measured"] == 1
        page = retrieval_trace_page(store, trace)
        assert len(page["events"]) == 2
        assert page["events"][0]["metrics"]["sequence"] == 1
        assert store.reset()
        assert not retrieval_fallback_summary(store, 7)["latency_percentiles"]
    finally:
        store.close()


def test_unknown_review_is_not_scored():
    store = SimpleNamespace(get=lambda *args: {
        "status": "reviewed", "review": {"query": "q", "judgments": {"a": "unknown"}},
    })
    assert not record_reviewed_quality(None, store, None, "root", "id", "q", ["a"])["available"]
    assert not record_reviewed_quality(None, store, None, "root", "id", "different", ["a"])["available"]
    with pytest.raises(ValueError):
        retrieval_trace_page(None, "../invalid")


def test_queue_timing():
    timings = BackendTimings()
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert timings.submit(pool, "rag", lambda: 7).result() == 7
    assert timings.queue_snapshot()["rag"] >= 0
    assert timings.snapshot()["rag"] >= 0
