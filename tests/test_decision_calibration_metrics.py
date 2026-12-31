import pytest

from tools.model_training import train_decision_classical as trainer


def test_reliability_includes_abstention_but_brier_uses_only_labelled(monkeypatch):
    monkeypatch.setattr(trainer, "_predict", lambda *_args: {"a": 0.8, "b": 0.2})
    rows = [{"features": {}, "label": label} for label in ("a", "b", None)]
    result = trainer._calibration_metrics(rows, {}, {}, ["a", "b"], 1.0)
    assert result["bins"][8]["count"] == 3
    assert result["bins"][8]["accuracy"] == pytest.approx(1 / 3)
    assert result["top_label_ece"] == pytest.approx(0.8 - 1 / 3)
    assert result["brier_labelled_count"] == 2
    assert result["multiclass_brier"] == pytest.approx(0.68)


def test_no_labelled_examples_has_no_brier_score(monkeypatch):
    monkeypatch.setattr(trainer, "_predict", lambda *_args: {"a": 0.5, "b": 0.5})
    result = trainer._calibration_metrics([{"features": {}, "label": None}], {}, {}, ["a", "b"], 1.0)
    assert result["multiclass_brier"] is None
    assert result["brier_labelled_count"] == 0
