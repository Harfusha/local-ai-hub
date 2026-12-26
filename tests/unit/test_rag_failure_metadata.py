from local_ai_hub.search_modes import rag_failure_metadata


def test_failure_metadata_excludes_query_results_and_free_text():
    result = {"success": False, "error_code": "deadline_exceeded", "timed_out": True,
              "component_status": {"stopped_at": "embedding", "query": "private"},
              "fallback": "private text with spaces", "error": "private",
              "results": [{"text": "private"}]}
    assert rag_failure_metadata(result) == {
        "error_code": "deadline_exceeded", "stopped_at": "embedding", "fallback": "unknown",
        "outcome_unknown": False, "timed_out": True,
    }


def test_success_does_not_log_failure():
    assert rag_failure_metadata({"success": True}) is None
    assert rag_failure_metadata(None) is None
