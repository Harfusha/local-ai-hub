import hashlib
import json

import pytest

from local_ai_hub import config, state_paths
from local_ai_hub import recipe_preprocessing_activation as activation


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
