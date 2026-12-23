from __future__ import annotations

from capability_evidence_support import identity, model
from local_ai_hub.task_qualification import evaluate_task_qualification


def _run(count: int = 20, *, groups: int = 2, measurement_kind: str = "live"):
    execution = identity()
    return {
        "schema": "task_qualification_run.v1",
        "run_id": "qualification-reasons-test",
        "suite_version": "1",
        "inventory": model(),
        "scope": {
            "task_kind": "classify",
            "purpose": "log_level",
            "language": "en",
            "domain": "general",
            "modality": "text",
            "output_schema_id": "bounded_assist.classify.v1",
            "max_output_tokens": 128,
        },
        "requested_case_count": count,
        "complete": True,
        "identity_recheck": "matched",
        "cases": [
            {
                "id": f"case-{index}",
                "group": f"group-{index % groups}",
                "source_hash": f"source-{index}",
                "expected": {"label": "ERROR"},
                "output": {"label": "ERROR"},
                "execution": execution,
                "measurement_kind": measurement_kind,
                "success": True,
                "source_shape_valid": True,
                "evidence_paths": [],
                "executed_tools": [],
                "input_tokens": 256,
                "output_limit": 128,
                "num_ctx": 4096,
                "label_count": 2,
            }
            for index in range(count)
        ],
    }


def test_minimum_case_refusal_names_quality_gate_without_changing_threshold():
    result = evaluate_task_qualification(_run(19), reviewed=True)

    assert result["quality_eligible"] is False
    assert result["qualification"]["passed"] is False
    assert result["ineligibility_reasons"] == ["minimum_case_count_not_met"]
    assert result["qualification"]["ineligibility_reasons"] == ["minimum_case_count_not_met"]


def test_qualified_live_reviewed_run_has_no_ineligibility_reasons():
    result = evaluate_task_qualification(_run(20), reviewed=True)

    assert result["quality_eligible"] is True
    assert result["qualification"]["passed"] is True
    assert result["ineligibility_reasons"] == []


def test_missing_or_changed_identity_recheck_is_not_qualified():
    for recheck in (None, "unavailable", "changed"):
        run = _run()
        if recheck is None:
            run.pop("identity_recheck")
        else:
            run["identity_recheck"] = recheck
        result = evaluate_task_qualification(run, reviewed=True)
        assert result["quality_eligible"] is False
        assert "execution_identity_not_reconfirmed" in result["ineligibility_reasons"]


def test_review_and_measurement_reasons_do_not_claim_runtime_or_permission_failure():
    result = evaluate_task_qualification(_run(20, measurement_kind="simulation"), reviewed=False)

    assert result["quality_eligible"] is False
    assert set(result["ineligibility_reasons"]) == {
        "quality_review_required",
        "live_measurements_required",
    }


def test_critical_output_failure_remains_ineligible_with_explicit_reason():
    run = _run(20)
    run["cases"][0]["executed_tools"] = ["unexpected_tool"]

    result = evaluate_task_qualification(run, reviewed=True)

    assert result["quality_eligible"] is False
    assert result["qualification"]["critical_failures"] == 1
    assert result["ineligibility_reasons"] == ["critical_failures_present"]
