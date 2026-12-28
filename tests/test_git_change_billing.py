from copy import deepcopy

import pytest

from tools.benchmark_git_change_evaluation import evaluate_billing


def _paired():
    identity = {"case_id": "case-1", "task_digest": "a" * 64, "revision": "b" * 40,
                "provider_model": "model-v1", "provider_settings_digest": "c" * 64}
    run = {"identity": identity, "input_tokens": 10, "output_tokens": 2, "cached_input_tokens": 0,
           "calls": 1, "retry_calls": 0, "retry_input_tokens": 0, "retry_output_tokens": 0,
           "detail_followup_calls": 0, "tool_schema_input_tokens_est": 1, "elapsed_ms": 1,
           "local_cpu_ms": 1, "peak_memory_bytes": 1, "finding_ids": [], "commit_groups": [["a.py"]],
           "commit_message_scores": [4], "result_correct": True, "completed": True,
           "usage_source": "provider_reported"}
    case = {**identity, "expected_finding_ids": [], "expected_commit_groups": [["a.py"]],
            "raw": deepcopy(run), "compact": deepcopy(run)}
    billing = {"schema": 1, "charges": [
        {"identity": identity, "arm": arm, "currency": "USD", "amount_microunits": amount,
         "calls": 1, "source": "provider_reported"}
        for arm, amount in (("raw", 100), ("compact", 120))
    ]}
    return {"schema": 3, "cases": [case]}, billing


def test_billing_keeps_per_case_cost_regressions_visible():
    results, billing = _paired()
    second = deepcopy(results["cases"][0])
    second["case_id"] = "case-2"
    for arm in ("raw", "compact"):
        second[arm]["identity"]["case_id"] = "case-2"
    results["cases"].append(second)
    for charge in deepcopy(billing["charges"]):
        charge["identity"]["case_id"] = "case-2"
        if charge["arm"] == "compact":
            charge["amount_microunits"] = 80
        billing["charges"].append(charge)

    report = evaluate_billing(results, billing)
    assert report["raw_minus_compact_microunits"] == 0
    assert [pair["raw_minus_compact_microunits"] for pair in report["pairs"]] == [-20, 20]
    assert [pair["case_id"] for pair in report["pairs"]] == ["case-1", "case-2"]


def test_billing_preserves_negative_savings():
    results, billing = _paired()
    report = evaluate_billing(results, billing)
    assert report["raw_minus_compact_microunits"] == -20
    assert "not_independently_authenticated" in report["provenance"]


@pytest.mark.parametrize("change", ["identity", "calls", "currency", "duplicate", "missing", "source"])
def test_billing_rejects_unmatched_or_incomplete_charges(change):
    results, billing = _paired()
    charge = billing["charges"][1]
    if change == "identity":
        charge["identity"] = {**charge["identity"], "revision": "d" * 40}
    elif change == "calls":
        charge["calls"] = 2
    elif change == "currency":
        charge["currency"] = "EUR"
    elif change == "duplicate":
        charge["arm"] = "raw"
    elif change == "missing":
        billing["charges"].pop()
    else:
        charge["source"] = "estimated"
    with pytest.raises(ValueError):
        evaluate_billing(results, billing)
