from local_ai_hub.mcp_task_context import _quality_check_semantic_result
from local_ai_hub import semantic_quality
from local_ai_hub.semantic_quality import optional_advisory_assessment


def test_optional_assessment_failure_preserves_successful_model_output(monkeypatch):
    def failed(*args, **kwargs):
        raise RuntimeError("quality annotation unavailable")

    monkeypatch.setattr(semantic_quality, "assess_review_consistency", failed)
    result = _quality_check_semantic_result(
        {"success": True, "text": "answer"}, task="review", context="source", review_source="source",
    )
    assert result["success"] is True and result["text"] == "answer"
    assert result["semantic_quality"]["usable"] is False
    assert result["semantic_quality"]["reason"] == "assessment_unavailable"


def test_assessment_error_is_reported_without_claiming_quality():
    def failed():
        raise ValueError("bad evidence")

    quality = optional_advisory_assessment(failed)
    assert quality["reason"] == "assessment_unavailable"
    assert quality["semantic_truth_verified"] is False
