import subprocess
from unittest.mock import Mock

import pytest

from local_ai_hub import accelerators


@pytest.fixture
def probe(monkeypatch):
    run = Mock()
    monkeypatch.setattr(accelerators.subprocess, "run", run)
    monkeypatch.setattr(accelerators.importlib.util, "find_spec", lambda name: object())
    accelerators.openvino_runtime.cache_clear()
    yield run
    accelerators.openvino_runtime.cache_clear()


@pytest.mark.parametrize("failure", ["crash", "timeout", "invalid"])
def test_native_probe_failure_keeps_host_available(probe, failure):
    if failure == "timeout":
        probe.side_effect = subprocess.TimeoutExpired("probe", 10)
    else:
        probe.return_value = subprocess.CompletedProcess([], 3221225477 if failure == "crash" else 0, b"invalid")
    runtime = accelerators.openvino_runtime()
    assert runtime["installed"] and not runtime["available"] and runtime["error"]
    assert accelerators.openvino_device_candidates({}) == []
    probe.assert_called_once()


def test_successful_probe_preserves_device_routing(probe):
    probe.return_value = subprocess.CompletedProcess(
        [], 0, b'{"installed":true,"available":true,"devices":["CPU","GPU.0"],"device_names":{"GPU.0":"Arc"}}',
    )
    assert accelerators.openvino_device_candidates({}, "GPU") == ["GPU.0"]
    assert accelerators.openvino_runtime()["device_names"]["GPU.0"] == "Arc"
    probe.assert_called_once()
