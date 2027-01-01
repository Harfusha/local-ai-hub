import pytest

from tools.model_training.train_decision_classical import _threshold_grid


def test_threshold_grid_is_bounded_and_order_independent():
    values = [index / 10000 for index in range(10001)]
    grid = _threshold_grid(values)
    assert len(grid) <= 24
    assert grid[0] == 0.0 and grid[-1] == 1.0
    assert grid == _threshold_grid(list(reversed(values)))


def test_threshold_grid_keeps_small_distinct_sets():
    assert _threshold_grid([0.3, 0.3, 0.7]) == [0.0, 0.3, 0.7, 1.0]
    with pytest.raises(ValueError):
        _threshold_grid([], limit=2)


@pytest.mark.parametrize(("labels", "accuracy"), [
    (("b", "a", "c", "b"), 1.0),
    (("b", "a", "c", None), 1.0),
    (("a", "a", "b", None), 1 / 3),
])
def test_dev_threshold_sweep_ranks_each_probability_row_once(monkeypatch, labels, accuracy):
    import builtins
    from tools.model_training import train_decision_classical as trainer

    probabilities = [
        {"a": 0.5, "b": 0.5},  # Equal probabilities: existing lexical tie-break chooses b.
        {"a": 0.7, "b": 0.3},
        {"a": 0.4, "b": 0.1, "c": 0.5},
        {"a": 0.34, "b": 0.33, "c": 0.33},
    ]
    rows = [
        {"features": {"index": index}, "label": label, "legal_options": list(values)}
        for index, (label, values) in enumerate(zip(labels, probabilities))
    ]
    rank_calls = []
    predict_calls = []

    def tracked_sorted(values, *args, **kwargs):
        if isinstance(values, type({}.values())):
            rank_calls.append(1)
        return builtins.sorted(values, *args, **kwargs)

    def predict(features, bias, weights, legal, temperature):
        predict_calls.append(1)
        return probabilities[features["index"]]

    monkeypatch.setattr(trainer, "_predict", predict)
    monkeypatch.setattr(trainer, "sorted", tracked_sorted, raising=False)

    assert trainer._dev_thresholds(rows, {}, {}, ["a", "b", "c"]) == (
        0.5, 0.5,
        {"min_margin": 0.0, "dev_coverage": 0.75, "dev_selective_accuracy": accuracy},
    )
    assert len(predict_calls) == 8 * len(rows)
    assert len(rank_calls) == len(rows)
