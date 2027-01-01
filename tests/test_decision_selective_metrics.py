from tools.model_training.train_decision_classical import _calibration_metrics, _metrics
from tools.model_training.train_decision_tfidf import _test_metrics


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


def test_text_metrics_distinguish_unknown_vocabulary_and_wrong_acceptances():
    rows = [{"features": {}, "label": "a"}, {"features": {"known": 1.0}, "label": "b"},
            {"features": {"known": 1.0}, "label": None}]
    bias, weights, options = {"a": 2.0, "b": 0.0}, {}, ["a", "b"]
    metrics = _test_metrics(rows, bias, weights, options, 1.0, 0.5, 0.0)
    assert metrics["coverage"] == 2 / 3
    assert metrics["false_accepts"] == 2
    assert metrics["false_accept_rate"] == 2 / 3
    assert metrics["false_acceptance"] == 1
    assert metrics["false_acceptance_rate"] == 1
    calibration = _calibration_metrics(rows, bias, weights, options, 1.0, abstain_empty=True)
    assert calibration["scored_count"] == 2
    assert calibration["unscored_count"] == 1
    empty = _calibration_metrics(rows[:1], bias, weights, options, 1.0, abstain_empty=True)
    assert empty["top_label_ece"] is None
