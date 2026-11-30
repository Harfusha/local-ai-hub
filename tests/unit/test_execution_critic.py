import pytest

from local_ai_hub.execution_critic import critic_review_gate, normalize_critic_review, project_critic_review


def _review(**changes):
    value = {
        "version": 1, "review_id": "review-1", "task_id": "task-1", "session_id": "",
        "status": "identity_unverified", "reviewer_identity": "model:qwen3.5:9b-nvfp4",
        "identity_verified": False, "repository_revision": "rev-1",
        "mutation_generation": 0, "contract_revision": 1, "observed_at": 10.0,
        "reason": "model identity has no verified digest",
        "findings": [{"claim": "API mismatch", "criterion": "review API",
                      "evidence_ids": ["evidence-1"], "paths": ["src/api.py"]}],
    }
    return {**value, **changes}


def test_critic_review_requires_trusted_identity_for_complete_status():
    with pytest.raises(ValueError, match="verified identity and session binding"):
        normalize_critic_review(_review(status="complete"), task_id="task-1")


def test_critic_review_is_bound_to_task_and_source_evidence():
    with pytest.raises(ValueError, match="task binding"):
        normalize_critic_review(_review(), task_id="task-2")
    with pytest.raises(ValueError, match="evidence and source paths"):
        normalize_critic_review(_review(findings=[{"claim": "API mismatch", "criterion": "review API",
                                                   "evidence_ids": [], "paths": []}]),
                                task_id="task-1")


def test_pre_criterion_critic_record_is_rejected_without_runtime_compatibility():
    prior_review = _review()
    prior_review["findings"][0].pop("criterion")
    with pytest.raises(ValueError, match="invalid critic finding"):
        normalize_critic_review(prior_review, task_id="task-1")


def test_critic_review_stales_on_repository_or_graph_change():
    review = normalize_critic_review(_review(), task_id="task-1")
    current = project_critic_review(review, task_id="task-1", repository_revision="rev-1",
                                    mutation_generation=0, contract_revision=1)
    assert current["status"] == "identity_unverified"
    assert current["findings"][0]["evidence_ids"] == ["evidence-1"]
    stale = project_critic_review(review, task_id="task-1", repository_revision="rev-2",
                                  mutation_generation=1, contract_revision=2)
    assert stale["status"] == "stale"
    assert stale["identity_verified"] is False
    assert stale["findings"] == current["findings"]


def test_required_critic_gate_needs_current_server_verified_identity():
    assert critic_review_gate(False, None) == (True, "")
    assert critic_review_gate(True, None)[0] is False
    assert critic_review_gate(True, _review(status="identity_unverified"))[0] is False
    assert critic_review_gate(True, {
        "status": "complete", "identity_verified": True,
    }) == (True, "")


def test_invalid_stored_review_blocker_explains_recovery():
    assert critic_review_gate(True, {
        "status": "invalid", "reason":
            "stored critic review failed server validation; request a fresh independent critic review",
    }) == (False,
          "required independent critic review is invalid: stored critic review failed server validation; "
          "request a fresh independent critic review")
