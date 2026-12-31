from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub import selected_pack_installer as install


def _fixture(monkeypatch, tmp_path: Path):
    model = b"selected model fixture"
    draft = b"selected draft fixture"
    runtime = b"runtime fixture"
    runtime_rows = [("llama-server.exe", len(runtime), hashlib.sha256(runtime).hexdigest())]
    profile = {
        "profile_id": "qwen-cuda-short-q4-dflash2-n7",
        "model": "selected-test-model",
        "role": "preprocessing",
        "scope": "file_card",
        "artifacts": [
            {"filename": "target.gguf", "size_bytes": len(model), "sha256": hashlib.sha256(model).hexdigest()},
            {"filename": "draft.gguf", "size_bytes": len(draft), "sha256": hashlib.sha256(draft).hexdigest()},
        ],
        "runtime": {
            "runtime_artifact_sha256": install.stock._digest(runtime_rows),
            "executable_sha256": hashlib.sha256(runtime).hexdigest(),
            "version": "test-runtime",
            "accelerator": "cuda",
            "revision": "a" * 40,
        },
        "runtime_files": runtime_rows,
        "route_settings": {"context_length": 4096, "spec_type": "dflash2"},
        "execution": {"exclusive_admission_required": True},
    }
    monkeypatch.setattr(install.stock, "_profile", lambda _profile_id: profile)
    capability = {
        "platform": "windows", "architecture": "amd64", "backend": "cuda",
        "vendor": "nvidia", "family": "blackwell", "driver_min_major": 580,
        "runtime_revision": "a" * 40,
    }
    actual_capability = {
        "platform": "Windows", "architecture": "x64", "backend": "CUDA",
        "vendor": "NVIDIA", "family": "blackwell", "driver_major": 590,
        "runtime_revision": "a" * 40,
    }
    pack = install.compose_portable_stock_pack(profile["profile_id"], capability=capability)
    blobs = {"target.gguf": model, "draft.gguf": draft, "llama-server.exe": runtime}
    source_locations = {}
    for name, blob in blobs.items():
        source = tmp_path / "source" / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(blob)
        kind = "runtime" if name == "llama-server.exe" else "model"
        source_locations[f"{kind}:{name}"] = str(source)
    return pack, actual_capability, source_locations


def _install(monkeypatch, tmp_path: Path, **callbacks):
    pack, actual, sources = _fixture(monkeypatch, tmp_path)
    options = {
        "owner_idle": lambda: True,
        "smoke": lambda _stage, _budget: {"status": "passed", "method": "fixture"},
        "register": lambda _stage: {
            "model_id": "model@test", "runtime_id": "runtime@test", "recipe_id": "recipe@test",
        },
        "unregister": lambda _refs: True,
        "activate": lambda _refs, _prior: "active-after",
        "restore_active": lambda _prior: True,
    }
    options.update(callbacks)
    return install.install_managed_stock_pack(
        pack.manifest_bytes,
        expected_sha256=pack.manifest_sha256,
        profile_id=pack.profile_id,
        actual_capability=actual,
        source_locations=sources,
        model_root=str(tmp_path / "central-models"),
        runtime_root=str(tmp_path / "runtimes"),
        prior_active_revision="active-before",
        **options,
    )


def test_install_smokes_verified_stage_before_registry_registration(monkeypatch, tmp_path):
    calls = []

    def smoke(stage, timeout_seconds):
        calls.append("smoke")
        assert timeout_seconds == 7
        assert stage.members
        assert all(Path(member.destination).is_file() for member in stage.members)
        return {"status": "passed", "method": "native-smoke-fixture"}

    def register(stage):
        calls.append("register")
        assert all(Path(member.destination).is_file() for member in stage.members)
        return {"model_id": "model@test", "runtime_id": "runtime@test", "recipe_id": "recipe@test"}

    _install(monkeypatch, tmp_path, smoke=smoke, register=register,
             smoke_timeout_seconds=7)

    assert calls == ["smoke", "register"]


def test_install_activation_failure_restores_prior_and_rolls_back_stage(monkeypatch, tmp_path):
    calls = []
    active_revision = "active-before"

    def activate(_refs, prior):
        calls.append(("activate", prior))
        raise RuntimeError("activation failed")

    def restore(prior):
        nonlocal active_revision
        calls.append(("restore", prior))
        active_revision = prior
        return True

    def unregister(_refs):
        calls.append(("unregister", None))
        return True

    pack, actual, sources = _fixture(monkeypatch, tmp_path)
    with pytest.raises(install.ManagedInstallError) as error:
        install.install_managed_stock_pack(
            pack.manifest_bytes,
            expected_sha256=pack.manifest_sha256,
            profile_id=pack.profile_id,
            actual_capability=actual,
            source_locations=sources,
            model_root=str(tmp_path / "central-models"),
            runtime_root=str(tmp_path / "runtimes"),
            prior_active_revision=active_revision,
            owner_idle=lambda: True,
            smoke=lambda _stage, _budget: {"status": "passed"},
            register=lambda _stage: {
                "model_id": "model@test", "runtime_id": "runtime@test", "recipe_id": "recipe@test",
            },
            unregister=unregister,
            activate=activate,
            restore_active=restore,
        )

    assert calls == [("activate", "active-before"), ("restore", "active-before"), ("unregister", None)]
    assert active_revision == "active-before"
    assert error.value.compensation_complete is True
    assert error.value.rollback_error is None
    assert not list((tmp_path / "central-models").glob("*"))
    assert not list((tmp_path / "runtimes").glob("*"))


def test_install_keeps_registry_and_stage_when_prior_activation_restore_fails(monkeypatch, tmp_path):
    calls = []
    pack, actual, sources = _fixture(monkeypatch, tmp_path)

    def activate(_refs, _prior):
        calls.append("activate")
        raise RuntimeError("activation state unknown")

    def restore(prior):
        calls.append(("restore", prior))
        return False

    def unregister(_refs):
        calls.append("unregister")
        return True

    with pytest.raises(install.ManagedInstallError) as error:
        install.install_managed_stock_pack(
            pack.manifest_bytes,
            expected_sha256=pack.manifest_sha256,
            profile_id=pack.profile_id,
            actual_capability=actual,
            source_locations=sources,
            model_root=str(tmp_path / "central-models"),
            runtime_root=str(tmp_path / "runtimes"),
            prior_active_revision="active-before",
            owner_idle=lambda: True,
            smoke=lambda _stage, _budget: {"status": "passed"},
            register=lambda _stage: {
                "model_id": "model@test", "runtime_id": "runtime@test", "recipe_id": "recipe@test",
            },
            unregister=unregister,
            activate=activate,
            restore_active=restore,
        )

    assert calls == ["activate", ("restore", "active-before")]
    assert error.value.compensation_complete is False
    assert "registry_retained_activation_unresolved" in (error.value.rollback_error or "")
    assert len(list((tmp_path / "central-models").glob("*"))) == 2
    assert len(list((tmp_path / "runtimes").glob("*"))) == 1


def test_managed_receipt_keeps_exact_ids_revisions_and_callback_record(monkeypatch, tmp_path):
    receipt = _install(monkeypatch, tmp_path)

    raw, receipt_sha = install.serialize_managed_install_receipt(receipt)
    value = json.loads(raw)

    assert value["schema"] == install.MANAGED_INSTALL_SCHEMA
    assert value["profile_id"] == "qwen-cuda-short-q4-dflash2-n7"
    assert value["registry_refs"] == {
        "model_id": "model@test", "runtime_id": "runtime@test", "recipe_id": "recipe@test",
    }
    assert value["prior_active_revision"] == "active-before"
    assert value["active_revision"] == "active-after"
    assert value["smoke_record"] == {"status": "passed", "method": "fixture"}
    assert hashlib.sha256(raw).hexdigest() == receipt_sha
    assert len(value["stage_receipt_sha256"]) == 64
