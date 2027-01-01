import sys
from types import SimpleNamespace

import pytest

from local_ai_hub.openvino_cache_identity import openvino_cache_identity, scoped_openvino_cache_dir


class Core:
    available_devices = ["GPU.0", "NPU.0"]

    def __init__(self, driver="driver-a"):
        self.driver = driver

    def get_property(self, device, prop):
        return {
            "GPU_DRIVER_VERSION": self.driver, "NPU_DRIVER_VERSION": self.driver,
            "FULL_DEVICE_NAME": device + " name", "DEVICE_ARCHITECTURE": device + " arch",
            "NPU_COMPILER_VERSION": "compiler-a",
        }[prop]


def test_cache_identity_binds_runtime_driver_and_device(tmp_path, monkeypatch):
    module = SimpleNamespace(Core=Core, get_version=lambda: "runtime-a")
    monkeypatch.setitem(sys.modules, "openvino", module)
    first = scoped_openvino_cache_dir(tmp_path, "GPU")
    assert first and first.is_dir()
    assert scoped_openvino_cache_dir(tmp_path, "GPU.0") == first
    npu = scoped_openvino_cache_dir(tmp_path, "NPU")
    assert npu and npu != first
    module.get_version = lambda: "runtime-b"
    changed = scoped_openvino_cache_dir(tmp_path, "GPU")
    assert changed and changed != first
    module.get_version = lambda: "runtime-a"
    module.Core = lambda: Core("driver-b")
    changed = scoped_openvino_cache_dir(tmp_path, "GPU")
    assert changed and changed != first


def test_unknown_or_ambiguous_device_never_reuses_cache(tmp_path, monkeypatch):
    core = Core()
    core.available_devices = ["GPU.0", "GPU.1"]
    with pytest.raises(ValueError, match="ambiguous"):
        openvino_cache_identity(core, "runtime-a", "GPU")
    core.get_property = lambda *a: None
    monkeypatch.setitem(sys.modules, "openvino", SimpleNamespace(Core=lambda: core, get_version=lambda: "runtime-a"))
    assert scoped_openvino_cache_dir(tmp_path, "GPU.0") is None
    assert not list(tmp_path.iterdir())
