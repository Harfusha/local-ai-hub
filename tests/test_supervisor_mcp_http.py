from local_ai_hub.supervisor import Supervisor
import tomllib
import pytest


def test_http_transition_preserves_codex_operational_settings(tmp_path):
    from tools.setup import codex_mcp_merge, MARKER_BEGIN, MARKER_END
    config = tmp_path / "config.toml"
    config.write_text(f'''{MARKER_BEGIN}
[mcp_servers.local-ai]
command = "python"
args = ["-m", "local_ai_hub.mcp_server"]
enabled = false
required = true
startup_timeout_sec = 45
tool_timeout_sec = 123
default_tools_approval_mode = "prompt"
{MARKER_END}
''', encoding="utf-8")
    codex_mcp_merge(config, {"local-ai": {"url": "http://127.0.0.1:11436/mcp"}}, False)
    server = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]["local-ai"]
    assert server["url"] == "http://127.0.0.1:11436/mcp"
    assert (server["enabled"], server["required"]) == (False, True)
    assert (server["startup_timeout_sec"], server["tool_timeout_sec"]) == (45, 123)
    assert server["default_tools_approval_mode"] == "prompt"
    assert "command" not in server and "args" not in server


@pytest.fixture
def isolated_mcp_owner(monkeypatch):
    # Transport unit tests use a minimal synthetic config, never import an
    # installation-bound stdio entrypoint with that partial owner.
    import local_ai_hub
    from types import SimpleNamespace
    monkeypatch.setattr(local_ai_hub, "mcp_server", SimpleNamespace(CFG={}), raising=False)


def test_supervisor_owns_enabled_mcp_transport(monkeypatch, isolated_mcp_owner):
    from local_ai_hub import mcp_http

    events = []

    class Transport:
        def __init__(self, *, port):
            events.append(("create", port))
        def start(self):
            events.append("start")
        def stop(self):
            events.append("stop")

    monkeypatch.setattr(mcp_http, "HTTPMCPService", Transport)
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"mcp_http": {"enabled": True, "port": 11436}}
    supervisor._mcp_http = None
    supervisor._start_mcp_http()
    supervisor._stop_mcp_http()
    assert events == [("create", 11436), "start", "stop"]


def test_supervisor_keeps_running_when_http_listener_cannot_bind(monkeypatch, isolated_mcp_owner):
    from local_ai_hub import mcp_http

    class Transport:
        def __init__(self, *, port):
            assert port == 11436
        def start(self):
            raise OSError("address already in use")

    messages = []
    monkeypatch.setattr(mcp_http, "HTTPMCPService", Transport)
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"mcp_http": {"enabled": True, "port": 11436}}
    supervisor._mcp_http = None
    supervisor.log = messages.append

    supervisor._start_mcp_http()

    assert supervisor._mcp_http is None
    assert len(messages) == 1
    assert "stdio-configured MCP clients remain unaffected" in messages[0]


def test_mcp_bind_conflict_recovers_on_service_tick(monkeypatch, isolated_mcp_owner):
    import errno
    from local_ai_hub import mcp_http, supervisor as module

    clock = [10.0]
    starts = []
    class Transport:
        def __init__(self, *, port):
            self.port = port

        def start(self):
            starts.append(self.port)
            if len(starts) == 1:
                raise OSError(errno.EADDRINUSE, "in use")

    monkeypatch.setattr(mcp_http, "HTTPMCPService", Transport)
    monkeypatch.setattr(module, "time", type("Clock", (), {"monotonic": lambda: clock[0]}))
    s = Supervisor.__new__(Supervisor)
    s.config = {"mcp_http": {"enabled": True, "port": 11436}}
    s.stopping = False
    s._mcp_http = None
    messages = []
    s.log = messages.append
    s._start_mcp_http()
    s._retry_mcp_bind()
    assert starts == [11436]
    assert f"errno={errno.EADDRINUSE}" in messages[0]
    clock[0] += 2
    s._retry_mcp_bind()
    s._retry_mcp_bind()
    assert starts == [11436, 11436]
    assert s._mcp_http is not None
    assert "recovered" in messages[-1]


def test_mcp_bind_backoff_is_bounded_and_cancelled_on_stop(monkeypatch, isolated_mcp_owner):
    import errno
    from local_ai_hub import mcp_http, supervisor as module

    clock = [0.0]
    class Occupied:
        def __init__(self, *, port):
            assert port == 11436

        def start(self):
            raise OSError(errno.EADDRINUSE, "in use")

    monkeypatch.setattr(mcp_http, "HTTPMCPService", Occupied)
    monkeypatch.setattr(module, "time", type("Clock", (), {"monotonic": lambda: clock[0]}))
    s = Supervisor.__new__(Supervisor)
    s.config = {"mcp_http": {"enabled": True, "port": 11436}}
    s.stopping = False
    s._mcp_http = None
    messages = []
    s.log = messages.append
    s._start_mcp_http()
    for delay in s._MCP_BIND_DELAYS:
        clock[0] += delay
        s._retry_mcp_bind()
    assert s._mcp_bind_retry is None
    assert len(messages) == 1 + len(s._MCP_BIND_DELAYS)
    s._start_mcp_http()
    s._stop_mcp_http()
    clock[0] += 600
    s._retry_mcp_bind()
    assert len(messages) == 2 + len(s._MCP_BIND_DELAYS)


def test_stdio_initialization_exit_stays_local_to_transport(monkeypatch):
    import builtins
    original = builtins.__import__

    def failed_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 1 and fromlist == ("mcp_server",):
            raise SystemExit(1)
        return original(name, globals, locals, fromlist, level)

    s = Supervisor.__new__(Supervisor)
    s.config = {"mcp_http": {"enabled": True}}
    s._mcp_http = None
    with monkeypatch.context() as scoped:
        scoped.setattr(builtins, "__import__", failed_import)
        with pytest.raises(RuntimeError, match="HTTP MCP bootstrap failed"):
            s._start_mcp_http()
    assert s._mcp_http is None


def test_supervisor_does_not_start_disabled_transport():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {}
    supervisor._mcp_http = None
    supervisor._start_mcp_http()
    assert supervisor._mcp_http is None


def test_supervisor_rejects_mismatched_transport_config(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server
    monkeypatch.setattr(mcp_server, "CFG", {"_config_path": str(tmp_path / "other.toml")})
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config_path = str(tmp_path / "expected.toml")
    supervisor.config = {"mcp_http": {"enabled": True, "port": 11436}}
    supervisor._mcp_http = None
    with pytest.raises(RuntimeError, match="differs"):
        supervisor._start_mcp_http()


def test_supervisor_runs_and_stops_transport(monkeypatch, tmp_path, isolated_mcp_owner):
    from local_ai_hub import mcp_http, supervisor as module

    events = []

    class Transport:
        def __init__(self, **_kwargs):
            pass
        def start(self):
            events.append("start")
        def stop(self):
            events.append("stop")

    monkeypatch.setattr(mcp_http, "HTTPMCPService", Transport)
    monkeypatch.setattr(module, "process_owner_record", lambda *_args: None)
    monkeypatch.setattr(module.signal, "signal", lambda *_args: None)
    s = Supervisor.__new__(Supervisor)
    s.config = {"mcp_http": {"enabled": True, "port": 11436}}
    s.cfg = {"manage_ollama": False}
    s.state_dir = tmp_path
    s.pid_path = tmp_path / "supervisor.pid"
    s.disabled_path = tmp_path / "service.disabled"
    s._mcp_http = None
    s.stopping = False
    s.child = None
    s.child_ready = True
    s.spawns = s.restarts = 0
    s.crashes = []
    s.acquire = lambda: True
    s.release_lock = lambda: None
    s._start_signal_wakeup = lambda: None
    s._stop_signal_wakeup = lambda: None
    s.log = lambda *_args: None
    s.write_status = lambda *_args, **_kwargs: None
    s.hub_online = lambda: True
    s.terminate_child = lambda: True
    s._wait_interruptibly = lambda _timeout: setattr(s, "stopping", True)
    monkeypatch.setattr(module, "find_listening_pid", lambda _port: None)
    assert s.run() == 0
    assert events == ["start", "stop"]


def test_codex_merge_supports_http_transport_without_secret(tmp_path):
    from tools.setup import codex_mcp_merge

    target = tmp_path / "config.toml"
    codex_mcp_merge(target, {"local-ai": {"url": "http://127.0.0.1:11436/mcp"}}, False)
    entry = tomllib.loads(target.read_text(encoding="utf-8"))["mcp_servers"]["local-ai"]
    assert entry["url"] == "http://127.0.0.1:11436/mcp"
    assert "bearer_token_env_var" not in entry
    assert "command" not in entry and "args" not in entry


def test_codex_entries_select_http_only_when_enabled(monkeypatch, tmp_path):
    from tools import setup

    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args: {
        "local-ai": {"command": "python", "args": ["-m", "local_ai_hub.mcp_server"]}})
    args = (tmp_path, tmp_path / "python", None)
    assert "command" in setup.build_codex_mcp_entries(*args, {})["local-ai"]
    cfg = {"mcp_http": {"enabled": True, "port": 11436}}
    entry = setup.build_codex_mcp_entries(*args, cfg)["local-ai"]
    assert entry == {"url": "http://127.0.0.1:11436/mcp"}
    with pytest.raises(ValueError):
        setup.build_codex_mcp_entries(*args, {"mcp_http": {"enabled": True, "port": 0}})


def _installed_transport_fixture(root):
    from local_ai_hub.generator import (
        CODEX_PLUGIN_MCP_ASSET, codex_plugin_transport_bytes, write_all_generated,
    )

    cfg = {"hardware": {"profile": "high"},
           "_execution_manifest": {"generation_id": "test-generation", "tasks": {}}}
    manifest = root / CODEX_PLUGIN_MCP_ASSET
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(codex_plugin_transport_bytes())
    write_all_generated(cfg, root, installed_codex_transport=manifest.read_bytes())
    return cfg, manifest


def test_codex_plugin_transport_variant_tracks_and_restores_manifest(tmp_path):
    import hashlib
    import json
    from local_ai_hub.generator import codex_plugin_transport_bytes, write_all_generated
    from tools.verify_agent_handshake import verified_plugin_generation

    cfg, manifest = _installed_transport_fixture(tmp_path)
    canonical = manifest.read_bytes()
    url = "http://127.0.0.1:11437/mcp"
    write_all_generated(cfg, tmp_path, installed_codex_transport=codex_plugin_transport_bytes(url))
    assert json.loads(manifest.read_bytes())["mcpServers"]["local-ai"] == {
        "type": "streamable-http", "url": url,
    }
    marker, error = verified_plugin_generation(manifest.parent)
    assert marker is not None, error
    assert marker["files"]["mcp.json"] == hashlib.sha256(manifest.read_bytes()).hexdigest()

    write_all_generated(cfg, tmp_path, installed_codex_transport=canonical)
    assert manifest.read_bytes() == canonical
    marker, error = verified_plugin_generation(manifest.parent)
    assert marker is not None, error
    # The current generator owns both transport variants, including restored stdio.
    assert marker["files"]["mcp.json"] == hashlib.sha256(canonical).hexdigest()


def test_codex_plugin_transport_variant_preserves_unowned_manifest(tmp_path):
    import pytest
    from local_ai_hub.generator import codex_plugin_transport_bytes, write_all_generated
    from tools.verify_agent_handshake import verified_plugin_generation

    cfg, manifest = _installed_transport_fixture(tmp_path)
    canonical = manifest.read_bytes()
    selected = codex_plugin_transport_bytes("http://127.0.0.1:11436/mcp")
    user_manifest = b'{"mcpServers":{"local-ai":{"command":"custom"}}}\n'
    manifest.write_bytes(user_manifest)
    with pytest.raises(ValueError, match="Managed generation conflict"):
        write_all_generated(cfg, tmp_path, installed_codex_transport=selected)
    assert manifest.read_bytes() == user_manifest

    manifest.write_bytes(canonical)
    marker = manifest.parent / "capability-generation.json"
    marker.write_bytes(b"{}\n")
    assert verified_plugin_generation(manifest.parent)[0] is None
    with pytest.raises(ValueError, match=r"managed generation conflict: .*capability-generation\.json"):
        write_all_generated(cfg, tmp_path, installed_codex_transport=selected)
    assert manifest.read_bytes() == canonical
    assert marker.read_bytes() == b"{}\n"


def test_configure_agents_fails_before_writes_when_http_mcp_unavailable(monkeypatch, tmp_path):
    from tools import setup

    monkeypatch.setattr(setup, "_http_mcp_ready", lambda _url: False, raising=False)
    monkeypatch.setattr(
        setup, "build_mcp_entries",
        lambda *_args: {"local-ai": {"command": "python", "url": "http://127.0.0.1:11436/mcp"}},
    )
    writes = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args: writes.append(True))
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: writes.append(True))
    cfg = {
        "mcp_http": {"enabled": True, "port": 11436},
        "agents": {"codex": True},
        "agent_paths": {"codex": str(tmp_path / "codex-home")},
    }
    with pytest.raises(RuntimeError, match="not ready"):
        setup.configure_agents(tmp_path, tmp_path / "python", None, cfg)
    assert not writes
