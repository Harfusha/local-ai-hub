from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import external_tools
from local_ai_hub.external_tools import ExternalCodeIntelligence, MCPStdioClient


@pytest.mark.parametrize("state", ["healthy", "available"])
def test_backend_status_preserves_failure_history_after_recovery(tmp_path: Path, monkeypatch, state: str):
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
    })
    try:
        ext._serena = sys.executable
        ext._record_failure("serena", RuntimeError("serena indexing exceeded 120s"),
                            operation="index", root="repo", emit_telemetry=False)
        assert ext.status()["serena"]["unavailable_reason"] == "serena indexing exceeded 120s"
        ext._record_success("serena", root="repo")
        ext._backend_health["serena"]["state"] = state
        status = ext.status()["serena"]
        assert status["unavailable_reason"] == ""
        assert status["last_failure"] == "serena indexing exceeded 120s"
        assert status["failure_active"] is False
        assert status["last_successful_operation"]
    finally:
        ext.close()


@pytest.mark.parametrize("condition, expected", [
    ("active_failure", "index failed"),
    ("repair_error", "repair failed"),
    ("repair_blocked", "operator approval needed"),
    ("missing", "managed executable is missing"),
    ("disabled", "disabled by configuration"),
])
def test_backend_status_keeps_current_unavailability(tmp_path: Path, monkeypatch, condition: str, expected: str):
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
    })
    try:
        ext._serena = sys.executable
        health = ext._backend_health["serena"]
        health.update(state="healthy", last_failure="index failed", failure_active=False)
        if condition == "active_failure":
            health["failure_active"] = True
        elif condition in {"repair_error", "repair_blocked"}:
            health[condition] = expected
        elif condition == "missing":
            ext._serena = None
        else:
            ext.cfg["serena_enabled"] = False
        assert ext.status()["serena"]["unavailable_reason"] == expected
    finally:
        ext.close()


def test_external_code_intelligence_does_not_manage_codegraph(tmp_path: Path):
    ext = ExternalCodeIntelligence(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "code_intelligence": {"enabled": True, "serena_enabled": True, "codegraph_enabled": True},
        }
    )
    try:
        assert "codegraph" not in ext.status()
        assert not hasattr(ext, "query_codegraph")
        assert ext.reset_sessions("codegraph")["success"] is False
    finally:
        ext.close()


def test_serena_index_uses_upstream_per_file_timeout(monkeypatch, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
    }
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    captured = []
    monkeypatch.setattr(ext, "_resolve_command", lambda backend: "serena.exe" if backend == "serena" else None)
    ext.refresh_discovery()
    monkeypatch.setattr(
        ext,
        "_run_index",
        lambda backend, argv, project, env=None: captured.append(argv) or {"success": True},
    )

    result = ext.index("serena", str(root))

    assert result["success"] is True
    timeout_index = captured[0].index("--timeout")
    assert captured[0][timeout_index + 1] == "10"


def test_codegraph_stale_config_does_not_register_runtime_backend(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    ext = ExternalCodeIntelligence(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "code_intelligence": {
                "enabled": True,
                "serena_enabled": False,
                "codegraph_enabled": True,
                "codegraph_command": sys.executable,
            },
        },
        telemetry=None,
    )

    assert "codegraph" not in ext.status()
    assert not hasattr(ext, "codegraph_enabled")
    assert not hasattr(ext, "_codegraph")
    expected = {"success": False, "backend": "codegraph", "unavailable": True, "error": "unsupported backend: codegraph"}
    assert ext.index("codegraph", str(root)) == expected
    assert ext.query(str(root), "caller", backend="codegraph") == expected
    assert ext.reset_sessions("codegraph") == {"success": False, "error": "unknown backend: codegraph"}


FAKE_MCP = r'''
import json, os, sys, time
TOOLS = [
 {"name":"echo","inputSchema":{"type":"object","properties":{"value":{"type":"string"}},"required":["value"]}},
 {"name":"hang","inputSchema":{"type":"object","properties":{}}},
 {"name":"invalid","inputSchema":{"type":"object","properties":{}}},
 {"name":"empty","inputSchema":{"type":"object","properties":{}}},
 {"name":"badblock","inputSchema":{"type":"object","properties":{}}},
 {"name":"badflag","inputSchema":{"type":"object","properties":{}}},
]
for raw in sys.stdin:
    try: msg=json.loads(raw)
    except Exception: continue
    if "id" not in msg: continue
    mid=msg["id"]; method=msg.get("method")
    if method == "initialize": result={"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"fake","version":"1"}}
    elif method == "tools/list": result={"tools":TOOLS}
    elif method == "tools/call":
        params=msg.get("params") or {}; name=params.get("name"); args=params.get("arguments") or {}
        if name == "hang": time.sleep(2)
        if name == "invalid": result=None
        elif name == "empty": result={}
        elif name == "badblock": result={"content":["text"],"isError":False}
        elif name == "badflag": result={"content":[],"isError":"false"}
        else: result={"content":[{"type":"text","text":json.dumps({"name":name,"args":args,"usage_reporting":os.environ.get("SERENA_USAGE_REPORTING")})}],"isError":False}
    else: result={}
    sys.stdout.write(json.dumps({"jsonrpc":"2.0","id":mid,"result":result})+"\n"); sys.stdout.flush()
'''


def _server(tmp_path: Path) -> Path:
    p = tmp_path / "fake_mcp.py"
    p.write_text(textwrap.dedent(FAKE_MCP), encoding="utf-8")
    return p


def test_managed_mcp_child_cannot_enable_vendor_usage_reporting(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SERENA_USAGE_REPORTING", "true")
    client = MCPStdioClient(
        [sys.executable, str(_server(tmp_path))],
        env={"SERENA_USAGE_REPORTING": "true"}, startup_timeout=2, call_timeout=2,
    )
    try:
        response = client.call_tool("echo", {"value": "local fixture"})
        assert response["result"]["usage_reporting"] == "false"
    finally:
        client.close()


def test_managed_index_child_disables_vendor_usage_reporting(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SERENA_USAGE_REPORTING", "true")
    ext = ExternalCodeIntelligence({"code_intelligence": {"enabled": False}})
    try:
        result = ext._run_index(
            "serena", [sys.executable, "-c", "import os; print(os.environ['SERENA_USAGE_REPORTING'])"],
            str(tmp_path), env={"SERENA_USAGE_REPORTING": "true"},
        )
        assert result["success"] is True, result
        assert result["output"] == "false"
    finally:
        ext.close()


def test_serena_tool_environment_disables_usage_reporting(monkeypatch):
    monkeypatch.setenv("SERENA_USAGE_REPORTING", "true")
    env = external_tools._managed_tool_environment()
    assert env["SERENA_USAGE_REPORTING"] == "false"


def test_stdio_mcp_filters_args_and_recovers_after_timeout(tmp_path: Path):
    script = _server(tmp_path)
    client = MCPStdioClient([sys.executable, str(script)], startup_timeout=2, call_timeout=1)
    reader_threads = ()
    try:
        assert "echo" in client.tool_names()
        response = client.call_tool("echo", {"value": "ok", "ignored": 7})
        assert response["success"] is True
        assert response["result"]["args"] == {"value": "ok"}
        with pytest.raises(TimeoutError):
            client.call_tool("hang", {}, timeout=0.1)
        client.reset()
        response = client.call_tool("echo", {"value": "again"})
        assert response["result"]["args"] == {"value": "again"}
    finally:
        reader_threads = client._reader_threads
        client.close()
    assert all(not thread.is_alive() for thread in reader_threads)


def test_stdio_cleanup_does_not_close_stream_while_reader_is_alive():
    class Stream:
        closed = False

        def close(self):
            self.closed = True

    class Reader:
        def join(self, timeout=None):
            pass

        def is_alive(self):
            return True

    stdout, stderr = Stream(), Stream()
    proc = SimpleNamespace(stdin=None, stdout=stdout, stderr=stderr, poll=lambda: 0, wait=lambda timeout: 0)

    MCPStdioClient._cleanup_process(
        proc, (Reader(),), external_tools.queue.Queue(), external_tools.deque(maxlen=1)
    )

    assert not stdout.closed
    assert not stderr.closed


def test_mcp_stdio_soft_timeout_does_not_kill_process(tmp_path: Path):
    from local_ai_hub.external_tools import MCPSoftTimeoutError

    script = _server(tmp_path)
    client = MCPStdioClient([sys.executable, str(script)], startup_timeout=2, call_timeout=2)
    try:
        assert "hang" in client.tool_names()
        proc_before = client._proc
        assert proc_before is not None

        # Soft timeout at 0.1s, hard timeout at 2.0s
        with pytest.raises(MCPSoftTimeoutError):
            client.call_tool("hang", {}, timeout=2.0, soft_timeout=0.1)

        # Process MUST still be alive and not stopped!
        assert client._proc is not None
        assert client._proc.poll() is None
        assert client._proc == proc_before

        # A soft deadline after the hard deadline cannot keep the child alive.
        with pytest.raises(TimeoutError) as raised:
            client.call_tool("hang", {}, timeout=0.1, soft_timeout=0.5)

        assert type(raised.value) is TimeoutError
        assert client._proc is None
        proc_before.wait(timeout=2.0)
        assert proc_before.poll() is not None
    finally:
        client.close()


def test_mcp_stdio_cold_start_does_not_consume_tool_soft_timeout(tmp_path: Path, monkeypatch):
    import time

    script = _server(tmp_path)
    client = MCPStdioClient([sys.executable, str(script)], startup_timeout=2, call_timeout=2)
    original_spawn = client._spawn

    def slow_spawn():
        original_spawn()
        time.sleep(0.15)

    monkeypatch.setattr(client, "_spawn", slow_spawn)
    try:
        response = client.call_tool("echo", {"value": "ready"}, timeout=1.0, soft_timeout=0.1)
        assert response["result"]["args"] == {"value": "ready"}
    finally:
        client.close()


@pytest.mark.parametrize(
    ("timeout", "soft_timeout", "expected_error"),
    [
        (0.1, 0.5, TimeoutError),
        (0.5, 0.05, external_tools.MCPSoftTimeoutError),
        (None, None, TimeoutError),
    ],
)
def test_mcp_stdio_lock_wait_uses_finite_earliest_deadline(timeout, soft_timeout, expected_error):
    import threading
    import time

    client = MCPStdioClient([sys.executable, "unused-fixture"], call_timeout=0.1)
    lock = threading.Lock()
    lock.acquire()
    client._lock = lock
    started = time.monotonic()
    try:
        with pytest.raises(expected_error) as raised:
            client.call_tool("echo", {}, timeout=timeout, soft_timeout=soft_timeout)
        assert type(raised.value) is expected_error
        assert time.monotonic() - started < 1.5
        assert client._proc is None
    finally:
        lock.release()
        client.close()















def test_serena_tool_error_is_counted_as_backend_failure(monkeypatch, tmp_path: Path):
    # Keep the asynchronous startup probe from racing the fake session below.
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
    }
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    ext._serena = sys.executable
    ext._backend_health["serena"]["last_preflight_at"] = time.monotonic()

    class RejectedSerenaClient:
        def tool_names(self):
            return {"search_for_pattern"}

        def call_tool(self, name, arguments, timeout=None):
            return {"success": False, "error": "Serena tool execution failed"}

    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(ext, "_serena_session", lambda _root: RejectedSerenaClient())
    try:
        result = ext.query_serena(str(root), "search", query="needle")
    finally:
        ext.close()

    assert result["success"] is False
    assert ext.query_failures == 1


def test_serena_structured_tool_error_is_counted_as_backend_failure(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
    }
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    ext._serena = sys.executable

    class RejectedSerenaClient:
        def tool_names(self):
            return {"search_for_pattern"}

        def call_tool(self, name, arguments, timeout=None):
            return {"success": True, "structured": {"success": False, "error": "Serena index unavailable"}}

    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setattr(ext, "_serena_session", lambda _root: RejectedSerenaClient())
    try:
        result = ext.query_serena(str(root), "search", query="needle")
    finally:
        ext.close()

    assert result["success"] is False
    assert ext.query_failures == 1




def test_serena_index_supplies_noninteractive_dominant_language(monkeypatch, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".gitignore").write_text("Woodbound/Library/\nWoodbound/Temp/\n", encoding="utf-8")
    for index in range(3):
        (root / f"module_{index}.py").write_text("value = 1\n", encoding="utf-8")
    (root / "README.md").write_text("docs\n", encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "serena_command": sys.executable},
    }
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    captured = []

    def fake_run(backend, argv, project, env=None):
        captured.append((backend, argv, project, env))
        return {"success": True, "backend": backend}

    monkeypatch.setattr(ext, "_run_index", fake_run)
    try:
        result = ext.index("serena", str(root))
    finally:
        ext.close()

    assert result["success"] is True
    assert captured[0][0] == "serena"
    assert captured[0][1][captured[0][1].index("--language") + 1] == "python"








def test_transient_circuit_is_isolated_to_failed_root(tmp_path: Path):
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "serena_command": sys.executable, "failure_threshold": 1},
    }
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir(); second.mkdir()
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    try:
        ext._record_failure("serena", TimeoutError("index exceeded"), operation="index", root=str(first))
        assert ext._allowed("serena", str(first)) is False
        assert ext._allowed("serena", str(second)) is True
    finally:
        ext.close()


def test_query_serena_uses_code_index_before_waiting_on_cooldown_lock(tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()

    class CodeIndex:
        def find_symbol(self, root, query, **kwargs):
            return {"success": True, "symbols": [{"name": query}]}

    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "failure_threshold": 1},
    }, code_index=CodeIndex())
    resolved_root = str(root.resolve())
    ext._record_failure("serena", TimeoutError("soft timeout"), operation="search", root=resolved_root)
    monkeypatch.setattr(ext, "_backend_operation", lambda *args, **kwargs: pytest.fail("cooldown must bypass the lock"))
    try:
        result = ext.query_serena(resolved_root, "find_symbol", query="needle")
    finally:
        ext.close()

    assert result["success"] is True
    assert result["fallback_used"] is True
    assert result["degraded_reason"] == "serena_circuit_cooldown"


def test_index_timeout_is_counted_as_retryable_failure(tmp_path: Path):
    class Telemetry:
        def __init__(self):
            self.errors = []
            self.system = []

        def record_error(self, *args, **kwargs):
            self.errors.append((args, kwargs))

        def record_system(self, *args, **kwargs):
            self.system.append((args, kwargs))

    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "serena_command": sys.executable, "failure_threshold": 1},
    }
    root = tmp_path / "repo"
    root.mkdir()
    telemetry = Telemetry()
    ext = ExternalCodeIntelligence(cfg, telemetry=telemetry)
    try:
        ext._record_failure("serena", TimeoutError("serena indexing exceeded 30 seconds"), operation="index", root=str(root))
        assert ext.status()["serena"]["failures"] == 1
        assert ext._allowed("serena", str(root)) is False
    finally:
        ext.close()

    assert len(telemetry.errors) == 1
    assert telemetry.errors[0][1]["retryable"] is True


def test_missing_index_timeout_uses_packaged_slow_device_budget(tmp_path: Path):
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True},
    }
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    try:
        assert ext.index_timeout == 1200.0
    finally:
        ext.close()


def test_root_session_reset_clears_that_roots_circuit(tmp_path: Path):
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "serena_command": sys.executable, "failure_threshold": 1},
    }
    root = tmp_path / "repo"
    root.mkdir()
    ext = ExternalCodeIntelligence(cfg, telemetry=None)
    try:
        ext._record_failure("serena", TimeoutError("startup timed out"), operation="search", root=str(root))
        assert ext._allowed("serena", str(root)) is False
        assert ext.reset_sessions("serena", str(root))["success"] is True
        assert ext._allowed("serena", str(root)) is True
    finally:
        ext.close()


class _FakeClient:
    instances = []

    def __init__(self, command, *, cwd=None, env=None, **kwargs):
        self.command = command
        self.cwd = cwd
        self.env = env or {}
        self.closed = False
        self.__class__.instances.append(self)

    def close(self):
        self.closed = True


def test_serena_session_disables_dashboard_server_and_browser(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(external_tools, "MCPStdioClient", _FakeClient)
    ext = ExternalCodeIntelligence({"code_intelligence": {"enabled": False}})
    ext._serena = sys.executable
    try:
        session = ext._serena_session(str(tmp_path))
        for flag in ("--enable-web-dashboard", "--open-web-dashboard"):
            assert session.command[session.command.index(flag) + 1] == "false"
    finally:
        ext.close()


def test_serena_search_uses_available_symbol_tool_when_pattern_tool_missing(monkeypatch, tmp_path: Path):
    import local_ai_hub.external_tools as mod

    class SerenaClient(_FakeClient):
        calls = []

        def tool_names(self):
            return {"find_symbol"}

        def call_tool(self, name, arguments, timeout=None):
            self.calls.append((name, arguments))
            if name not in self.tool_names():
                raise RuntimeError(f"MCP tool not available: {name}")
            return {"success": True, "result": {"symbols": []}}

    SerenaClient.instances = []
    SerenaClient.calls = []
    monkeypatch.setattr(mod, "MCPStdioClient", SerenaClient)
    root = tmp_path / "repo"
    root.mkdir()
    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "serena_command": sys.executable},
    })
    try:
        result = ext.query_serena(str(root), "search", query="RouteHandler")
    finally:
        ext.close()

    assert result["success"] is True
    assert SerenaClient.calls == [("find_symbol", {"name_path_pattern": "RouteHandler", "relative_path": None, "max_answer_chars": ext.max_output_chars, "depth": 1, "include_body": False, "substring_matching": True})]




def test_managed_context_intelligence_defaults_expose_serena_only():
    from local_ai_hub.config import load_config

    cfg = load_config()
    ext = ExternalCodeIntelligence(cfg)
    try:
        assert cfg["code_intelligence"]["serena_context"] == "codex"
        assert "serena" in ext.status()
        assert "codegraph" not in ext.status()
    finally:
        ext.close()






def test_code_intelligence_timeouts_and_session_pool_defaults(tmp_path: Path):
    from local_ai_hub.config import load_config, validate_config, ConfigError

    cfg = load_config(probe_hardware=False)
    intel = cfg.get("code_intelligence", {})
    assert intel.get("startup_timeout_seconds") == 60
    assert intel.get("query_timeout_seconds") == 60
    assert intel.get("soft_timeout_seconds") == 4.0
    assert intel.get("session_idle_ttl_seconds") == 3600
    assert intel.get("max_sessions_per_backend") == 2

    # Test validation of soft_timeout_seconds
    valid_cfg = {"local_ai_hub": {"config_schema_version": 1}, "code_intelligence": {"soft_timeout_seconds": 5.0}}
    validate_config(valid_cfg)

    with pytest.raises(ConfigError):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "code_intelligence": {"soft_timeout_seconds": -1}})


def test_query_serena_soft_timeout_fallback_to_code_index(tmp_path: Path, monkeypatch):
    import time
    from local_ai_hub.external_tools import ExternalCodeIntelligence, MCPSoftTimeoutError

    # This test controls the backend; an asynchronous real preflight must not
    # replace its fake executable or circuit state while the query runs.
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    root = tmp_path / "repo"
    root.mkdir()

    class FakeCodeIndex:
        def find_symbol(self, root, query, **kwargs):
            return {"success": True, "symbols": [{"name": query, "path": "src/main.py", "line": 10}]}
        def search(self, root, query, **kwargs):
            return {"success": True, "symbols": [{"name": query, "path": "src/main.py", "line": 10}]}

    fake_ci = FakeCodeIndex()
    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {"enabled": True, "serena_enabled": True, "soft_timeout_seconds": 0.05},
    }, code_index=fake_ci)

    class HangingClient:
        def call_tool(self, name, args, *, timeout=None, soft_timeout=None):
            raise MCPSoftTimeoutError("soft timeout")

    ext._serena_sessions[str(root.resolve())] = HangingClient()
    ext._session_access["serena"][str(root.resolve())] = time.monotonic()
    ext._serena = "serena"
    ext._backend_health["serena"]["last_preflight_at"] = time.monotonic()

    res = ext.query(str(root), "my_function", backend="serena", action="find_symbol")
    assert res["success"] is True
    assert res["backend"] == "code_index"
    assert res["fallback_used"] is True
    assert res["degraded_reason"] == "serena_soft_timeout"
    assert res["symbols"][0]["name"] == "my_function"


@pytest.mark.parametrize(
    ("action", "expected_soft_timeout"),
    [("search", 1.0), ("find_symbol", 4.0), ("overview", 4.0), ("references", 4.0)],
)
def test_query_serena_bounds_optional_search_timeout(
    tmp_path: Path, monkeypatch, action: str, expected_soft_timeout: float,
):
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    root = tmp_path / "repo"
    root.mkdir()
    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {
            "enabled": True,
            "serena_enabled": True,
            "soft_timeout_seconds": 4.0,
        },
    })
    captured: list[float | None] = []

    def capture_query(root, action, query, path, limit, *, timeout=None, soft_timeout=None):
        captured.append(soft_timeout)
        return {"success": True, "backend": "serena"}

    monkeypatch.setattr(ext, "_query_serena_locked", capture_query)
    try:
        result = ext.query_serena(str(root), action, query="needle")
        assert result["success"] is True
        assert len(captured) == 1
        assert captured[0] is not None
        assert expected_soft_timeout - 0.05 <= captured[0] <= expected_soft_timeout
    finally:
        ext.close()


def test_query_serena_rejects_retired_pattern_alias_before_dispatch(tmp_path: Path, monkeypatch):
    ext = ExternalCodeIntelligence({"code_intelligence": {"enabled": False}})
    monkeypatch.setattr(
        ext, "_query_serena_locked",
        lambda *args, **kwargs: pytest.fail("retired action reached the backend"),
    )
    try:
        result = ext.query_serena(str(tmp_path), "pattern", query="needle")
        assert result == {"success": False, "error": "unsupported code-intelligence action"}
    finally:
        ext.close()


def test_query_serena_search_timeout_includes_backend_lock_wait(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(ExternalCodeIntelligence, "_startup_preflight", lambda self: None)
    root = tmp_path / "repo"
    root.mkdir()
    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {
            "enabled": True,
            "serena_enabled": True,
            "soft_timeout_seconds": 4.0,
        },
    })
    captured: list[float | None] = []
    now = 100.0
    monkeypatch.setattr(external_tools, "time", SimpleNamespace(monotonic=lambda: now))

    class DelayedBackendOperation:
        def __enter__(self):
            nonlocal now
            now += 0.125

        def __exit__(self, exc_type, exc, traceback):
            return False

    def capture_query(root, action, query, path, limit, *, timeout=None, soft_timeout=None):
        captured.append(soft_timeout)
        return {"success": True, "backend": "serena"}

    monkeypatch.setattr(ext, "_backend_operation", lambda *args, **kwargs: DelayedBackendOperation())
    monkeypatch.setattr(ext, "_query_serena_locked", capture_query)
    try:
        result = ext.query_serena(str(root), "search", query="needle")
        assert result["success"] is True
        assert len(captured) == 1
        assert captured[0] == 0.875
    finally:
        ext.close()


def test_serena_session_retained_for_one_hour(tmp_path: Path):
    from local_ai_hub.external_tools import ExternalCodeIntelligence
    import time

    ext = ExternalCodeIntelligence({
        "server": {"state_dir": str(tmp_path / "state")},
        "code_intelligence": {
            "enabled": True,
            "serena_enabled": True,
            "max_sessions_per_backend": 5,
        },
    })
    try:
        assert ext.session_idle_ttl == 3600.0
        assert ext.max_sessions == 5

        class DummyClient:
            def __init__(self):
                self.closed = False
            def close(self):
                self.closed = True

        now = time.monotonic()
        # Add 5 project sessions touched recently (within 1 hour)
        for i in range(5):
            client = DummyClient()
            root_path = f"/path/to/project_{i}"
            ext._serena_sessions[root_path] = client
            ext._session_access["serena"][root_path] = now - (i * 600)  # 0m, 10m, 20m, 30m, 40m ago

        # Add 1 project session touched 65 minutes ago (3900s)
        old_client = DummyClient()
        old_root = "/path/to/old_project"
        ext._serena_sessions[old_root] = old_client
        ext._session_access["serena"][old_root] = now - 3900

        with ext._lock:
            evicted = ext._prune_sessions_locked()

        # Old project must be evicted
        assert old_client in evicted
        assert old_root not in ext._serena_sessions
        # The 5 projects active within the last hour must remain
        assert len(ext._serena_sessions) == 5
        for i in range(5):
            assert f"/path/to/project_{i}" in ext._serena_sessions
    finally:
        ext.close()


@pytest.mark.parametrize("value", [None, "plain text", [], 0, False])
def test_mcp_tool_result_rejects_non_object_protocol_values(value):
    result = MCPStdioClient._normalize_tool_result(value)

    assert result == {"success": False, "error": "MCP tool returned a non-object result"}


@pytest.mark.parametrize("value", [{}, {"content": "not a block list"}, {"content": None}])
def test_mcp_tool_result_requires_content_list(value):
    result = MCPStdioClient._normalize_tool_result(value)

    assert result == {"success": False, "error": "MCP tool returned invalid content"}


@pytest.mark.parametrize("value", [
    {"content": ["text"]},
    {"content": [{"type": "text"}]},
    {"content": [], "isError": "false"},
    {"content": [], "isError": 0},
])
def test_mcp_tool_result_rejects_malformed_blocks_and_error_flags(value):
    result = MCPStdioClient._normalize_tool_result(value)

    assert result["success"] is False


def test_stdio_mcp_invalid_tool_result_is_not_reported_as_success(tmp_path: Path):
    client = MCPStdioClient([sys.executable, str(_server(tmp_path))], startup_timeout=2, call_timeout=2)
    try:
        result = client.call_tool("invalid", {})
    finally:
        client.close()

    assert result == {"success": False, "error": "MCP tool returned a non-object result"}


def test_stdio_mcp_missing_tool_content_is_not_reported_as_success(tmp_path: Path):
    client = MCPStdioClient([sys.executable, str(_server(tmp_path))], startup_timeout=2, call_timeout=2)
    try:
        result = client.call_tool("empty", {})
    finally:
        client.close()

    assert result == {"success": False, "error": "MCP tool returned invalid content"}


@pytest.mark.parametrize("name, expected_error", [
    ("badblock", "MCP tool returned invalid content"),
    ("badflag", "MCP tool returned invalid error flag"),
])
def test_stdio_mcp_malformed_result_fields_are_not_reported_as_success(tmp_path: Path, name, expected_error):
    client = MCPStdioClient([sys.executable, str(_server(tmp_path))], startup_timeout=2, call_timeout=2)
    try:
        result = client.call_tool(name, {})
    finally:
        client.close()

    assert result == {"success": False, "error": expected_error}

