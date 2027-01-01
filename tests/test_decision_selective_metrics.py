from tools.model_training.train_decision_classical import _metrics


def test_selective_metrics_distinguish_wrong_answers_and_false_acceptance():
    rows = [{"features": {}, "label": None}, {"features": {}, "label": "b"}]
    metrics = _metrics(rows, {"a": 2.0, "b": 0.0}, {}, ["a", "b"], 1.0, 0.5, 0.0)
    assert metrics["false_acceptance"] == 1
    assert metrics["false_acceptance_rate"] == 1.0
    assert metrics["selective_error_rate"] == 1.0
    rejected = _metrics(rows, {"a": 2.0, "b": 0.0}, {}, ["a", "b"], 1.0, 1.0, 1.0)
    assert rejected["false_acceptance_rate"] == 0.0
    assert rejected["selective_error_rate"] is None
    no_negatives = _metrics(rows[1:], {"a": 2.0, "b": 0.0}, {}, ["a", "b"], 1.0, 0.5, 0.0)
    assert no_negatives["false_acceptance_rate"] is None
