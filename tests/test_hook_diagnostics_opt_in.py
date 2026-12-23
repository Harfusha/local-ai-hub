from unittest.mock import patch

from local_ai_hub import antigravity_hook
from local_ai_hub.agent_diagnostics import configured_diagnostics_enabled
from local_ai_hub.config import load_config
from local_ai_hub.agent_telemetry import _resolve_default_mode


def test_hook_diagnostics_follow_effective_config_without_changing_decision(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    monkeypatch.delenv("LOCAL_AI_TELEMETRY_MODE", raising=False)
    payload = {"toolCall": {"name": "run_command", "args": {"command": "fixture"}}}
    for mode in ("minimal", "full", "minimal"):
        config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[telemetry]\nmode="' + mode + '"\n', encoding="utf8")
        assert configured_diagnostics_enabled() is (mode == "full")
        assert _resolve_default_mode() == mode
        assert load_config(probe_hardware=False)["telemetry"]["mode"] == mode
        with patch("local_ai_hub.agent_telemetry.record_agent_event") as record:
            assert antigravity_hook.handle_pre_tool_use(payload) == {}
            assert antigravity_hook.handle_stop({}) == {}
            assert record.call_count == (1 if mode == "full" else 0)


def test_environment_cannot_enable_diagnostics(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text('[telemetry]\nmode="minimal"\n', encoding="utf8")
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_MODE", "full")
    assert not configured_diagnostics_enabled()
    assert _resolve_default_mode() == "minimal"
    (tmp_path / "config.runtime.toml").write_text('[telemetry]\nmode="full"\n', encoding="utf8")
    assert configured_diagnostics_enabled()
    assert _resolve_default_mode() == "full"
