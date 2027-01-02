from __future__ import annotations

import tomllib
from pathlib import Path

from local_ai_hub.config import load_config, runtime_override_snapshot, save_runtime_overrides, validate_config
from local_ai_hub.operator_settings_contracts import operator_settings_patch


def test_nomic_cpu_route_settings_are_explicit_and_typed():
    settings = {
        "nomic_cpu_retrieval.enabled": True,
        "nomic_cpu_retrieval.model_dir": r"C:\AI\models\local-ai-hub\embedding",
        "nomic_cpu_retrieval.url": "http://127.0.0.1:12440",
        "nomic_cpu_retrieval.runtime_fingerprint": "a" * 64,
        "nomic_cpu_retrieval.cpu_capabilities_sha256": "b" * 64,
        "nomic_cpu_retrieval.quality_policy": "operator_selected_unqualified",
    }
    assert operator_settings_patch(settings) == {"nomic_cpu_retrieval": {
        "enabled": True, "model_dir": settings["nomic_cpu_retrieval.model_dir"],
        "url": settings["nomic_cpu_retrieval.url"],
        "runtime_fingerprint": settings["nomic_cpu_retrieval.runtime_fingerprint"],
        "cpu_capabilities_sha256": settings["nomic_cpu_retrieval.cpu_capabilities_sha256"],
        "quality_policy": "operator_selected_unqualified"}}
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
    from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
    from local_ai_hub.nomic_retrieval_config import nomic_cpu_owner_config
    config = {
        "server": {"state_dir": r"C:\\AI\\test-state"},
        "models": {"embedding": NOMIC_V2_MOE_MODEL, "embedding_backend": "llama_cpp",
                   "embedding_device": "cpu", "embedding_digest": NOMIC_Q5_SHA256,
                   "embedding_dimension": 256, "embedding_normalized": True,
                   "embedding_input_protocol": nomic_input_protocol_id(256),
                   "allow_hf_downloads": False},
        "llama_cpp": {"backend": "cpu"},
        **operator_settings_patch(settings),
    }
    owner = nomic_cpu_owner_config(config)
    assert owner["nomic_cpu_retrieval"]["quality_policy"] == "operator_selected_unqualified"
    assert operator_settings_patch({"nomic_cpu_retrieval.quality_policy": "require_held_out"}) == {
        "nomic_cpu_retrieval": {"quality_policy": "require_held_out"}}
    import pytest
    for invalid in ({"nomic_cpu_retrieval.quality_policy": "qualified"},
                    {"nomic_cpu_retrieval.runtime_fingerprint": "not-a-hash"},
                    {"nomic_cpu_retrieval.url": "http://example.com:12440"},
                    {"nomic_cpu_retrieval.model_dir": "relative/path"}):
        with pytest.raises(ValueError, match="unsupported or invalid setting"):
            operator_settings_patch(invalid)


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
