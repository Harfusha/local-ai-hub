from copy import deepcopy

import pytest

from tools.compare_preprocess_qualifications import compare_runs
from local_ai_hub.model_capability_matrix import EXECUTION_IDENTITY_FIELDS


def report(model):
    identity = {key: key + "-value" for key in EXECUTION_IDENTITY_FIELDS}
    identity["model_digest"] = model
    return {
        "schema": "task_qualification_run.v1", "run_id": model,
        "complete": True, "identity_recheck": "matched", "measurement_mode": "live",
        "host_id": "host", "hardware_fingerprint": "hardware",
        "scope": {"task_kind": "preprocess", "purpose": "file_card"},
        "inventory": {**identity, "model": model}, "requested_case_count": 2,
        "cases": [
            {"id": f"case-{i}", "group": f"group-{i}", "source_hash": f"hash-{i}",
             "expected": {"purpose": "Returns a value"}, "output": {"purpose": "Returns a value"},
             "execution": identity, "measurement_kind": "live", "success": True,
             "source_shape_valid": True, "input_tokens": 64, "num_ctx": 4096}
            for i in range(2)
        ],
        "host_measurements": [],
    }


def test_comparison_preserves_unqualified_status_and_workload():
    result = compare_runs(report("baseline"), report("candidate"))
    assert result["baseline"]["metrics"]["case_count"] == 2
    assert result["candidate"]["metrics"]["grounded_rate"] == 1
    assert result["activated"] is False
    assert result["operator_review_required"] is True
    assert "minimum_case_count_not_met" in result["candidate"]["quality_reasons"]


@pytest.mark.parametrize("change", ["source", "expected", "host", "scope", "recheck", "execution"])
def test_comparison_rejects_mismatched_evidence(change):
    baseline, candidate = report("baseline"), report("candidate")
    if change == "source":
        candidate["cases"][0]["source_hash"] = "different"
    elif change == "expected":
        candidate["cases"][0]["expected"]["purpose"] = "Different"
    elif change == "host":
        candidate["hardware_fingerprint"] = "different"
    elif change == "scope":
        candidate["scope"]["purpose"] = "different"
    elif change == "recheck":
        candidate["identity_recheck"] = "changed"
    else:
        candidate["cases"][0]["execution"] = {}
    with pytest.raises(ValueError):
        compare_runs(baseline, candidate)


def test_comparison_rejects_foreign_host_measurement():
    baseline, candidate = report("baseline"), report("candidate")
    measurement = {**deepcopy(candidate["inventory"]), "measured": True, "measurement_kind": "live",
                   "host_id": "foreign", "hardware_fingerprint": "hardware",
                   "qualification_receipt_id": "task-eval-candidate"}
    candidate["host_measurements"] = [measurement]
    with pytest.raises(ValueError, match="measurement identity"):
        compare_runs(baseline, candidate)
