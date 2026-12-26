from pathlib import Path

from local_ai_hub.debug_traces import DebugTraceStore
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.app import LocalAIApp


def test_reopen_diagnostic_stores_with_relative_state_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = Path("relative state # 100%")
    config = {"server": {"state_dir": str(state)}, "telemetry": {"mode": "full"}}
    DebugTraceStore(config)
    DebugTraceStore(config)
    first = TelemetryStore(state, enabled=True, mode="full")
    first.close()
    second = TelemetryStore(state, enabled=True, mode="full")
    second.close()


def test_local_app_restarts_with_relative_state_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text('''
[local_ai_hub]
config_schema_version = 1
[server]
bind = "127.0.0.1"
ollama_url = "http://127.0.0.1:1"
state_dir = "relative state # 100%"
[security]
allowed_roots = ["{root}"]
[prewarm]
enabled = false
[code_intelligence]
enabled = false
serena_enabled = false
preprocess_serena = false
[setup]
install_optional_tools = false
[models]
allow_hf_downloads = false
'''.replace("{root}", tmp_path.as_posix()), encoding="utf-8")
    for _ in range(2):
        app = LocalAIApp(str(config))
        app.close()
    assert (tmp_path / "relative state # 100%" / "debug_traces.sqlite3").is_file()
