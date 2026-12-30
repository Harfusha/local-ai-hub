import time

import pytest

from local_ai_hub.search_modes import run_rag_search_with_fallback


class SnapshotRecorder:
    def __init__(self):
        self.events = []

    def record_snapshot(self, name, metrics):
        self.events.append((name, metrics))


def test_deadline_fallback_trace_preserves_both_attempts_and_final_evidence():
    recorder = SnapshotRecorder()
    calls = []

    def search(query, **options):
        lexical = options.get("lexical_only", False)
        calls.append(lexical)
        if lexical:
            return {"success": True, "results": [{"path": "a.py"}, {"path": "b.py"}]}
        return {"success": False, "degraded": True, "fallback": "deadline_exceeded",
                "component_status": {"stopped_at": "vector_scan"}, "results": []}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 5,
                                          telemetry=recorder)
    assert calls == [False, True]
    assert result["success"] and result["degraded"] and result["fallback_used"]
    assert result["semantic_deadline_stage"] == "vector_scan"
    details = [metrics for name, metrics in recorder.events if name == "retrieval_detail"]
    assert [(event["backend"], event["state"], event["reason"], event["evidence_count"])
            for event in details] == [("rag", "timeout", "deadline", 0), ("lexical", "used", "none", 2)]
    assert all(event["trace_id"] == result["retrieval_trace_id"] for event in details)
    assert [event["sequence"] for event in details] == sorted(event["sequence"] for event in details)
    assert details[-1]["fallback_ms"] is not None


@pytest.mark.parametrize("fallback", ["embedding_backend", "embedding_route_unavailable"])
def test_non_deadline_failure_remains_error_in_trace(fallback):
    recorder = SnapshotRecorder()

    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": True, "results": []}
        return {"success": False, "degraded": True, "fallback": fallback, "results": []}

    run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 5, telemetry=recorder)
    details = [metrics for name, metrics in recorder.events if name == "retrieval_detail"]
    assert (details[0]["state"], details[0]["reason"]) == ("failed", "error")
    assert (details[-1]["state"], details[-1]["evidence_count"]) == ("used", 0)


def test_fallback_preserves_semantic_vector_timing():
    timing = {"sql_fetch_seconds": 0.125, "decode_score_seconds": 0.25, "rows_scanned": 42}

    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": True, "results": [{"path": "a.py"}]}
        return {"success": False, "degraded": True, "fallback": "deadline_exceeded",
                "component_status": {"stopped_at": "vector_scan"}, "results": [],
                "vector_scan_timing": timing}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 5)
    assert result["vector_scan_timing"] == timing
    assert result["semantic_deadline_stage"] == "vector_scan"


def test_mcp_search_preserves_bounded_scan_and_freshness_metadata(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_rag import local_ai_rag

    timing = {"sql_fetch_seconds": 0.125, "decode_score_seconds": 0.25, "rows_scanned": 42}
    freshness = {"workspace_state": "unknown", "verified_returned_paths": 1,
                 "unverified_returned_paths": 0}
    response = {"success": True, "results": [{"path": "a.py"}],
                "vector_scan_timing": timing, "source_freshness": freshness}
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(rag=True))
    monkeypatch.setattr(mcp_server, "_client_root", lambda root: root)
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=lambda *args, **kwargs: response))
    result = local_ai_rag("search", root=str(tmp_path), query="example")
    assert result["vector_scan_timing"] == timing
    assert result["source_freshness"] == freshness
