import pytest

from local_ai_hub.laya_decisions import (
    DecisionMode,
    DecisionRequest,
    DecisionResult,
)


def _request() -> DecisionRequest:
    return DecisionRequest.from_mapping(
        {
            "category": "model_route",
            "evidence_ids": ["ev-route"],
            "options": ["fast", "smart"],
        },
        decision_id="decision-1",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
        provider_label="codex",
    )


def test_permission_decision_is_outside_closed_advisory_contract():
    with pytest.raises(ValueError, match="invalid decision category"):
        DecisionRequest.from_mapping(
            {
                "category": "permission_grant",
                "evidence_ids": ["ev-route"],
                "options": ["grant", "deny"],
            },
            decision_id="decision-1",
            mode=DecisionMode.ADVISORY,
            repository_id="repo-1",
            task_id=None,
            session_id=None,
        )


def test_model_result_cannot_expand_server_bound_provenance():
    request = _request()

    with pytest.raises(ValueError, match="invalid decision result fields"):
        DecisionResult.from_mapping(
            request,
            {
                "success": True,
                "status": "success",
                "suggestion": "smart",
                "reason_codes": ["EVIDENCE_SUFFICIENT"],
                "repository_id": "other-repo",
            },
        )

    result = DecisionResult.from_mapping(
        request,
        {
            "success": True,
            "status": "success",
            "suggestion": "smart",
            "reason_codes": ["EVIDENCE_SUFFICIENT"],
        },
    )
    metadata = result.metadata()

    assert metadata["decision_id"] == "decision-1"
    assert metadata["repository_id"] == "repo-1"
    assert metadata["task_id"] == "task-1"
    assert metadata["session_id"] == "session-1"
    assert metadata["provider_label"] == "codex"
    assert metadata["evidence_ids"] == ["ev-route"]
    assert metadata["execution_verification"] == "NOT_VERIFIED"


def test_safe_abstention_has_no_suggestion():
    result = DecisionResult.from_mapping(
        _request(),
        {
            "success": True,
            "status": "abstain",
            "suggestion": None,
            "reason_codes": ["LOW_SIGNAL"],
        },
    )

    assert result.suggestion is None
    assert result.metadata()["status"] == "abstain"
