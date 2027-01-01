from types import SimpleNamespace

import pytest

from local_ai_hub import gpu_monitor, qualified_preprocessing_owner as owner
from local_ai_hub import recipe_cuda_preprocessing_owner as cuda
from local_ai_hub.qualified_preprocessing_runtime import QualifiedPreprocessingRuntime
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def test_cuda_owner_rebinds_current_device_and_requires_signed_limit(monkeypatch, tmp_path):
    base = next(c for c in selected_stock_recipe_candidates("preprocessing")
                if c["id"] == "qwen-cuda-short-q4-dflash2-n7")
    binding = {"profile_id": base["id"], "recipe": base["recipe"], "stage_receipt_sha256": "stage",
               "cuda_device": {"compute_capability": 120, "minimum_dedicated_vram_mib": 8192},
               "smoke_gpu_limit_mib": 4096}
    telemetry = {"available": True, "live_metrics": True, "vendor": "nvidia", "backend": "cuda",
                 "integrated": False, "shared_memory": False, "capacity_gpu_identity": "d" * 64}
    monkeypatch.setattr(owner, "preprocessing_install_binding", lambda *_a, **_kw: binding)
    monkeypatch.setattr(owner, "_read_evidence", lambda *_a: b"stage")
    monkeypatch.setattr(owner, "parse_stage_receipt", lambda *_a, **_kw: "stage")
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry", lambda **_kw: telemetry)
    class FakeCuda:
        def __init__(self, **kw):
            self.kw = kw
        def portable_device_matches(self, facts):
            return facts == binding["cuda_device"]
        def admit(self, *_a):
            return True
    monkeypatch.setattr(cuda, "CudaPreprocessingOwner", FakeCuda)
    args = dict(state=tmp_path, hardware={}, hardware_ceiling={}, actual_capabilities=[],
                expected_plan_sha256="a" * 64, install_receipt_sha256="b" * 64, scheduler=object(),
                memory_limit_mib=8192, activation_authorized=True, authority_current=lambda: True)
    runtime = owner.QualifiedPreprocessingOwner(**args)
    assert runtime.device == "cuda"
    assert runtime._owner.kw["gpu_identity"] == "d" * 64
    assert runtime._owner.kw["gpu_limit_bytes"] == 4096 * 1024**2
    assert runtime.start()
    telemetry["shared_memory"] = None
    with pytest.raises(ValueError, match="cuda_unreported"):
        owner.QualifiedPreprocessingOwner(**args)


def test_runtime_never_reports_cuda_as_cpu():
    runtime = QualifiedPreprocessingRuntime({}, "qwen", object(), lambda: True)
    runtime.owner = SimpleNamespace(device="cuda", _identity="id",
                                    _owner=SimpleNamespace(current=lambda _: True))
    assert runtime.qualified_preprocessing_device() == "cuda"
    assert runtime.cpu_route_device_for_model("qwen") is None
