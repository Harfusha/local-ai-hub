from types import SimpleNamespace

import pytest

from tools.model_training.nomic_training_runner import _epoch_save_callback, _verify_checkpoint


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
    weights = checkpoint / "fixture.bin"
    weights.write_bytes(b"synthetic checkpoint")
    assert callback.on_save(args, state, control) is control
    assert seen == [(checkpoint, 2)]
    _verify_checkpoint(checkpoint)
    weights.write_bytes(b"changed")
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        _verify_checkpoint(checkpoint)
    state.epoch = 2.5
    with pytest.raises(ValueError, match="complete epoch"):
        callback.on_save(args, state, control)
