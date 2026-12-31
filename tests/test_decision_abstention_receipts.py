from copy import deepcopy

from local_ai_hub.decision_artifacts import _receipt_checks_match, _receipt_metrics_match
from tools.model_training.qualification import _metrics


def test_runtime_recomputes_abstention_metrics_and_rejects_mutation():
    cases = {
        "1": {"expected": "a", "prediction": "a", "abstained": False, "confidence": .9, "latency_ms": 1},
        "2": {"expected": "ABSTAIN", "prediction": None, "abstained": True, "confidence": .4, "latency_ms": 2},
        "3": {"expected": "ABSTAIN", "prediction": "a", "abstained": False, "confidence": .8, "latency_ms": 3},
    }
    report = {"cases": list(cases.values()), "metrics": _metrics(cases)}
    assert _receipt_metrics_match(report)
    assert report["metrics"]["abstention_recall"] == .5
    modified = deepcopy(report)
    modified["metrics"]["abstention_recall"] = 1.0
    assert not _receipt_metrics_match(modified)
    checks = {"abstention_recall": True, "false_acceptance_rate": True}
    assert _receipt_checks_match(report, report, {"abstention_recall": .4, "false_acceptance_rate": .6}, checks)
    assert not _receipt_checks_match(report, report, {"abstention_recall": .8, "false_acceptance_rate": .6}, checks)
