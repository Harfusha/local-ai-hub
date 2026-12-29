import threading
import time

import pytest

from test_http_post_repository_analysis_baseline import _post, public_http_hub

from local_ai_hub.search_modes import run_rag_search_with_fallback


def execution(computations, retries):
    return {"scope": "uncached_retrieval", "computations": computations,
            "retry_count": retries, "retry_count_measured": True}


@pytest.mark.parametrize("lexical_hits", [False, True])
@pytest.mark.parametrize("missing", [None, "semantic", "lexical"])
def test_fallback_aggregates_only_complete_execution_evidence(lexical_hits, missing):
    def search(_query, **options):
        lexical = options.get("lexical_only", False)
        kind = "lexical" if lexical else "semantic"
        result = {"success": True, "results": ([{"path": "lexical.py"}] if lexical_hits else [])
                  if lexical else [{"path": "semantic.py"}]}
        result["fallback_used"] = False
        if not lexical:
            result.update(degraded=True, fallback="embedding_backend")
        if missing != kind:
            result["retrieval_execution"] = execution(1, 0) if lexical else execution(2, 1)
        return result

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 5)
    assert result["results"][0]["path"] == ("lexical.py" if lexical_hits else "semantic.py")
    assert result["fallback_used"] is lexical_hits
    assert result.get("semantic_fallback_used", False) is lexical_hits
    if missing:
        assert "retrieval_execution" not in result
    else:
        assert result["retrieval_execution"] == execution(3, 1)


def test_http_rag_records_gpu_fallback_without_retry(public_http_hub, monkeypatch):
    base_url, app, root = public_http_hub
    calls = []
    events = []
    delivered = threading.Event()

    def record_http(**event):
        if event["action"] == "/api/rag/search":
            events.append(event)
            delivered.set()

    def search(query, **options):
        lexical = options.get("lexical_only", False)
        calls.append(lexical)
        result = {"success": True, "fallback_used": False, "retrieval_execution": execution(1, 0)}
        if lexical:
            return dict(result, results=[{"path": "example.py", "text": "example"}])
        return dict(result, results=[], degraded=True, fallback="embedding_backend",
                    reason="gpu_reserved", embedding_error_code="gpu_reserved", embedding_retryable=True)

    monkeypatch.setattr(app.services, "_touch_project", lambda *args: None)
    monkeypatch.setattr(app.rag, "search", search)
    monkeypatch.setattr(app.telemetry, "record_http", record_http)
    status, result = _post(base_url, "/api/rag/search", {
        "root": str(root), "workspace": app.rag.workspace_id(str(root)), "query": "example",
    })
    assert status == 200 and result["success"]
    assert calls == [False, True]
    assert result["semantic_fallback_reason"] == "gpu_reserved"
    assert result["semantic_fallback_used"] is result["fallback_used"] is True
    assert result["retrieval_execution"] == execution(2, 0)
    assert delivered.wait(2)
    recorded, = events
    assert recorded["fallback_used"] is recorded["degraded"] is True
    assert recorded["retry_count"] == 0
