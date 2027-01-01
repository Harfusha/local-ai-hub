import hashlib
import json

import pytest

from local_ai_hub import config, state_paths
from local_ai_hub import recipe_preprocessing_activation as activation


def test_policy_is_bound_to_preview_and_revalidated_at_runtime(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import qualified_preprocessing_runtime as runtime

    config_path = tmp_path / "hub.toml"
    config_path.write_text("# fixture", encoding="utf-8")
    policy = {"priority": ["speed"], "quality_floor": 0.9, "comparison_key": None}
    seen = []
    plan = {"plan_sha256": "a" * 64, "profile_id": "gemma-cpu-short-4k",
            "actual_capability": {}, "selection_policy": policy}
    hardware = {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}

    def select(*_args, **kwargs):
        seen.append(kwargs.get("selection_policy"))
        return {"plan": plan, "hardware_evidence": hardware}

    def binding(*_args, **kwargs):
        assert kwargs["selection_policy"] == policy
        return {"qualified_version": "b" * 64, "recipe_sha256": "c" * 64}

    monkeypatch.setattr(config, "runtime_override_revision", lambda _: "d" * 64)
    monkeypatch.setattr(config, "load_config", lambda *a, **k: {
        "preprocessing": {"model": activation.stock._profile(plan["profile_id"])["model"]}})
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(activation, "plan_local_qualified_stock_installation", select)
    monkeypatch.setattr(activation, "preprocessing_install_binding", binding)
    projection = activation.preview_preprocessing_activation(
        config_path, tmp_path, expected_plan_sha256="a" * 64, install_receipt_sha256="e" * 64,
        memory_limit_mib=1024, selection_policy=policy,
    )
    marker = projection["desired_sections"]["preprocessing"]["qualified_cpu_recipe"]
    persisted_policy = {"priority": ["speed"], "quality_floor": 0.9}
    assert marker["selection_policy"] == persisted_policy
    import tomllib
    assert tomllib.loads(config._dump_toml_tables({"preprocessing": {"qualified_cpu_recipe": marker}}))[
        "preprocessing"]["qualified_cpu_recipe"] == marker
    import local_ai_hub.recipe_stock_installation as installation
    monkeypatch.setattr(installation, "plan_local_qualified_stock_installation", select)

    def owner(**kwargs):
        assert kwargs["selection_policy"] == persisted_policy
        return SimpleNamespace(_candidate={"recipe": {}}, start=lambda: True)

    monkeypatch.setattr(runtime, "QualifiedPreprocessingOwner", owner)
    bridge = runtime.QualifiedPreprocessingRuntime(
        {"preprocessing": {"qualified_cpu_recipe": marker}}, activation.stock._profile(plan["profile_id"])["model"],
        scheduler=object(), authority_current=lambda: True,
    )
    assert bridge.ensure_running()
    assert seen == [policy, persisted_policy]
    plan["profile_id"] = "qwen-cuda-short-q4-dflash2-n7"
    with pytest.raises(ValueError, match="plan_or_model_mismatch"):
        activation.preview_preprocessing_activation(
            config_path, tmp_path, expected_plan_sha256="a" * 64, install_receipt_sha256="e" * 64,
            memory_limit_mib=1024, selection_policy=policy,
        )


def test_preview_apply_and_revision_bound_rollback(tmp_path, monkeypatch):
    path = tmp_path / "hub.toml"
    path.write_text("# fixture", encoding="utf-8")
    target = tmp_path / "overrides.json"
    target.write_bytes(b"{}")
    def revision(_):
        return hashlib.sha256(target.read_bytes()).hexdigest()
    def load(*_a, **_kw):
        return {"preprocessing": {"model": "gemma4:e2b-it-qat-q4_0", **json.loads(target.read_bytes()).get("preprocessing", {})}}
    def save(_path, value, *, expected_revision, replace):
        assert expected_revision == revision(_path) and replace
        target.write_text(json.dumps(value), encoding="utf-8")
    def restore(_path, value, *, expected_revision):
        assert expected_revision == revision(_path)
        target.write_bytes(value)
    monkeypatch.setattr(config, "runtime_override_path", lambda _: target)
    monkeypatch.setattr(config, "runtime_override_revision", revision)
    monkeypatch.setattr(config, "runtime_override_snapshot", lambda p: (json.loads(target.read_bytes()), revision(p)))
    monkeypatch.setattr(config, "load_config", load)
    monkeypatch.setattr(config, "save_runtime_overrides", save)
    monkeypatch.setattr(config, "restore_runtime_override_bytes", restore)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(activation, "plan_local_qualified_stock_installation", lambda *_a, **_k: {
        "plan": {"plan_sha256": "a" * 64, "profile_id": "gemma-cpu-short-4k", "actual_capability": {}},
        "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}})
    monkeypatch.setattr(activation, "preprocessing_install_binding", lambda *_a, **_k: {
        "qualified_version": "b" * 64, "recipe_sha256": "c" * 64})
    args = dict(expected_plan_sha256="a" * 64, install_receipt_sha256="d" * 64, memory_limit_mib=4096)
    projection = activation.preview_preprocessing_activation(path, tmp_path, **args)
    assert target.read_bytes() == b"{}" and not projection["runtime_active"]
    with pytest.raises(ValueError, match="authority_lost"):
        activation.apply_preprocessing_activation(path, tmp_path, **args,
            expected_projection_sha256=projection["projection_sha256"], settings_write_authorized=True,
            authority_current=lambda: False)
    assert target.read_bytes() == b"{}"
    with pytest.raises(ValueError, match="authorization_required"):
        activation.apply_preprocessing_activation(path, tmp_path, **args,
            expected_projection_sha256=projection["projection_sha256"], settings_write_authorized=False)
    receipt = activation.apply_preprocessing_activation(path, tmp_path, **args,
        expected_projection_sha256=projection["projection_sha256"], settings_write_authorized=True)
    assert json.loads(target.read_bytes())["preprocessing"]["qualified_cpu_recipe"]["memory_limit_mib"] == 4096
    other = tmp_path / "other.toml"
    other.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="receipt_config_mismatch"):
        activation.rollback_preprocessing_activation(other, receipt, settings_write_authorized=True)
    assert activation.rollback_preprocessing_activation(path, receipt, settings_write_authorized=True)["status"] == "settings_restored"
    assert target.read_bytes() == b"{}"
    with pytest.raises(ValueError, match="rollback_changed"):
        activation.rollback_preprocessing_activation(path, receipt, settings_write_authorized=True)
    with pytest.raises(ValueError, match="plan_or_model_mismatch"):
        activation.preview_preprocessing_activation(path, tmp_path, **{**args, "memory_limit_mib": 9000})


def test_real_runtime_override_round_trip(tmp_path, monkeypatch):
    path = tmp_path / "hub.toml"
    path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n[preprocessing]\nmodel = "gemma4:e2b-it-qat-q4_0"\n', encoding="utf-8")
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(activation, "plan_local_qualified_stock_installation", lambda *_a, **_k: {
        "plan": {"plan_sha256": "a" * 64, "profile_id": "gemma-cpu-short-4k", "actual_capability": {}},
        "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}})
    monkeypatch.setattr(activation, "preprocessing_install_binding", lambda *_a, **_k: {
        "qualified_version": "b" * 64, "recipe_sha256": "c" * 64})
    args = dict(expected_plan_sha256="a" * 64, install_receipt_sha256="d" * 64, memory_limit_mib=4096)
    projection = activation.preview_preprocessing_activation(path, tmp_path, **args)
    receipt = activation.apply_preprocessing_activation(path, tmp_path, **args,
        expected_projection_sha256=projection["projection_sha256"], settings_write_authorized=True)
    effective = config.load_config(path, probe_hardware=False, include_capability_evidence=False)
    assert effective["preprocessing"]["qualified_cpu_recipe"]["memory_limit_mib"] == 4096
    assert activation.rollback_preprocessing_activation(path, receipt, settings_write_authorized=True)["status"] == "settings_restored"
    assert config.load_config(path, probe_hardware=False, include_capability_evidence=False)["preprocessing"].get("qualified_cpu_recipe") is None
