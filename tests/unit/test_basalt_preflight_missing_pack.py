from unittest.mock import patch

import pytest

from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime


def test_missing_pack_is_a_known_predispatch_failure(tmp_path):
    executable = tmp_path / "basalt.exe"
    python = tmp_path / "python.exe"
    executable.touch()
    python.touch()
    runtime = BasaltRuntime(BasaltConfig(executable, python, tmp_path / "missing.basalt", "test"))
    with patch.object(runtime, "_spawn") as spawn, pytest.raises(RuntimeError) as caught:
        runtime.start()
    error = caught.value
    assert error.preparation_stage == "configuration"
    assert error.preparation_reason == "model_pack_missing"
    assert error.operation_not_started is True
    assert str(tmp_path) not in str(error)
    spawn.assert_not_called()
