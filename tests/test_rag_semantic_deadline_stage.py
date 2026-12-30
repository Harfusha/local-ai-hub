import time

import pytest

from local_ai_hub.search_modes import run_rag_search_with_fallback


@pytest.mark.parametrize("stage", ["embedding", "vector_scan", "result_assembly"])
def test_fallback_preserves_semantic_deadline_stage(stage):
    def search(_query, **options):
        if options.get("lexical_only"):
            return {"success": True, "results": [{"path": "watcher.py"}]}
        return {
            "success": False, "timed_out": True, "degraded": True,
            "fallback": "deadline_exceeded", "results": [],
            "component_status": {"stopped_at": stage},
        }

    result = run_rag_search_with_fallback(search, "watcher", {}, time.perf_counter() + 5)
    assert result["semantic_fallback"] == "deadline_exceeded"
    assert result["semantic_deadline_stage"] == stage
    assert result["results"] == [{"path": "watcher.py"}]


def test_fallback_omits_unknown_deadline_stage():
    def search(_query, **options):
        if options.get("lexical_only"):
            return {"success": True, "results": [{"path": "watcher.py"}]}
        return {
            "success": False, "timed_out": True, "degraded": True,
            "fallback": "deadline_exceeded", "results": [],
            "component_status": {"stopped_at": "unexpected"},
        }

    result = run_rag_search_with_fallback(search, "watcher", {}, time.perf_counter() + 5)
    assert "semantic_deadline_stage" not in result
