from local_ai_hub.mcp_task_context import _quality_check_semantic_result


def test_reuses_backend_review_assessment(monkeypatch):
    from local_ai_hub import semantic_quality

    def unexpected(*args, **kwargs):
        raise AssertionError("review assessment repeated")

    monkeypatch.setattr(semantic_quality, "assess_review_consistency", unexpected)
    prior = {"usable": False, "reason": "invalid_citation"}
    result = _quality_check_semantic_result(
        {"success": True, "text": "review", "review_consistency": prior,
         "semantic_quality": prior},
        task="review", context="src/example.py",
        changed_paths=["src/example.py"], review_source="source",
    )
    assert result["review_consistency"] == prior
    assert result["semantic_quality"]["usable"] is False
    assert result["review_status"] == "requires_verification"


def test_assesses_review_when_backend_has_no_annotation(monkeypatch):
    from local_ai_hub import semantic_quality

    calls = []

    def assess(*args, **kwargs):
        calls.append(kwargs["source_diff"])
        return {"usable": True, "reason": "structure_consistent"}

    monkeypatch.setattr(semantic_quality, "assess_review_consistency", assess)
    result = _quality_check_semantic_result(
        {"success": True, "text": "review"},
        task="review", context="src/example.py",
        changed_paths=["src/example.py"], review_source="source",
    )
    assert calls == ["source"]
    assert result["review_consistency"]["usable"] is True
