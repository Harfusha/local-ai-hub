from pathlib import Path

import pytest

def test_api_local_plan_uses_only_operator_config(tmp_path, monkeypatch):
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub import state_paths

    seen = {}
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda config, create: tmp_path)
    def plan(state_dir, role, **kwargs):
        seen.update(kwargs)
        return {"plan": {"profile_id": "fixture"}}
    monkeypatch.setattr(installation, "plan_local_qualified_stock_installation", plan)
    result = build_recipe_discovery_response(
        {"local_qualified_install_plan": True, "role": "embedding"},
        config={"recipe_discovery": {"trusted_public_keys": ["operator-key"]}},
    )
    assert result["plan"]["profile_id"] == "fixture"
    assert seen["trusted_public_keys"] == ("operator-key",)
    with pytest.raises(ValueError, match="request_invalid"):
        build_recipe_discovery_response(
            {"local_qualified_install_plan": True, "role": "embedding", "hardware": {}}, config={},
        )


from local_ai_hub import recipe_stock_installation as installation
from local_ai_hub.selected_pack_installer import PortablePackError


def snapshot():
    return {
        "static_capabilities": {
            "os": "Windows", "architecture": "AMD64",
            "installed_physical_ram_bytes": 32 * 1024**3,
        },
        "capabilities": {"cpu": True, "cuda": True},
        "available_resources": {"ram_mib": 1024},
    }


def test_local_plan_uses_ceiling_and_never_invents_gpu_attestation(tmp_path, monkeypatch):
    seen = {}

    def select(state_dir, role, **kwargs):
        seen.update(kwargs)
        assert state_dir == tmp_path
        assert role == "embedding"
        return {"plan_sha256": "digest"}

    monkeypatch.setattr(installation, "plan_qualified_stock_installation", select)
    result = installation.plan_local_qualified_stock_installation(
        tmp_path, "embedding", hardware_detector=snapshot,
    )
    assert seen["hardware_ceiling"] == {"ram_mib": 32768}
    assert seen["hardware"]["available_resources"]["ram_mib"] == 1024
    assert seen["actual_capabilities"] == [{
        "platform": "windows", "architecture": "x86_64", "backend": "cpu",
        "vendor": "cpu", "family": "x86_64", "driver_major": None,
    }]
    assert result["execution_performed"] is False
    assert result["accelerator_attestation"] == "not_established"


@pytest.mark.parametrize("gpu_count,expected_cuda", [(1, True), (2, False)])
def test_local_plan_normalizes_only_unambiguous_cuda_inventory(tmp_path, monkeypatch, gpu_count, expected_cuda):
    seen = {}
    gpu = {"vendor": "nvidia", "backend": "cuda", "compute_cap": 12.0, "driver": "591.44"}
    inventory = {"platform": "win32", "arch": "AMD64", "gpus": [dict(gpu) for _ in range(gpu_count)]}
    def select(state_dir, role, **kwargs):
        seen.update(kwargs)
        return {}
    monkeypatch.setattr(installation, "plan_qualified_stock_installation", select)
    result = installation.plan_local_qualified_stock_installation(
        tmp_path, "embedding", hardware_detector=snapshot, inventory_detector=lambda: inventory,
    )
    cuda = [item for item in seen["actual_capabilities"] if item["backend"] == "cuda"]
    match = result["accelerator_compatibility"]["nomic-cuda-batch64-t2"]
    assert match["runtime_binding_verified"] is False
    assert match["reason"] == ("cuda_hardware_matches" if expected_cuda else "device_selection_required")
    assert bool(cuda) is expected_cuda
    if cuda:
        assert cuda[0]["driver_major"] == 591
        assert cuda[0]["family"] == "blackwell"
        assert result["accelerator_attestation"] == "device_inventory_only"


@pytest.mark.parametrize("ram", [None, 0, True, "34359738368"])
def test_missing_or_invalid_physical_ceiling_fails_closed(tmp_path, ram):
    hardware = snapshot()
    hardware["static_capabilities"]["installed_physical_ram_bytes"] = ram
    with pytest.raises(PortablePackError, match="ceiling_unreported"):
        installation.plan_local_qualified_stock_installation(
            tmp_path, "embedding", hardware_detector=lambda: hardware,
        )


def test_rollback_requires_exact_revision_and_stops_on_uncertainty(tmp_path):
    import hashlib
    from dataclasses import replace
    from local_ai_hub import selected_pack_installer as packs

    state = tmp_path / "state"
    model_root, runtime_root = tmp_path / "models", tmp_path / "runtime"
    model_root.mkdir()
    runtime_root.mkdir()
    stage = packs.PortableStageReceipt(
        packs.PORTABLE_SCHEMA, "0" * 64, "a" * 64, "b" * 64, "fixture", (), "previous",
    )
    stage_body = {k: v for k, v in packs._stage_receipt_body(stage).items() if k != "schema"}
    stage = replace(stage, stage_id=hashlib.sha256(packs._canonical(stage_body)).hexdigest())
    stage_raw, stage_sha = packs.serialize_stage_receipt(stage)
    installation._record_evidence(state, "stage", stage_raw, stage_sha)
    receipt = packs.ManagedInstallReceipt(
        packs.MANAGED_INSTALL_SCHEMA, "0" * 64, stage_sha, stage.manifest_sha256, "fixture",
        {"model_id": "m", "runtime_id": "r", "recipe_id": "p"}, "previous", "active", {"status": "passed"},
    )
    receipt = replace(receipt, install_id=hashlib.sha256(
        packs._canonical(packs._managed_receipt_body(receipt))).hexdigest())
    raw, digest = packs.serialize_managed_install_receipt(receipt)
    installation._record_evidence(state, "install", raw, digest)
    calls, active = [], ["active"]

    def restore(revision):
        calls.append("restore")
        active[0] = revision
        return True

    def unregister(refs):
        calls.append("unregister")
        return False

    options = dict(rollback_authorized=True, model_root=str(model_root), runtime_root=str(runtime_root),
                   owner_idle=lambda: True, current_active_revision=lambda: active[0],
                   restore_active=restore, unregister=unregister)
    with pytest.raises(PortablePackError, match="authorization_required"):
        installation.rollback_qualified_stock_installation(state, digest, **{**options, "rollback_authorized": False})
    active[0] = "another-owner"
    with pytest.raises(PortablePackError, match="revision_conflict"):
        installation.rollback_qualified_stock_installation(state, digest, **options)
    assert calls == []
    active[0] = "active"
    with pytest.raises(installation.QualifiedRollbackUnconfirmed) as error:
        installation.rollback_qualified_stock_installation(state, digest, **options)
    assert error.value.phase == "unregister"
    assert calls == ["restore", "unregister"]
    assert active[0] == "previous"
    assert (state / "recipe-installation-evidence" / ("stage-" + stage_sha + ".json")).exists()
    # Independent successful owner fixture, after restoring its initial state.
    active[0] = "active"
    calls.clear()
    def unregister_confirmed(refs):
        calls.append("unregister")
        return refs == receipt.registry_refs
    result = installation.rollback_qualified_stock_installation(
        state, digest, **{**options, "unregister": unregister_confirmed},
    )
    assert result["status"] == "rolled_back"
    assert result["restored_revision"] == "previous"
    assert calls == ["restore", "unregister"]


def test_evidence_is_content_addressed_and_rejects_conflicts(tmp_path):
    import hashlib

    raw = b'{"stage":"fixture"}'
    digest = hashlib.sha256(raw).hexdigest()
    path = installation._record_evidence(tmp_path, "stage", raw, digest)
    assert path.read_bytes() == raw
    assert installation._record_evidence(tmp_path, "stage", raw, digest) == path
    with pytest.raises(PortablePackError, match="evidence_invalid"):
        installation._record_evidence(tmp_path, "stage", raw, "0" * 64)
    path.write_bytes(b"corrupted")
    with pytest.raises(PortablePackError, match="evidence_collision"):
        installation._record_evidence(tmp_path, "stage", raw, digest)


def test_native_smoke_uses_only_unique_pinned_runtime_member(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import managed_stock_smoke, selected_stock_packs
    from local_ai_hub.recipe_cpu_smoke_admission import CpuStockSmokeAdmission

    profile_id = "nomic-notebook-cpu-batch8-t4"
    manifest_sha256 = "b" * 64
    digest = selected_stock_packs._profile(profile_id)["runtime"]["executable_sha256"]
    executable = SimpleNamespace(kind="runtime", sha256=digest, destination="pinned-server")
    model = SimpleNamespace(kind="model", sha256=digest, destination="not-a-runtime")
    stage = SimpleNamespace(profile_id=profile_id, manifest_sha256=manifest_sha256,
                            members=[model, executable])
    calls = []
    admitted = []

    def factory(path):
        calls.append(path)
        return lambda received, timeout: {"stage": received, "timeout": timeout}

    def admitted_run(_admission, runner, received, timeout):
        admitted.append((runner, received, timeout))
        return {"stage": received, "timeout": timeout}

    admission = CpuStockSmokeAdmission(
        scheduler=object(), profile_id=profile_id, manifest_sha256=manifest_sha256,
        required_memory_bytes=1, cpu_threads=1, authority_current=lambda: True,
    )
    monkeypatch.setattr(managed_stock_smoke, "create_selected_stock_pack_smoke", factory)
    monkeypatch.setattr(CpuStockSmokeAdmission, "run", admitted_run)
    assert installation.smoke_staged_qualified_stock_pack(
        stage, 17, cpu_admission=admission,
    ) == {"stage": stage, "timeout": 17}
    assert calls == ["pinned-server"]
    assert admitted[0][1:] == (admitted[0][0], stage, 17)[1:]
    stage.members.append(executable)
    with pytest.raises(PortablePackError, match="executable_invalid"):
        installation.smoke_staged_qualified_stock_pack(stage, 17, cpu_admission=admission)
    assert calls == ["pinned-server"]


def test_relative_state_dir_rejected_before_detection():
    with pytest.raises(PortablePackError, match="state_dir_invalid"):
        installation.plan_local_qualified_stock_installation(
            Path("relative"), "embedding", hardware_detector=lambda: pytest.fail("unexpected probe"),
        )
