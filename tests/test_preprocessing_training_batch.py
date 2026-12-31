import pytest

from tools.model_training.train import _left_pad_causal_batch


def test_assistant_suffixes_survive_cropped_logits_for_unequal_lengths():
    batch = [
        ([1, 2, 3], [-100, 2, 3]),
        ([4, 5, 6, 7, 8, 9], [-100, -100, -100, 7, 8, 9]),
    ]
    inputs, labels, attention = _left_pad_causal_batch(batch, 0)
    assert inputs == [[0, 0, 0, 1, 2, 3], [4, 5, 6, 7, 8, 9]]
    assert attention == [[0, 0, 0, 1, 1, 1], [1, 1, 1, 1, 1, 1]]
    # The trainer keeps the last max_target_length logits plus one predecessor.
    target_length = max(sum(token != -100 for token in row) for row in labels)
    assert [row[-target_length:] for row in labels] == [[-100, 2, 3], [7, 8, 9]]


@pytest.mark.parametrize("batch", [
    [],
    [([1], [-100])],
    [([1, 2], [1, 2])],
    [([1, 2], [-100])],
    [([1, 2, 3], [-100, 2, -100])],
])
def test_causal_batch_rejects_invalid_targets(batch):
    with pytest.raises(ValueError):
        _left_pad_causal_batch(batch, 0)
