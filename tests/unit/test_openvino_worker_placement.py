from __future__ import annotations

from typing import Any

import pytest

from local_ai_hub.openvino_npu_placement import observe_openvino51_npu
from tools.laya_openvino_worker import OpenVINOSession


EXACT_VERSION = "2026.5.1-23908-ab249a03430-releases/2026/5.1"


class FakeCore:
    available_devices = ("CPU", "NPU.0")

    def get_property(self, device: str, name: str) -> Any:
        return {
            ("NPU", "AVAILABLE_DEVICES"): ["3720"],
            ("NPU", "DEVICE_ARCHITECTURE"): "3720",
            ("NPU.0", "DEVICE_ARCHITECTURE"): "3720",
            ("NPU", "FULL_DEVICE_NAME"): "Intel(R) AI Boost",
            ("NPU.0", "FULL_DEVICE_NAME"): "Intel(R) AI Boost",
        }[(device, name)]


class FakeCompiled:
    def __init__(self, execution_devices: Any) -> None:
        self.execution_devices = execution_devices
        self.calls = 0

    def get_property(self, name: str) -> Any:
        assert name == "EXECUTION_DEVICES"
        return self.execution_devices

    def __call__(self, feeds: dict[str, Any]) -> dict[str, str]:
        self.calls += 1
        return {"embedding": "result"}

    @staticmethod
    def output(name: str) -> str:
        return name


def test_worker_session_checks_exact_npu_placement_before_and_after_inference() -> None:
    core = FakeCore()
    placement = observe_openvino51_npu(core, EXACT_VERSION)
    compiled = FakeCompiled(["NPU.0"])
    session = OpenVINOSession(
        compiled, "NPU", core=core, runtime_version=EXACT_VERSION, npu_probe=placement,
    )

    assert session.execution_devices == ("NPU.0",)
    assert session.npu_placement == placement
    assert session.run(["embedding"], {}) == ["result"]
    assert compiled.calls == 1

    compiled.execution_devices = ["CPU"]
    with pytest.raises(RuntimeError, match="OpenVINO NPU placement changed during dispatch"):
        session.run(["embedding"], {})
    assert compiled.calls == 1


@pytest.mark.parametrize("execution_devices", ["NPU.0", ["NPU"], ["NPU.0", "CPU"]])
def test_worker_session_rejects_noncanonical_compiled_device_reply(execution_devices: Any) -> None:
    core = FakeCore()
    placement = observe_openvino51_npu(core, EXACT_VERSION)

    with pytest.raises(RuntimeError, match="compiled NPU placement differs"):
        OpenVINOSession(
            FakeCompiled(execution_devices), "NPU", core=core,
            runtime_version=EXACT_VERSION, npu_probe=placement,
        )
