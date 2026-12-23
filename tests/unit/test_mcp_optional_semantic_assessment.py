from local_ai_hub.mcp_task_context import _quality_check_semantic_result


def test_plain_answer_does_not_run_generic_assessment(monkeypatch):
    from local_ai_hub import semantic_quality

    def unexpected(*_args, **_kwargs):
        raise AssertionError("generic assessment should not run")

    monkeypatch.setattr(semantic_quality, "assess_semantic_result", unexpected)
    answer = {"success": True, "text": "The implementation uses a lock."}
    result = _quality_check_semantic_result(
        answer, task="Explain locking", context="", changed_paths=["src/lock.py"],
    )
    assert result == answer
