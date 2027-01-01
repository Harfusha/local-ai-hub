import hashlib
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from local_ai_hub import recipe_cuda_preprocessing_owner as cuda
from local_ai_hub import recipe_preprocessing_campaign as campaign
from local_ai_hub.recipe_discovery import _qualified_portable_failures
from local_ai_hub.recipe_preprocessing_benchmark import METHOD
from local_ai_hub.recipe_qualification_gate import cuda_portable_facts, valid_portable_requirements
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _hardware():
    return {
        "capabilities": {"cuda": True},
        "static_capabilities": {"os": "Windows", "architecture": "AMD64", "cpu_isa_flags": ["avx2"],
                                "logical_cpu_threads": 8, "installed_physical_ram_bytes": 16 * 1024**3},
        "static_inventory": {"accelerators": {"gpus": [{
            "vendor": "nvidia", "backend": "cuda", "integrated": False, "shared_memory": False,
            "compute_capability": 12.0, "reported_memory_mib": 8192,
        }]}},
    }


def _portable():
    return {"os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
            "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 8 * 1024**3,
            "cuda_device": {"compute_capability": 120, "minimum_dedicated_vram_mib": 8192}}


def test_cuda_portability_requires_one_matching_dedicated_device():
    hw = _hardware()
    candidate = {"qualified_portable_requirements": _portable()}
    assert valid_portable_requirements(_portable())
    assert cuda_portable_facts(hw) == _portable()["cuda_device"]
    assert _qualified_portable_failures(candidate, hw) == []
    gpu = hw["static_inventory"]["accelerators"]["gpus"][0]
    gpu["reported_memory_mib"] = 8191
    assert _qualified_portable_failures(candidate, hw) == ["qualified_capabilities_mismatch"]
    gpu["reported_memory_mib"] = 16384
    gpu["compute_capability"] = 10.0
    assert _qualified_portable_failures(candidate, hw) == ["qualified_capabilities_mismatch"]
    gpu["compute_capability"] = 12.0
    gpu["shared_memory"] = None
    assert _qualified_portable_failures(candidate, hw) == ["qualified_capabilities_unreported"]
    gpu["shared_memory"] = False
    hw["static_inventory"]["accelerators"]["gpus"].append(dict(gpu))
    assert cuda_portable_facts(hw) is None
    assert not valid_portable_requirements({**_portable(), "cuda_device": {"compute_capability": True}})


def test_cuda_live_facts_bind_the_leased_uuid(monkeypatch):
    import os
    import subprocess
    from types import SimpleNamespace

    owner = cuda.CudaPreprocessingOwner.__new__(cuda.CudaPreprocessingOwner)
    owner.gpu_identity = cuda.gpu_capacity_identity("GPU-12345678")
    monkeypatch.setattr(cuda.shutil, "which", lambda _: "nvidia-smi")
    output = ["GPU-12345678, 12.0, 8192"]
    monkeypatch.setattr(cuda, "os", SimpleNamespace(name="nt", path=os.path))
    monkeypatch.setattr(cuda, "subprocess", SimpleNamespace(
        run=lambda *a, **k: SimpleNamespace(stdout=output[0]), CREATE_NO_WINDOW=0,
        SubprocessError=subprocess.SubprocessError))
    facts = _portable()["cuda_device"]
    assert owner.portable_device_matches(facts)
    output[0] = "GPU-87654321, 12.0, 8192"
    assert not owner.portable_device_matches(facts)
    output[0] = "GPU-12345678, 12.0, 8191"
    assert not owner.portable_device_matches(facts)


@pytest.mark.parametrize("allocation_bytes", [0, 1024**2])
def test_cuda_campaign_requires_native_owner_and_positive_allocation(tmp_path, monkeypatch, allocation_bytes):
    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "qwen-cuda-short-q4-dflash2-n7")
    cases = [{"id": "case1", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    spec = {"role": "preprocessing", "workload": {"suite_id": "fixture",
            "data_sha256": _digest({"cases": cases, "output_schema": schema})},
            "seed": 7, "methodology": {"id": METHOD}, "config": candidate["recipe"]}
    arms = {"baseline": {"candidate": candidate, "spec": spec},
            "candidate": {"candidate": candidate, "spec": {**spec, "config": {
                "threads": candidate["recipe"]["threads"] + 1}}}}
    args = {"cases": cases, "output_schema": schema, "hardware_sha256": "a" * 64, "repetitions": 3}
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(campaign, "_key", lambda *_a, **_kw: key)
    monkeypatch.setattr(campaign, "_observed_portable_requirements", lambda _h, *, cuda: _portable() if cuda else {})

    class FakeCuda:
        def portable_device_matches(self, facts):
            return facts == _portable()["cuda_device"]

        def close(self):
            return True

    monkeypatch.setattr(cuda, "CudaPreprocessingOwner", FakeCuda)
    owner = FakeCuda()
    allocation = [allocation_bytes]
    def compare(_owner, _arms, **_kwargs):
        from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
        measurements = {arm: {"experiment_id": canonical_experiment_identity(v["candidate"], v["spec"]),
                        "peak_vram_bytes": allocation[0]} for arm, v in arms.items()}
        return {"cleanup_confirmed": True, "measurements": measurements,
                "evaluation": {"cases": {arm: [{"complete": True, "schema_pass": True}] for arm in arms}}}
    monkeypatch.setattr(campaign, "run_recipe_preprocessing_comparison", compare)
    identity = campaign.preprocessing_campaign_identity(arms, **args)
    with pytest.raises(ValueError, match="native_owner_required"):
        campaign.run_preprocessing_campaign(tmp_path, object(), arms, authorized_campaign_id=identity, **args)
    if not allocation_bytes:
        with pytest.raises(ValueError, match="placement_unconfirmed"):
            campaign.run_preprocessing_campaign(tmp_path, owner, arms, authorized_campaign_id=identity, **args)
    else:
        result = campaign.run_preprocessing_campaign(tmp_path, owner, arms, authorized_campaign_id=identity, **args)
        assert len(result["receipt_sha256"]) == 3
        _, rows, _, portable = campaign._campaign_evidence(tmp_path, arms, **args)
        assert portable == _portable()
        assert rows["candidate"][0]["peak_vram_mib"] == 1
        assert rows["baseline"][0]["physical_device_placement"] is True
        assert result["activation_authorized"] is False
