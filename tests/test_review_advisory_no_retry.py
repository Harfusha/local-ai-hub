from types import SimpleNamespace
from unittest.mock import Mock, patch

from local_ai_hub.services import ServiceDelegationMixin
from local_ai_hub.router import ModelRouter


def test_unverified_review_does_not_dispatch_another_model():
    service = ServiceDelegationMixin()
    service.router = SimpleNamespace(model_for_role=lambda role: "other-model")
    service.delegate = Mock(return_value={
        "success": True, "route": {"model": "first-model"},
        "result": {"verdict": "pass", "findings": []},
    })
    quality = {"usable": False, "reason": "invalid_citation"}
    with patch("local_ai_hub.semantic_quality.assess_review_consistency", return_value=quality):
        result = service.review({"code": "example.py\nprint(1)"})
    assert service.delegate.call_count == 1
    assert result["success"] is True
    assert result["review_status"] == "requires_verification"
    assert result["semantic_quality"]["usable"] is False


def test_speculative_draft_does_not_cascade_from_configuration_alone():
    service = ServiceDelegationMixin()
    service.config = {"models": {"fast_code": "fast", "draft_code": "draft"}}
    service.router = ModelRouter(service.config)
    service._generate = Mock(return_value={"success": True, "text": "x = 1", "model": "fast"})
    result = service.speculative_draft({"task": "Assign x", "root": ""})
    assert result["success"] is True
    assert service._generate.call_count == 1
    assert service._generate.call_args.args[0] == "fast"


def test_malformed_optional_review_keeps_generated_draft():
    service = ServiceDelegationMixin()
    service.config = {"models": {"fast_code": "fast", "heavy_code": "review"}}
    service.router = ModelRouter(service.config)
    service._generate = Mock(side_effect=[
        {"success": True, "text": "x = 1", "model": "fast"},
        {"success": True, "text": "not JSON", "model": "review"},
    ])
    result = service.speculative_draft({"task": "Assign x", "root": "", "smart_review": True})
    assert result["success"] is True
    assert result["draft"] == "x = 1"
    assert result["validated"] is False
    assert result["verification"]["smart_review"]["reason"] == "invalid_review_output"
    assert service._generate.call_count == 2


def test_failed_optional_review_keeps_draft_but_unknown_outcome_is_preserved():
    service = ServiceDelegationMixin()
    service.config = {"models": {"fast_code": "fast"}}
    service.router = ModelRouter(service.config)
    for review, expected in (({"success": False, "error_code": "unavailable"}, True),
                             ({"success": False, "outcome_unknown": True}, False)):
        service._generate = Mock(side_effect=[
            {"success": True, "text": "x = 1", "model": "fast"}, review,
        ])
        result = service.speculative_draft({"task": "Assign x", "root": "", "smart_review": True})
        assert result["success"] is expected
        assert result["draft"] == "x = 1"
        assert result["validated"] is False
        if expected:
            assert result["verification"]["smart_review"]["status"] == "unavailable"
        else:
            assert result["outcome_unknown"] is True
