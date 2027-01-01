from types import SimpleNamespace

import pytest

from tools.model_training.nomic_training_runner import _epoch_save_callback


def test_nomic_save_callback_reports_only_complete_local_checkpoint(tmp_path):
    seen = []
    callback = _epoch_save_callback(lambda path, epoch: seen.append((path, epoch)), object)
    args = SimpleNamespace(output_dir=str(tmp_path))
    state = SimpleNamespace(epoch=2.0, global_step=17)
    control = object()
    with pytest.raises(ValueError, match="missing or linked"):
        callback.on_save(args, state, control)
    checkpoint = tmp_path / "checkpoint-17"
    checkpoint.mkdir()
    assert callback.on_save(args, state, control) is control
    assert seen == [(checkpoint, 2)]
    state.epoch = 2.5
    with pytest.raises(ValueError, match="complete epoch"):
        callback.on_save(args, state, control)
