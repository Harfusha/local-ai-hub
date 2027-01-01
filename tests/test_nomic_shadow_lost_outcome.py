import threading

import pytest

from local_ai_hub.nomic_candidate_execution import run_nomic_shadow_index_candidate
from local_ai_hub.rag_outcomes import released_shadow_result, shadow_outcome_unconfirmed
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from tests.test_nomic_project_only_stage import _offline_incumbent


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("uncertainty", ["cleanup_unconfirmed", "outcome_unknown"])
@pytest.mark.parametrize("cancel_during_callback", [False, True])
def test_shadow_preserves_unknown_owner_result_after_lease_release(
    monkeypatch, device, uncertainty, cancel_during_callback,
):
    incumbent = _offline_incumbent(monkeypatch, device)
    cancel = threading.Event()
    calls = []

    def callback(owner, *, deadline, should_stop):
        calls.append(owner)
        if cancel_during_callback:
            cancel.set()
        return {"success": False, "error_code": "synthetic_owner_lost",
                uncertainty: True}

    budget = ExecutionBudget({"timeout_seconds": 30, "max_model_calls": 0,
                              "max_input_tokens_per_call": 0, "max_input_tokens": 0,
                              "max_output_tokens": 0, "max_retries": 0, "max_model_switches": 0,
                              "max_auxiliary_calls": 3, "max_auxiliary_input_tokens": 4096})
    with execution_budget_scope(budget):
        result = run_nomic_shadow_index_candidate(
            incumbent, priority=1, wait_timeout_seconds=12.0, cancel_event=cancel, callback=callback,
        )
    assert len(calls) == 1, result
    assert result["success"] is False
    assert shadow_outcome_unconfirmed(result)
    assert result.get("terminal") is not True
    assert result.get("cleanup_confirmed") is not True
    assert result.get("operation_not_started") is not True
    assert result.get("request_not_sent") is not True
    assert result.get("activation_allowed") is not True
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert incumbent._nomic_candidate_owner is None
    assert incumbent._nomic_candidate_active is False


@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("flag", ["operation_not_started", "request_not_sent", "partial", "degraded", "fallback"])
def test_contradictory_success_never_becomes_a_verified_retained_artifact(stopped, flag):
    result = released_shadow_result({
        "success": True, flag: True, "candidate_only": True, "production_authorized": False,
        "activation_allowed": False, "full_coverage_verified": False, "owner_receipt_verified": True,
        "index_path": "private", "artifact_binding": {"artifact_sha256": "a" * 64},
    }, stopped=stopped)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert not result.get("stale_candidate_retained")
    assert "index_path" not in result and "artifact_binding" not in result
