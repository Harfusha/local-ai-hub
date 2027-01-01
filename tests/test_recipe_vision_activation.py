import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import config
from local_ai_hub import recipe_vision_activation as activation


def test_runtime_closure_requires_exact_files_and_bytes(tmp_path):
    root = tmp_path / "bin"
    root.mkdir()
    payload = b"pinned runtime"
    (root / "runner.dll").write_bytes(payload)
    member = SimpleNamespace(kind="runtime", destination="runner.dll", size_bytes=len(payload),
                             sha256=hashlib.sha256(payload).hexdigest())
    activation._verify_runtime(root, [member])
    (root / "extra.dll").write_bytes(b"extra")
    with pytest.raises(ValueError, match="roster_mismatch"):
        activation._verify_runtime(root, [member])
    (root / "extra.dll").unlink()
    (root / "runner.dll").write_bytes(b"PINNED RUNTIME")
    with pytest.raises(ValueError, match="digest_mismatch"):
        activation._verify_runtime(root, [member])


def test_preview_rejects_disabled_vision_feature(tmp_path, monkeypatch):
    from local_ai_hub import state_paths

    config_path = tmp_path / "hub.toml"
    config_path.write_text("[local_ai_hub]\\nconfig_schema_version = 1\\n", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(config, "runtime_override_revision", lambda _path: "a" * 64)
    monkeypatch.setattr(config, "load_config", lambda *_args, **_kwargs: {"features": {"vision": False}})
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_args, **_kwargs: state)

    with pytest.raises(ValueError, match="vision_disabled"):
        activation.preview_vision_activation(
            config_path, state, expected_plan_sha256="b" * 64, stage_receipt_sha256="c" * 64,
            smoke_receipt_sha256="d" * 64, vram_budget_mib=512,
        )


def test_revision_fenced_write_and_rollback(tmp_path, monkeypatch):
    path = tmp_path / "hub.toml"
    path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n', encoding="utf-8")
    target = tmp_path / "overrides.json"
    target.write_bytes(b"{}")
    def revision(_):
        return hashlib.sha256(target.read_bytes()).hexdigest()
    def load(*_args, **_kwargs):
        return {**json.loads(target.read_bytes()), "models": json.loads(target.read_bytes()).get("models", {})}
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
    projection = {"config_revision": revision(path), "projection_sha256": "a" * 64,
                  "desired_sections": {"models": {"vision": "test-vision"}}}
    monkeypatch.setattr(activation, "preview_vision_activation", lambda *a, **k: projection)
    with pytest.raises(ValueError, match="authorization_required"):
        activation.apply_vision_activation(path, tmp_path, expected_projection_sha256="a" * 64,
                                           settings_write_authorized=False)
    receipt = activation.apply_vision_activation(path, tmp_path, expected_projection_sha256="a" * 64,
                                                 settings_write_authorized=True)
    assert json.loads(target.read_bytes())["models"]["vision"] == "test-vision"
    assert receipt["runtime_active"] is False
    assert activation.rollback_vision_activation(path, receipt, settings_write_authorized=True)["status"] == "settings_restored"
    assert target.read_bytes() == b"{}"
    with pytest.raises(ValueError, match="rollback_changed"):
        activation.rollback_vision_activation(path, receipt, settings_write_authorized=True)
