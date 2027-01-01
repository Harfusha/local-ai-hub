import pytest

from tools.model_training import train_decision_classical as trainer


def test_grouped_selection_keeps_variants_together_and_is_reproducible(monkeypatch):
    rows = [
        {"split": "train", "group_id": f"group-{group}", "label": label,
         "features": {"group": float(group)}}
        for group in range(6) for label in ("compact", "standard")
    ]
    fits = []

    def fit(subset, options, *, seed, epochs, l2, class_weighting, learning_rate):
        groups = {row["group_id"] for row in subset}
        assert all(sum(row["group_id"] == group for row in subset) == 2 for group in groups)
        fits.append(groups)
        return {}, {}

    monkeypatch.setattr(trainer, "_fit", fit)
    monkeypatch.setattr(trainer, "_predict", lambda *_args: {"compact": 0.6, "standard": 0.4})
    first = trainer._grouped_regularization(rows, ["compact", "standard"], 17)
    assert first[1]["status"] == "selected"
    assert len(fits) == 24 and all(len(groups) == 4 for groups in fits)
    assert all(fits[:3] == fits[index:index + 3] for index in range(3, 24, 3))
    assert {row["learning_rate"] for row in first[1]["candidates"]} == {0.15, 0.45}
    assert {row["class_weighting"] for row in first[1]["candidates"]} == {"inverse_frequency", "uniform"}
    assert trainer._grouped_regularization(list(reversed(rows)), ["compact", "standard"], 17) == first


def test_grouped_selection_rejects_nontraining_rows_and_reports_missing_groups():
    with pytest.raises(ValueError, match="training rows only"):
        trainer._grouped_regularization([{"split": "test"}], ["a", "b"], 17)
    _, result = trainer._grouped_regularization(
        [{"split": "train", "group_id": "one", "label": "a"}], ["a", "b"], 17,
    )
    assert result == {"status": "unavailable", "reason": "fewer_than_three_labelled_groups"}
