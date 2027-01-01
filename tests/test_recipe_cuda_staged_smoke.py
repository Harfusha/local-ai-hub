import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_cuda_preprocessing_owner as cuda
from local_ai_hub import recipe_preprocessing_smoke as smoke
from local_ai_hub.recipe_preprocessing_smoke_http import handle_staged_preprocessing_smoke


def test_cuda_smoke_requires_bound_device_and_signs_limits(tmp_path, monkeypatch):
    plan = {"plan_sha256": "a" * 64, "qualified_version": "b" * 64,
            "profile_id": "qwen-cuda-short-q4-dflash2-n7", "manifest_sha256": "c" * 64,
            "recipe": {"context_length": 4096}}
    hardware = {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3},
                "capabilities": {"cuda": True}, "static_inventory": {"accelerators": {"gpus": [
                    {"vendor": "nvidia", "backend": "cuda", "integrated": False, "shared_memory": False,
                     "compute_capability": 12.0, "reported_memory_mib": 8192}]}}}
    raw = b"stage"
    stage_sha = hashlib.sha256(raw).hexdigest()
    smoke._record_evidence(tmp_path, "stage", raw, stage_sha)
    monkeypatch.setattr(smoke, "plan_local_qualified_stock_installation",
                        lambda *_a, **_kw: {"plan": plan, "hardware_evidence": hardware})
    monkeypatch.setattr(smoke, "_candidate", lambda *_a: {"recipe": plan["recipe"],
        "model_identity": {"sha256": "e" * 64}, "runtime_identity": {"closure_sha256": "f" * 64}})
    monkeypatch.setattr(smoke, "canonical_experiment_identity", lambda *_a: "d" * 64)
    monkeypatch.setattr(smoke, "compose_portable_stock_pack", lambda _: SimpleNamespace(manifest_bytes=b"pack"))
    monkeypatch.setattr(smoke, "verify_recipe_pack", lambda *_a, **_kw: {})
    monkeypatch.setattr(smoke, "parse_stage_receipt", lambda *_a, **_kw: "stage")
    events = []
    class Owner:
        def __init__(self, **kw):
            self.kw = kw
        def portable_device_matches(self, facts):
            return facts == {"compute_capability": 120, "minimum_dedicated_vram_mib": 8192}
        def admit(self, *_a):
            events.append("admit")
            return True
        def execute(self, *_a):
            events.append("execute")
            return {"complete": True, "text": "OK", "vram_bytes": 1024, "identity": {
                "artifact_sha256": "e" * 64, "runtime_sha256": "f" * 64,
                "generation_sha256": smoke._digest(plan["recipe"]),
                "hardware_sha256": self.kw["hardware_sha256"]}}
        def close(self):
            events.append("close")
            return True
    monkeypatch.setattr(cuda, "CudaPreprocessingOwner", Owner)
    args = dict(expected_plan_sha256=plan["plan_sha256"], stage_receipt_sha256=stage_sha,
                model_root=tmp_path, runtime_root=tmp_path, memory_limit_mib=4096,
                scheduler=object(), authority_current=lambda: True, smoke_authorized=True)
    with pytest.raises(ValueError, match="cuda_limits_invalid"):
        smoke.run_staged_preprocessing_smoke(tmp_path, **args)
    with pytest.raises(ValueError, match="cuda_limits_invalid"):
        smoke.run_staged_preprocessing_smoke(tmp_path, **args, gpu_identity="d" * 64, gpu_limit_mib=8193)
    assert not events
    result = smoke.run_staged_preprocessing_smoke(tmp_path, **args, gpu_identity="d" * 64, gpu_limit_mib=4096)
    assert events == ["admit", "execute", "close"]
    receipt = smoke._read_evidence(tmp_path, "install", result["install_receipt_sha256"])
    proof = smoke.verify_preprocessing_smoke(tmp_path, receipt, plan=plan, hardware=hardware)
    assert proof["gpu_limit_mib"] == 4096 and proof["cuda_device"]["compute_capability"] == 120
    envelope = json.loads(receipt)
    envelope["body"]["gpu_limit_mib"] = 8192
    with pytest.raises(ValueError, match="evidence_invalid"):
        smoke.verify_preprocessing_smoke(tmp_path, smoke._canonical(envelope), plan=plan, hardware=hardware)
    hardware["static_inventory"]["accelerators"]["gpus"][0]["compute_capability"] = 10.0
    with pytest.raises(ValueError, match="evidence_invalid"):
        smoke.verify_preprocessing_smoke(tmp_path, receipt, plan=plan, hardware=hardware)


def test_cuda_smoke_http_requires_explicit_gpu_fields():
    handler = SimpleNamespace(headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1"},
                              _authorization_actor="local", _loopback_client=lambda: True)
    payload = {"action": "smoke_staged_cuda_preprocessing", "confirm": True, "run_id": "a" * 32,
               "valid_until": "unused", "expected_plan_sha256": "b" * 64,
               "stage_receipt_sha256": "c" * 64, "memory_limit_mib": 4096}
    assert handle_staged_preprocessing_smoke(handler, payload)["status_code"] == 400
