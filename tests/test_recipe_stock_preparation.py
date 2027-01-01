from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_stock_preparation as prep


@pytest.fixture
def setup_preparation(tmp_path, monkeypatch):
    from local_ai_hub import (http_server, operational_mode, recipe_stock_staging,
                              recipe_stock_installation, recipe_staged_stock_smoke,
                              recipe_cpu_smoke_admission, selected_pack_installer)

    model_root, runtime_root = tmp_path / "models", tmp_path / "runtime"
    model_root.mkdir()
    runtime_root.mkdir()
    model, runtime = model_root / "model", runtime_root / "runtime"
    model.write_bytes(b"model")
    runtime.write_bytes(b"runtime")
    stage = SimpleNamespace(members=[
        SimpleNamespace(kind="model", destination=str(model)),
        SimpleNamespace(kind="runtime", destination=str(runtime)),
    ])
    mode, events = object(), []
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: mode)
    monkeypatch.setattr(selected_pack_installer, "selected_stock_recipe_candidates",
                        lambda _: [{"id": "cpu", "recipe": {"threads": 4}}])
    monkeypatch.setattr(selected_pack_installer, "parse_stage_receipt", lambda *a, **k: stage)
    monkeypatch.setattr(recipe_stock_installation, "_read_evidence", lambda *a: b"stage")
    def stage_pack(*a, **kw):
        events.append("stage")
        return {"stage_receipt_sha256": "b" * 64, "activation_authorized": False}
    monkeypatch.setattr(recipe_stock_staging, "stage_local_qualified_stock_recipe", stage_pack)
    monkeypatch.setattr(recipe_cpu_smoke_admission, "CpuStockSmokeAdmission", lambda **kw: kw)
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda registry, run, payload, **kw: run(payload, cancel_event=SimpleNamespace(is_set=lambda: False)))
    def smoke(*a, **kw):
        assert kw["authority_current"]() and kw["cpu_admission"]["cpu_threads"] == 4
        assert kw["model_root"] == model_root and kw["runtime_root"] == runtime_root
        events.append("smoke")
        return {"status": "native_smoke_passed", "smoke_receipt_sha256": "c" * 64}
    monkeypatch.setattr(recipe_staged_stock_smoke, "run_staged_stock_smoke", smoke)
    args = dict(local={"plan": {"profile_id": "cpu", "plan_sha256": "a" * 64,
                              "manifest_sha256": "d" * 64, "actual_capability": {"backend": "cpu"}},
                       "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 8192 * 1024**2}}},
                expected_plan_sha256="a" * 64, artifact_store_root=tmp_path / "cas",
                model_root=model_root, runtime_root=runtime_root, staging_authorized=True,
                smoke_authorized=True, downloads_authorized=False,
                memory_limit_mib=1024, vram_budget_mib=None, trusted_public_keys=(),
                selection_policy=None, scheduler=object(), mode=mode,
                expiry=datetime.now(timezone.utc) + timedelta(minutes=5), connection=object())
    return args, events


def test_prepare_stages_then_smokes_without_activation(tmp_path, setup_preparation):
    args, events = setup_preparation
    result = prep.prepare_qualified_stock_recipe(tmp_path, "embedding", **args)
    assert events == ["stage", "smoke"]
    assert result["status"] == "native_smoke_passed" and result["smoke_receipt_sha256"] == "c" * 64
    assert result["activation_authorized"] is False and result["runtime_active"] is False


def test_prepare_uses_selected_variant_thread_budget(tmp_path, setup_preparation, monkeypatch):
    from local_ai_hub import recipe_staged_stock_smoke

    args, events = setup_preparation
    args["local"]["plan"]["recipe"] = {"threads": 2}
    def smoke(*a, **kw):
        assert kw["cpu_admission"]["cpu_threads"] == 2
        events.append("variant_smoke")
        return {"status": "native_smoke_passed", "smoke_receipt_sha256": "c" * 64}
    monkeypatch.setattr(recipe_staged_stock_smoke, "run_staged_stock_smoke", smoke)
    result = prep.prepare_qualified_stock_recipe(tmp_path, "embedding", **args)
    assert events == ["stage", "variant_smoke"] and result["runtime_active"] is False


def test_preprocessing_uses_its_signed_smoke_owner(tmp_path, setup_preparation, monkeypatch):
    from local_ai_hub import recipe_preprocessing_smoke, selected_pack_installer

    args, events = setup_preparation
    args["local"]["plan"]["profile_id"] = "gemma-cpu-short-4k"
    monkeypatch.setattr(selected_pack_installer, "selected_stock_recipe_candidates",
                        lambda role: [{"id": "gemma-cpu-short-4k", "recipe": {"threads": 4}}])
    def smoke(*a, **kw):
        assert kw["authority_current"]() and kw["smoke_authorized"] is True
        assert kw["memory_limit_mib"] == 1024 and kw["scheduler"] is args["scheduler"]
        events.append("preprocessing_smoke")
        return {"status": "pending_runtime_verification", "install_receipt_sha256": "c" * 64}
    monkeypatch.setattr(recipe_preprocessing_smoke, "run_staged_preprocessing_smoke", smoke)
    result = prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args)
    assert events == ["stage", "preprocessing_smoke"]
    assert result["status"] == "pending_runtime_verification" and result["smoke_performed"]
    assert result["activation_authorized"] is False
    events.clear()
    args["local"]["plan"]["actual_capability"]["backend"] = "cuda"
    with pytest.raises(ValueError, match="plan_or_budget_invalid"):
        prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args)
    assert events == []


def test_cuda_preprocessing_uses_fresh_device_admission(tmp_path, setup_preparation, monkeypatch):
    from local_ai_hub import (recipe_preprocessing_smoke, recipe_staged_stock_smoke_http,
                              recipe_qualification_gate, selected_pack_installer)
    from local_ai_hub.recipe_cuda_preprocessing_owner import _PROFILES

    args, events = setup_preparation
    profile = sorted(_PROFILES)[0]
    args["local"]["plan"].update(profile_id=profile, actual_capability={"backend": "cuda"})
    args["vram_budget_mib"] = 2048
    monkeypatch.setattr(recipe_qualification_gate, "cuda_portable_facts",
                        lambda hardware: {"minimum_dedicated_vram_mib": 4096})
    monkeypatch.setattr(selected_pack_installer, "selected_stock_recipe_candidates",
                        lambda role: [{"id": profile, "recipe": {"threads": 4}}])
    def admission(scheduler, local, current, budget):
        assert scheduler is args["scheduler"] and current() and budget == 2048
        events.append("admission")
        return SimpleNamespace(gpu_identity="e" * 64)
    monkeypatch.setattr(recipe_staged_stock_smoke_http, "_cuda_admission", admission)
    def smoke(*a, **kw):
        assert kw["gpu_identity"] == "e" * 64 and kw["gpu_limit_mib"] == 2048
        events.append("cuda_smoke")
        return {"status": "pending_runtime_verification", "install_receipt_sha256": "c" * 64}
    monkeypatch.setattr(recipe_preprocessing_smoke, "run_staged_preprocessing_smoke", smoke)
    result = prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args)
    assert events == ["admission", "stage", "admission", "cuda_smoke"]
    assert result["status"] == "pending_runtime_verification" and not result["runtime_active"]
    events.clear()
    args["vram_budget_mib"] = None
    with pytest.raises(ValueError, match="plan_or_budget_invalid"):
        prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args)
    assert not events
    args["vram_budget_mib"] = 8192
    with pytest.raises(ValueError, match="plan_or_budget_invalid"):
        prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args)
    assert not events


def test_preprocessing_settings_write_is_revision_fenced(tmp_path, setup_preparation, monkeypatch):
    from local_ai_hub import config, recipe_preprocessing_activation as activation
    from local_ai_hub import recipe_preprocessing_smoke, selected_pack_installer

    args, events = setup_preparation
    args["local"]["plan"]["profile_id"] = "gemma-cpu-short-4k"
    monkeypatch.setattr(selected_pack_installer, "selected_stock_recipe_candidates",
                        lambda role: [{"id": "gemma-cpu-short-4k", "recipe": {"threads": 4}}])
    monkeypatch.setattr(recipe_preprocessing_smoke, "run_staged_preprocessing_smoke",
                        lambda *a, **k: {"status": "pending_runtime_verification", "install_receipt_sha256": "c" * 64})
    path = tmp_path / "config.toml"
    path.write_text("test", encoding="utf-8")
    revision = ["e" * 64]
    monkeypatch.setattr(config, "runtime_override_revision", lambda _: revision[0])
    def preview(*a, **kw):
        assert kw["install_receipt_sha256"] == "c" * 64
        return {"config_revision": revision[0], "projection_sha256": "f" * 64}
    def apply(*a, **kw):
        assert kw["settings_write_authorized"] is True and kw["expected_projection_sha256"] == "f" * 64
        events.append("apply")
        return {"status": "pending_activation"}
    monkeypatch.setattr(activation, "preview_preprocessing_activation", preview)
    monkeypatch.setattr(activation, "apply_preprocessing_activation", apply)
    options = dict(settings_write_authorized=True, config_path=path, expected_config_revision="e" * 64)
    with pytest.raises(ValueError, match="config_changed"):
        prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args,
                                            **{**options, "expected_config_revision": "a" * 64})
    assert events == []
    result = prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args, **options)
    assert events == ["stage", "apply"] and result["status"] == "settings_pending_activation"
    assert result["runtime_active"] is False
    events.clear()
    def changed_preview(*a, **kw):
        revision[0] = "d" * 64
        return preview(*a, **kw)
    monkeypatch.setattr(activation, "preview_preprocessing_activation", changed_preview)
    result = prep.prepare_qualified_stock_recipe(tmp_path, "preprocessing", **args, **options)
    assert events == ["stage"] and result["status"] == "settings_not_applied"
    assert result["install_receipt_sha256"] == "c" * 64


def test_failed_smoke_retains_stage_and_prevents_retry(tmp_path, setup_preparation, monkeypatch):
    from local_ai_hub import recipe_staged_stock_smoke
    args, events = setup_preparation
    def fail(*a, **kw):
        raise RuntimeError("unconfirmed")
    monkeypatch.setattr(recipe_staged_stock_smoke, "run_staged_stock_smoke", fail)
    result = prep.prepare_qualified_stock_recipe(tmp_path, "embedding", **args)
    assert events == ["stage"] and result["stage_receipt_sha256"] == "b" * 64
    assert result["do_not_retry"] and result["activation_authorized"] is False


def test_missing_consent_never_stages(tmp_path, setup_preparation):
    args, events = setup_preparation
    for flag in ("staging_authorized", "smoke_authorized"):
        with pytest.raises(ValueError, match="authorization_required"):
            prep.prepare_qualified_stock_recipe(tmp_path, "embedding", **{**args, flag: False})
    assert events == []


def test_invalid_budget_never_stages(tmp_path, setup_preparation):
    args, events = setup_preparation
    with pytest.raises(ValueError, match="plan_or_budget_invalid"):
        prep.prepare_qualified_stock_recipe(tmp_path, "embedding", **{**args, "memory_limit_mib": 100000})
    assert events == []
