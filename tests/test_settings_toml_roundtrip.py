from __future__ import annotations

import tomllib
from pathlib import Path

from local_ai_hub.config import load_config, runtime_override_snapshot, save_runtime_overrides, validate_config
from local_ai_hub.operator_settings_contracts import operator_settings_patch


def test_operator_settings_runtime_toml_roundtrip_between_roots(tmp_path: Path) -> None:
    settings = {
        "hardware.profile": "low",
        "telemetry.mode": "minimal",
        "preprocessing.enabled": False,
        "code_intelligence.enabled": True,
        "features.repo": False,
        "features.agent_os": True,
    }
    patch = operator_settings_patch(settings)
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    base = b"[local_ai_hub]\nconfig_schema_version = 1\n"
    source_config = source / "config.toml"
    source_config.write_bytes(base)

    exported = save_runtime_overrides(source_config, patch).read_bytes()
    parsed = tomllib.loads(exported.decode("utf-8"))
    snapshot, _revision = runtime_override_snapshot(source_config)
    assert snapshot == parsed
    assert all(parsed[table][key] == value for table, entries in patch.items() for key, value in entries.items())
    assert source_config.read_bytes() == base

    destination_config = destination / "config.toml"
    destination_config.write_bytes(base)
    (destination / "config.runtime.toml").write_bytes(exported)
    effective = load_config(destination_config, probe_hardware=False, include_capability_evidence=False)
    validate_config(effective)
    assert all(effective[table][key] == value for table, entries in patch.items() for key, value in entries.items())
