from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server


BOOLEAN_SETTINGS = (
    "preprocessing.enabled",
    "code_intelligence.enabled",
    "code_intelligence.serena_enabled",
    "features.status",
    "features.repo",
    "features.tasks",
    "features.rag",
    "features.commands",
    "features.coord",
    "features.artifacts",
    "features.code_intelligence",
    "features.preprocessing",
    "features.subagents",
    "features.agent_os",
    "features.work_orchestrator",
)
HARDWARE_PROFILES = ("auto", "cpu", "integrated", "low", "balanced", "medium", "high", "max")
TELEMETRY_MODES = ("off", "minimal", "full")
NON_BOOLEAN_JSON_VALUES = (0, 1, 1.0, None, "true", [], {})
NON_PROFILE_JSON_VALUES = (True, False, 0, 1, 1.0, None, [], {}, "unsupported")


def test_type_matrix_covers_the_canonical_operator_setting_catalog():
<<<<<<<< HEAD:tests/test_operator_settings_contract.py
<<<<<<<< HEAD:tests/test_operator_settings_contract.py
    from local_ai_hub import operator_settings_contracts

    assert set(BOOLEAN_SETTINGS) == operator_settings_contracts._BOOLEAN_SETTINGS
    assert set(HARDWARE_PROFILES) == operator_settings_contracts._PROFILES
    assert set(TELEMETRY_MODES) == operator_settings_contracts._TELEMETRY_MODES


def test_operator_setting_source_metadata_distinguishes_defaults_and_overrides():
    from local_ai_hub.operator_settings_contracts import operator_settings_provenance

    result = operator_settings_provenance(
        defaults={"hardware": {"profile": "auto"}, "features": {"tasks": True},
                  "telemetry": {"mode": "minimal"}},
        user={"features": {"tasks": False}},
        runtime={"hardware": {"profile": "high"}},
        effective={"hardware": {"profile": "high"}, "features": {"tasks": False},
                   "telemetry": {"mode": "minimal"}},
    )
    entries = {row["key"]: row for row in result["entries"]}
    assert entries["hardware.profile"] == {
        "key": "hardware.profile", "default": "auto", "effective": "high",
        "source": "runtime overrides",
    }
    assert entries["features.tasks"] == {
        "key": "features.tasks", "default": True, "effective": False,
        "source": "user config",
    }
    assert entries["telemetry.mode"]["source"] == "defaults"
    assert "secret" not in json.dumps(result)
========
    from local_ai_hub import operator_settings

    assert set(BOOLEAN_SETTINGS) == operator_settings._BOOLEAN_SETTINGS
    assert set(HARDWARE_PROFILES) == operator_settings._PROFILES
    assert set(TELEMETRY_MODES) == operator_settings._TELEMETRY_MODES
>>>>>>>> origin/feat/git-change-intelligence:tests/test_operator_settings_contracts.py
========
    from local_ai_hub import settings_contracts

    assert set(BOOLEAN_SETTINGS) == settings_contracts._BOOLEAN_SETTINGS
    assert set(HARDWARE_PROFILES) == settings_contracts._PROFILES
    assert set(TELEMETRY_MODES) == settings_contracts._TELEMETRY_MODES
>>>>>>>> origin/feat/verified-execution-engine:tests/test_audit_setting_types.py


def _dispatch_settings_update(monkeypatch, tmp_path: Path, setting: str, value, *, write_error=None):
    config = {
        "_config_path": str(tmp_path / "config.toml"),
        "local_ai_hub": {"config_schema_version": 1},
        "security": {},
    }
    original_config = copy.deepcopy(config)
    app = SimpleNamespace(config=config, debug_traces=SimpleNamespace(enabled=True))
    writes = []
    responses = []

    def capture_write(config_path, patch, *, reset=False, expected_revision=None):
        writes.append((config_path, copy.deepcopy(patch), reset, expected_revision))
        if write_error is not None:
            raise write_error
        return Path(config_path).with_name("config.runtime.toml")

    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "save_runtime_overrides", capture_write)
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler.command = "POST"
    handler.path = "/api/config/update"
    handler._begin_trace = lambda *_args: None
    handler._validate_host_and_origin = lambda: True
    handler._require_authorized = lambda *_args, **_kwargs: True
    handler._read_json = lambda: json.loads(json.dumps({
        "settings": {setting: value},
        "expected_revision": hashlib.sha256(b"").hexdigest(),
    }))
    handler._validate_payload = lambda *_args: None
    handler._send = lambda status, payload: responses.append((status, payload))
    http_server.Handler.do_POST(handler)
    return responses, app, original_config, writes


def test_failed_setting_persistence_does_not_publish_live_toggle(monkeypatch, tmp_path):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, 'telemetry.mode', 'minimal',
        write_error=OSError('injected setting publication failure'),
    )
    assert responses[0][0] == 400
    assert responses[0][1]['error_code'] == 'config_update_rejected'
    assert len(writes) == 1
    assert app.debug_traces.enabled is True
    assert app.config == original_config
    assert not (tmp_path / 'config.runtime.toml').exists()


def test_setting_persistence_error_reports_safe_stage_without_raw_details(monkeypatch, tmp_path):
    secret = "denied at C:/private/config-with-secret.toml"
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch,
        tmp_path,
        "telemetry.mode",
        "minimal",
        write_error=OSError(secret),
    )

    assert responses[0][0] == 400
    assert responses[0][1]["failure_stage"] == "persistence"
    assert secret not in json.dumps(responses[0][1])
    assert app.debug_traces.enabled is True
    assert app.config == original_config
    assert len(writes) == 1


@pytest.mark.parametrize("setting", ("features.dashboard", "monitoring.dashboard_enabled"))
def test_retired_dashboard_settings_are_rejected_without_publication(monkeypatch, tmp_path, setting):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, setting, True
    )

    assert responses[0][0] == 400
    assert writes == []
    assert app.config == original_config


@pytest.mark.parametrize("setting", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("value", NON_BOOLEAN_JSON_VALUES)
<<<<<<<< HEAD:tests/test_operator_settings_contract.py
def test_operator_boolean_settings_reject_non_boolean_json_without_publication(
========
def test_boolean_settings_reject_non_boolean_json_without_publication(
>>>>>>>> origin/feat/verified-execution-engine:tests/test_audit_setting_types.py
    monkeypatch, tmp_path, setting, value
):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, setting, value
    )

    assert responses[0][0] == 400
    assert writes == []
    assert app.config == original_config
    assert not (tmp_path / "config.runtime.toml").exists()


@pytest.mark.parametrize("setting", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("value", (False, True))
<<<<<<<< HEAD:tests/test_operator_settings_contract.py
def test_operator_boolean_settings_preserve_boolean_values(
========
def test_boolean_settings_preserve_boolean_values(
>>>>>>>> origin/feat/verified-execution-engine:tests/test_audit_setting_types.py
    monkeypatch, tmp_path, setting, value
):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, setting, value
    )

    assert responses[0][0] == 200
    assert len(writes) == 1
    table, name = setting.split(".", 1)
    persisted_value = writes[0][1][table][name]
    assert type(persisted_value) is bool
    assert persisted_value is value
    assert app.config == original_config
    assert not (tmp_path / "config.runtime.toml").exists()


@pytest.mark.parametrize("value", NON_PROFILE_JSON_VALUES)
def test_hardware_profile_rejects_non_enum_json_values_without_publication(
    monkeypatch, tmp_path, value
):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, "hardware.profile", value
    )

    assert responses[0][0] == 400
    assert writes == []
    assert app.config == original_config
    assert not (tmp_path / "config.runtime.toml").exists()


@pytest.mark.parametrize("value", NON_PROFILE_JSON_VALUES)
def test_telemetry_mode_rejects_non_enum_values_without_publication(
    monkeypatch, tmp_path, value
):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, "telemetry.mode", value
    )

    assert responses[0][0] == 400
    assert writes == []
    assert app.config == original_config
    assert app.debug_traces.enabled is True
    assert not (tmp_path / "config.runtime.toml").exists()


@pytest.mark.parametrize("value", HARDWARE_PROFILES)
def test_hardware_profile_preserves_supported_enum_strings(
    monkeypatch, tmp_path, value
):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, "hardware.profile", value
    )

    assert responses[0][0] == 200
    assert len(writes) == 1
    persisted_value = writes[0][1]["hardware"]["profile"]
    assert type(persisted_value) is str
    assert persisted_value == value


@pytest.mark.parametrize("value", TELEMETRY_MODES)
<<<<<<<< HEAD:tests/test_operator_settings_contract.py
def test_operator_telemetry_modes_preserve_canonical_values(
========
def test_telemetry_modes_preserve_canonical_values(
>>>>>>>> origin/feat/verified-execution-engine:tests/test_audit_setting_types.py
    monkeypatch, tmp_path, value
):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, "telemetry.mode", value
    )

    assert responses[0][0] == 200
    assert len(writes) == 1
    assert writes[0][1]["telemetry"]["mode"] == value
    assert app.debug_traces.enabled is (value == "full")
    assert app.config == original_config
    assert app.config == original_config
    assert not (tmp_path / "config.runtime.toml").exists()


@pytest.mark.parametrize("setting", ["features.dashboard", "monitoring.dashboard_enabled"])
def test_retired_dashboard_settings_are_rejected(monkeypatch, tmp_path, setting):
    responses, app, original_config, writes = _dispatch_settings_update(
        monkeypatch, tmp_path, setting, True
    )

    assert responses[0][0] == 400
    assert writes == []
    assert app.config == original_config
