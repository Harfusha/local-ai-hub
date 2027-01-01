import pytest

from tools.model_training.benchmark_decision_shadow import confusion_matrix


def test_confusion_matrix_counts_false_accepts_and_abstentions():
    cases = {
        "a": {"expected": "x", "prediction": "x", "abstained": False},
        "b": {"expected": "ABSTAIN", "prediction": "x", "abstained": False},
        "c": {"expected": "y", "prediction": None, "abstained": True},
        "d": {"expected": "ABSTAIN", "prediction": None, "abstained": True},
    }
    matrix = confusion_matrix(cases, ["x", "y"])
    assert matrix["x"]["x"] == 1
    assert matrix["ABSTAIN"]["x"] == 1
    assert matrix["y"]["ABSTAIN"] == 1
    assert matrix["ABSTAIN"]["ABSTAIN"] == 1
    assert sum(sum(row.values()) for row in matrix.values()) == len(cases)


def test_confusion_matrix_rejects_unknown_predictions():
    with pytest.raises(ValueError):
        confusion_matrix({"a": {"expected": "x", "prediction": "other", "abstained": False}}, ["x"])
