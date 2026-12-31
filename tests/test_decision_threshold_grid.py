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
