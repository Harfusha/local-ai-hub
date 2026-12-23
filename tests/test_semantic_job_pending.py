import pytest

from local_ai_hub.mcp_task_context import _quality_check_semantic_result
from local_ai_hub.semantic_quality import semantic_job_pending
from local_ai_hub.services import ServiceDelegationMixin


@pytest.mark.parametrize("state", ["queued", "running", "cancelling"])
def test_pending_job_is_not_assessed_as_model_output(state, monkeypatch):
    import local_ai_hub.semantic_quality as quality

    monkeypatch.setattr(quality, "assess_review_consistency", lambda *a, **k: pytest.fail("premature review"))
    acknowledgement = {"success": True, "state": state, "job_id": "job-123"}
    result = _quality_check_semantic_result(acknowledgement, task="review", context="source", review_source="source")
    assert result["review_status"] == "pending"
    assert "semantic_quality" not in result and "quality_warning" not in result
    service = ServiceDelegationMixin()
    monkeypatch.setattr(service, "delegate", lambda payload: dict(acknowledgement))
    assert service.review({"code": "source"})["review_status"] == "pending"


def test_completed_or_malformed_results_are_not_pending():
    assert not semantic_job_pending({"success": True, "state": "completed", "job_id": "job-123"})
    assert not semantic_job_pending({"success": True, "state": "queued", "job_id": "job-123", "text": "result"})
    assert not semantic_job_pending({"success": True, "state": [], "job_id": "job-123"})
    assert not semantic_job_pending({"success": False, "state": "queued", "job_id": "job-123"})
