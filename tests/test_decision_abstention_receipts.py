from copy import deepcopy

from local_ai_hub.decision_artifacts import _receipt_checks_match, _receipt_metrics_match
from local_ai_hub.qualification_metrics import decision_promotion_ready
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


def test_promotion_requires_meaningful_paired_safety_and_quality():
    metrics = {"abstention_recall": .8, "false_acceptance_rate": .2, "ece_10": .1}
    report = {
        "baseline": {"metrics": {**metrics, "macro_f1": .7, "false_accepts": 2}},
        "candidate": {"metrics": {**metrics, "macro_f1": .8, "false_accepts": 1, "coverage": .6}},
        "thresholds": {"coverage": .5, "macro_f1_delta_min": 0, "false_accepts": 2,
                       "abstention_recall": .7, "false_acceptance_rate": .3, "ece_10": .2},
    }
    assert decision_promotion_ready(report)
    for section, key, value in (
        ("thresholds", "coverage", 0), ("thresholds", "abstention_recall", 0),
        ("thresholds", "false_acceptance_rate", 1),
    ):
        changed = deepcopy(report)
        changed[section][key] = value
        assert not decision_promotion_ready(changed)
    for key, value in (("false_accepts", 3), ("macro_f1", .6),
                       ("abstention_recall", .5), ("false_acceptance_rate", float("nan")), ("ece_10", .3)):
        changed = deepcopy(report)
        changed["candidate"]["metrics"][key] = value
        assert not decision_promotion_ready(changed)
    for key in ("abstention_recall", "false_acceptance_rate", "ece_10"):
        for section in ("baseline", "candidate", "thresholds"):
            changed = deepcopy(report)
            target = changed[section] if section == "thresholds" else changed[section]["metrics"]
            del target[key]
            assert not decision_promotion_ready(changed)


def test_promotion_uses_measured_abstention_cases():
    baseline = {
        "a": {"expected": "a", "prediction": "a", "abstained": False, "confidence": 1.0},
        "b": {"expected": "ABSTAIN", "prediction": "a", "abstained": False, "confidence": .5},
    }
    candidate = deepcopy(baseline)
    candidate["b"].update(prediction=None, abstained=True)
    thresholds = {"coverage": .5, "macro_f1_delta_min": 0, "false_accepts": 0,
                  "abstention_recall": 1, "false_acceptance_rate": 0, "ece_10": .1}
    report = {"baseline": {"metrics": _metrics(baseline)},
              "candidate": {"metrics": _metrics(candidate)}, "thresholds": thresholds}
    assert decision_promotion_ready(report)
    report["candidate"]["metrics"] = _metrics(baseline)
    assert not decision_promotion_ready(report)
