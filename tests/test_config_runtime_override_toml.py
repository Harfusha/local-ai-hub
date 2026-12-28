from __future__ import annotations

import hashlib
import tomllib
import pytest
import local_ai_hub.config as config

from local_ai_hub.config import ConfigError, _dump_toml_tables, save_runtime_overrides


def test_dump_toml_tables_quotes_filename_keys_and_round_trips():
    overrides = {
        "laya": {
            "runtime": {
                "expected_sha256": {
                    "model.safetensors": "a" * 64,
                    "rl_agent_config.json": "b" * 64,
                    "config.json": "c" * 64,
                    "encoder/config.json": "d" * 64,
                    "tokenizer/tokenizer.json": "e" * 64,
                    "tokenizer/tokenizer_config.json": "f" * 64,
                }
            }
        }
    }

    serialized = _dump_toml_tables(overrides)

    assert tomllib.loads(serialized) == overrides


def test_save_runtime_overrides_preserves_quoted_filename_keys(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")
    runtime_path = tmp_path / "config.runtime.toml"
    original = {
        "local_ai_hub": {"config_schema_version": 1},
        "laya": {
            "runtime": {
                "expected_sha256": {
                    "model.safetensors": "a" * 64,
                    "rl_agent_config.json": "b" * 64,
                    "config.json": "c" * 64,
                    "encoder/config.json": "d" * 64,
                    "tokenizer/tokenizer.json": "e" * 64,
                    "tokenizer/tokenizer_config.json": "f" * 64,
                }
            }
        }
    }
    runtime_path.write_text(_dump_toml_tables(original), encoding="utf-8")

    save_runtime_overrides(config_path, {"telemetry": {"mode": "full"}})

    updated = tomllib.loads(runtime_path.read_text(encoding="utf-8"))
    assert updated["laya"] == original["laya"]
    assert updated["telemetry"] == {"mode": "full"}


def test_save_runtime_overrides_rejects_invalid_serialization_without_overwriting(tmp_path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")
    runtime_path = tmp_path / "config.runtime.toml"
    original = '[local_ai_hub]\nconfig_schema_version = 1\n[telemetry]\nmode = "minimal"\n'
    runtime_path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(config, "_dump_toml_tables", lambda _: '[telemetry]\nmode = "minimal"\ninvalid key = true\n')

    with pytest.raises(ConfigError, match="serialized runtime overrides are invalid TOML"):
        save_runtime_overrides(config_path, {"telemetry": {"mode": "full"}})

    assert runtime_path.read_text(encoding="utf-8") == original


def test_new_runtime_override_is_written_in_current_schema(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n', encoding="utf-8")

    runtime_path = save_runtime_overrides(config_path, {"telemetry": {"mode": "full"}})

    assert tomllib.loads(runtime_path.read_text(encoding="utf-8"))["local_ai_hub"] == {
        "config_schema_version": 1,
    }


@pytest.mark.parametrize("revision", [False, 1, [], {}])
def test_runtime_override_update_rejects_non_string_revision(tmp_path, revision):
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")

    with pytest.raises(ConfigError, match="revision is invalid"):
        save_runtime_overrides(config_path, {}, expected_revision=revision)


def test_runtime_override_update_rejects_stale_revision_without_overwriting(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")
    runtime_path = tmp_path / "config.runtime.toml"
    runtime_path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n[features]\ntasks = true\n', encoding="utf-8")
    stale_revision = hashlib.sha256(runtime_path.read_bytes()).hexdigest()
    runtime_path.write_text(runtime_path.read_text(encoding="utf-8") + "# concurrent edit\n", encoding="utf-8")
    changed = runtime_path.read_bytes()

    with pytest.raises(config.RuntimeOverrideConflict):
        save_runtime_overrides(
            config_path, {"features": {"tasks": False}}, expected_revision=stale_revision
        )

    assert runtime_path.read_bytes() == changed


def test_runtime_override_reset_rejects_stale_revision_without_deleting(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")
    runtime_path = save_runtime_overrides(config_path, {"features": {"tasks": True}})
    stale_revision = hashlib.sha256(runtime_path.read_bytes()).hexdigest()
    runtime_path.write_text(runtime_path.read_text(encoding="utf-8") + "# concurrent edit\\n", encoding="utf-8")
    changed = runtime_path.read_bytes()

    with pytest.raises(config.RuntimeOverrideConflict):
        save_runtime_overrides(config_path, {}, reset=True, expected_revision=stale_revision)

    assert runtime_path.read_bytes() == changed


@pytest.mark.parametrize("version", [False, 0, 2, "1"])
def test_runtime_override_rejects_schema_change_without_overwriting(tmp_path, version):
    config_path = tmp_path / "config.toml"
    runtime_path = save_runtime_overrides(config_path, {"features": {"tasks": True}})
    original = runtime_path.read_bytes()

    with pytest.raises(ConfigError, match="config_schema_version"):
        save_runtime_overrides(config_path, {"local_ai_hub": {"config_schema_version": version}})

    assert runtime_path.read_bytes() == original
