import hashlib

import pytest

from local_ai_hub.config import (
    ConfigError, RuntimeOverrideConflict, restore_runtime_override_bytes,
    runtime_override_path, runtime_override_revision, save_runtime_overrides,
)


def test_replace_and_restore_exact_override_generation(tmp_path):
    config = tmp_path / "config.toml"
    target = runtime_override_path(config)
    original = b'# original formatting\n[local_ai_hub]\nconfig_schema_version = 1\n[models]\nold = "value"\n'
    target.write_bytes(original)
    revision = hashlib.sha256(original).hexdigest()
    replacement = {"local_ai_hub": {"config_schema_version": 1}, "models": {"new": "value"}}
    with pytest.raises(ConfigError):
        save_runtime_overrides(config, replacement, replace=True)
    save_runtime_overrides(config, replacement, replace=True, expected_revision=revision)
    written = runtime_override_revision(config)
    assert b"old" not in target.read_bytes()
    with pytest.raises(RuntimeOverrideConflict):
        restore_runtime_override_bytes(config, original, expected_revision=revision)
    restore_runtime_override_bytes(config, original, expected_revision=written)
    assert target.read_bytes() == original


def test_restore_missing_generation_removes_only_owned_override(tmp_path):
    config = tmp_path / "config.toml"
    initial = runtime_override_revision(config)
    save_runtime_overrides(config, {"models": {"new": "value"}}, expected_revision=initial)
    written = runtime_override_revision(config)
    restore_runtime_override_bytes(config, b"", expected_revision=written)
    assert not runtime_override_path(config).exists()
