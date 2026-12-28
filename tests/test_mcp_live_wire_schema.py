from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
from queue import Queue
import time
from pathlib import Path

import pytest

from local_ai_hub.config import load_config
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.operation_contracts import (
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    operation_tool_input_schema,
    operation_tool_output_schema,
)
from mcp_stdio_catalog_support import explicit_catalog_environment, stdio_catalog


@pytest.mark.parametrize("agent", ["codex", "opencode"])
@pytest.mark.parametrize("profile", HARDWARE_PROFILE_ORDER)
def test_stdio_handshake_publishes_all_registry_input_and_output_schemas(
    tmp_path: Path, agent: str, profile: str,
) -> None:
    from local_ai_hub import mcp_server

    root = Path(__file__).resolve().parents[1]
    env, features = explicit_catalog_environment(tmp_path, root=root, profile=profile)
    env["LOCAL_AI_AGENT"] = agent
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "contract-test", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]

    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "local_ai_hub.mcp_server"],
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    stdout_lines: Queue[str | None] = Queue()
    stderr_lines: list[str] = []

    def read_stdout() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            stdout_lines.put(line)
        stdout_lines.put(None)

    def read_stderr() -> None:
        assert process.stderr is not None
        stderr_lines.extend(process.stderr)

    stdout_reader = threading.Thread(target=read_stdout, daemon=True)
    stderr_reader = threading.Thread(target=read_stderr, daemon=True)
    stdout_reader.start()
    stderr_reader.start()

    def send(message: dict[str, object]) -> None:
        assert process.stdin is not None
        process.stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
        process.stdin.flush()

    def receive(response_id: int) -> dict[str, object]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                line = stdout_lines.get(timeout=max(0.01, deadline - time.monotonic()))
            except Exception as exc:
                raise AssertionError(
                    f"stdio MCP response {response_id} timed out; stderr={''.join(stderr_lines)[-2000:]}"
                ) from exc
            if line is None:
                raise AssertionError(
                    f"stdio MCP exited before response {response_id}; stderr={''.join(stderr_lines)[-2000:]}"
                )
            if not line.strip():
                continue
            response = json.loads(line)
            if response.get("id") == response_id:
                return response
        raise AssertionError(
            f"stdio MCP response {response_id} timed out; stderr={''.join(stderr_lines)[-2000:]}"
        )

    try:
        send(messages[0])
        initialize = receive(1)
        send(messages[1])
        send(messages[2])
        tool_list = receive(2)
    finally:
        if process.stdin is not None:
            process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        stdout_reader.join(timeout=1)
        stderr_reader.join(timeout=1)
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()

    assert process.returncode == 0, "".join(stderr_lines)[-2000:]
    assert initialize.get("result", {}).get("protocolVersion") == "2025-06-18"
    wire_tools = {tool["name"]: tool for tool in tool_list["result"]["tools"]}
    enabled_tools = set(features.enabled_tools)
    assert set(wire_tools) == enabled_tools
    generated = generate_mcp_tool_schemas(load_config(env["LOCAL_AI_CONFIG"], probe_hardware=False))
    assert set(generated) == enabled_tools

    for name, selector, default in (
        ("local_ai_status", "detail", "brief"),
        ("local_ai_artifact", "action", "get"),
    ):
        schema = wire_tools[name]["inputSchema"]
        assert selector not in schema.get("required", []), name
        assert schema["properties"][selector]["default"] == default

    if agent == "opencode":
        schema = wire_tools["local_ai_coord"]["inputSchema"]
        from jsonschema import Draft202012Validator

        # The compact client still receives focused conditional validation,
        # without an outer allOf that can obscure the main object schema.
        assert "allOf" not in schema
        assert schema.get("if") == {} and schema["then"]["allOf"]
        assert len(json.dumps(schema, separators=(",", ":"))) < 40000
        validator = Draft202012Validator(schema)
        assert validator.is_valid({"action": "plan_catalog", "limit": 32})
        assert not validator.is_valid({"action": "plan_catalog", "limit": 33})
        assert validator.is_valid({"action": "operations_inventory", "kind": "async_jobs", "limit": 100})
        assert not validator.is_valid({"action": "operations_inventory", "kind": "not_a_kind", "limit": 100})
        assert not validator.is_valid({"action": "operations_inventory", "kind": "async_jobs", "limit": 101})

    for name in enabled_tools:
        selector = OPERATION_CONTRACTS[name]["selector_field"]
        selector_schema = wire_tools[name]["inputSchema"]["properties"][selector]
        assert selector_schema["enum"] == generated[name]["parameters"]["properties"][selector]["enum"]
        expected_input = operation_tool_input_schema(name, features, compact=agent == "opencode")
        if name == "local_ai_task":
            expected_input["properties"]["request_id"] = {
                "type": "string", "default": "",
                "description": "Stable async-job idempotency key and request correlation ID.",
            }
            non_async_actions = sorted(set(mcp_server.operation_actions(name, features)) - {"submit", "status", "wait", "result", "cancel"})
            if non_async_actions:
                expected_input.setdefault("if", {})
                expected_input.setdefault("then", {}).setdefault("allOf", []).append({
                    "if": {"properties": {"action": {"enum": non_async_actions}}, "required": ["action"]},
                    "then": {"not": {"required": ["request_id"]}},
                })
        assert wire_tools[name]["inputSchema"] == expected_input, name
        assert wire_tools[name]["outputSchema"] == operation_tool_output_schema(name, features), name


def _isolated_config(tmp_path: Path) -> tuple[Path, Path, int]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = int(listener.getsockname()[1])
    state_dir = tmp_path / "hub-state"
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "[local_ai_hub]\n"
        "config_schema_version = 1\n"
        "[server]\n"
        'bind = "127.0.0.1"\n'
        f"port = {port}\n"
        f'state_dir = "{state_dir.as_posix()}"\n'
        "[hardware]\n"
        'profile = "cpu"\n'
        "[headless]\n"
        "manage_ollama = false\n"
        "[llama_cpp]\n"
        'mode = "off"\n'
        "[client]\n"
        "startup_wait_seconds = 20.0\n"
        "startup_poll_seconds = 0.1\n"
        "health_timeout_seconds = 0.5\n"
        "max_request_timeout_seconds = 40.0\n"
        "[features]\n"
        "status = true\n"
        "repo = true\n"
        "tasks = true\n"
        "vision = true\n"
        "rag = true\n"
        "commands = true\n"
        "coord = true\n"
        "artifacts = true\n"
        "agent_os = true\n"
        "work_orchestrator = true\n",
        encoding="utf-8",
    )
    return config_path, state_dir, port


def _mcp_env(root: Path, config_path: Path, extra_pythonpath: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["LOCAL_AI_CONFIG"] = str(config_path)
    parts = [str(root / "src")]
    if extra_pythonpath is not None:
        parts.insert(0, str(extra_pythonpath))
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def test_module_entrypoint_runs_the_canonical_mcp_instance(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env, _ = explicit_catalog_environment(tmp_path, root=root)
    script = """
import runpy
from mcp.server.fastmcp import FastMCP

def require_canonical_instance(server):
    from local_ai_hub import mcp_server
    assert server is mcp_server.mcp, 'the module entrypoint initialized a second MCP server'

FastMCP.run = require_canonical_instance
runpy.run_module('local_ai_hub.mcp_server', run_name='__main__')
"""
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script], cwd=root, env=env,
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]


@pytest.mark.parametrize("receipt_state", ["current", "missing", "stale"])
def test_stdio_auto_profile_exposes_manual_model_field_for_semantic_actions(
    tmp_path: Path, monkeypatch, receipt_state: str,
) -> None:
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.static_capability_surface import build_static_capability_surface

    root = Path(__file__).resolve().parents[1]
    env, _ = explicit_catalog_environment(tmp_path, root=root, profile="auto")
    config_path = Path(env["LOCAL_AI_CONFIG"])
    config_path.write_text(config_path.read_text(encoding="utf-8") +
                           '\n[models]\nprimary="fixture:3b"\n[ollama]\nenabled=true\n', encoding="utf-8")
    deferred = FeatureSet(load_config(config_path, probe_hardware=False, include_capability_evidence=False))
    assert deferred.complex_text_enabled  # A configured text route is discoverable before probing.
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda _profile: {
        "profile": "high", "platform": "win32", "os": "windows", "arch": "AMD64",
        "ram": {"total_gb": 32, "available_gb": 12}, "gpus": [
            {"vendor": "nvidia", "integrated": False, "name": "synthetic", "vram_mb": 16384},
        ], "openvino_devices": [], "npus": [], "basalt": {"compatible": False},
    })
    server = load_config(config_path, include_capability_evidence=False)
    assert FeatureSet(server).complex_text_enabled
    status, receipt = build_static_capability_surface(server)
    assert status == 200 and receipt["config_revision"] == server["_static_capability_config_revision"]
    if receipt_state == "missing":
        receipt = None
    elif receipt_state == "stale":
        receipt = {**receipt, "config_revision": "a" * 64}
    # The parent builds the real static receipt from synthetic configured
    # inventory. The child exercises its authentic stdio discovery/adoption;
    # only the passive transport response is substituted, not its validation.
    env["PYTHONPATH"] = str(tmp_path) + os.pathsep + env["PYTHONPATH"]
    env["LOCAL_AI_AGENT"] = "codex"
    passive_log = tmp_path / "passive-reads.log"
    (tmp_path / "sitecustomize.py").write_text(
        "from pathlib import Path\n"
        "from local_ai_hub import hardware\n"
        "from local_ai_hub.client import HubClient\n"
        "def no_probe(*args, **kwargs):\n    raise AssertionError('stdio must defer hardware discovery')\n"
        "hardware.detect_hardware = no_probe\n"
        "def passive(self):\n"
        "    with Path(" + repr(str(passive_log)) + ").open('a', encoding='utf-8') as log:\n"
        "        log.write('static\\n')\n"
        "    return " + repr(receipt) + "\n"
        "HubClient.read_static_capability_surface = passive\n",
        encoding="utf-8",
    )
    _, catalog = stdio_catalog(
        [sys.executable, "-B", "-m", "local_ai_hub.mcp_server"], cwd=root, env=env,
        initialize_params={
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "auto-profile-test", "version": "1"},
        },
    )

    tools = {tool["name"]: tool for tool in catalog["tools"]}
    task_schema = tools["local_ai_task"]["inputSchema"]
    actions = set(task_schema["properties"]["action"]["enum"])
    expected = FeatureSet(server) if receipt_state == "current" else deferred
    assert passive_log.read_text(encoding="utf-8").splitlines() == ["static"]
    assert actions == set(expected.supported_task_actions())
    semantic = {"review", "reason", "second_opinion"}
    assert semantic <= actions
    assert "model" in task_schema["properties"]
    assert "compress" in actions and "status" in actions


def test_mcp_adapter_leaves_cold_start_to_hub_client() -> None:
    from local_ai_hub.mcp_server import _MCPHubClientAdapter

    class Client:
        auto_start = True
        startup_wait = 20.0
        max_request_timeout = 40.0

        def request(self, path: str, payload: dict[str, object] | None = None) -> None:
            return None

        def ensure_server(self, timeout: float | None = None) -> bool:
            self.startup_timeout = timeout
            return True

        def get(self, path: str, **kwargs: object) -> dict[str, bool]:
            self.request_kwargs = kwargs
            return {"success": True}

    client = Client()
    result = _MCPHubClientAdapter(client).get("/api/live/status")

    assert result == {"success": True}
    assert not hasattr(client, "startup_timeout")
    assert "startup_preflight_complete" not in client.request_kwargs


def test_mcp_sdk_absence_keeps_importable_fallback(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    config_path, _state_dir, _port = _isolated_config(tmp_path)
    script = r"""
import builtins
real_import = builtins.__import__
def without_mcp(name, *args, **kwargs):
    if name == "mcp" or name.startswith("mcp."):
        raise ImportError("MCP SDK deliberately unavailable")
    return real_import(name, *args, **kwargs)
builtins.__import__ = without_mcp
from local_ai_hub import mcp_server
from local_ai_hub.operation_contracts import OPERATION_CONTRACTS
assert mcp_server.FastMCP is None
registered = {tool.__name__ for tool in mcp_server.mcp.tools}
assert "local_ai_status" in registered
assert registered <= set(OPERATION_CONTRACTS)
try:
    mcp_server.mcp.run()
except SystemExit as exc:
    assert "Missing MCP dependency" in str(exc)
else:
    raise AssertionError("missing SDK fallback unexpectedly ran")
print("fallback-ok")
"""
    env = _mcp_env(root, config_path)
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    assert "fallback-ok" in completed.stdout


_READINESS_PROBE = """
import json as _json, os as _os, time as _time
import urllib.request as _request
from urllib.error import HTTPError as _HTTPError, URLError as _URLError
_original_urlopen = _request.urlopen
_probe_count = 0
def _observed_urlopen(request, *args, **kwargs):
    global _probe_count
    url = getattr(request, "full_url", request)
    if url != _os.environ.get("LOCAL_AI_TEST_READY_URL") or _probe_count >= 512:
        return _original_urlopen(request, *args, **kwargs)
    _probe_count += 1
    started = _time.monotonic()
    record = {"elapsed": round(started - float(_os.environ["LOCAL_AI_TEST_STARTED"]), 3)}
    try:
        response = _original_urlopen(request, *args, **kwargs)
        record["status"] = response.status
        return response
    except Exception as exc:
        record["exception"] = type(exc).__name__
        if isinstance(exc, _HTTPError):
            record["status"] = exc.code
        if isinstance(exc, _URLError):
            record["reason_type"] = type(exc.reason).__name__
        raise
    finally:
        record["duration"] = round(_time.monotonic() - started, 3)
        try:
            with open(_os.environ["LOCAL_AI_TEST_READY_LOG"], "a", encoding="utf-8") as stream:
                stream.write(_json.dumps(record) + "\\n")
        except OSError:
            pass
_request.urlopen = _observed_urlopen
"""


def test_stdio_status_call_cold_starts_isolated_hub_and_cleans_up(tmp_path: Path) -> None:
    from local_ai_hub.process_utils import pid_alive, terminate_tree

    root = Path(__file__).resolve().parents[1]
    config_path, state_dir, port = _isolated_config(tmp_path)
    child_log = tmp_path / "children.txt"
    sitecustomize = tmp_path / "sitecustomize.py"
    sitecustomize.write_text(
        "import os, subprocess\n"
        "_popen = subprocess.Popen\n"
        "class _TrackedPopen(_popen):\n"
        "    def __init__(self, *args, **kwargs):\n"
        "        super().__init__(*args, **kwargs)\n"
        "        command = kwargs.get('args', args[0] if args else ())\n"
        "        if isinstance(command, str):\n"
        "            command = command.split()\n"
        "        command = list(command or ())\n"
        "        if '-m' in command and any(part.startswith('local_ai_hub') for part in command):\n"
        "            with open(os.environ['LOCAL_AI_TEST_CHILD_LOG'], 'a', encoding='ascii') as stream:\n"
        "                stream.write(str(self.pid) + '\\n')\n"
        "subprocess.Popen = _TrackedPopen\n" + _READINESS_PROBE,
        encoding="utf-8",
    )
    env = _mcp_env(root, config_path, tmp_path)
    env["LOCAL_AI_TEST_CHILD_LOG"] = str(child_log)
    ready_log = tmp_path / "readiness.jsonl"
    started = time.monotonic()
    env["LOCAL_AI_TEST_READY_URL"] = f"http://127.0.0.1:{port}/ready"
    env["LOCAL_AI_TEST_READY_LOG"] = str(ready_log)
    env["LOCAL_AI_TEST_STARTED"] = str(started)
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "cold-start-test", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "local_ai_status",
                "arguments": {"detail": "brief"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "local_ai_coord",
                "arguments": {"action": "gpu_reservation_status"},
            },
        },
    ]
    assert not (state_dir / "hub.pid").exists()
    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", port)) != 0
    import threading

    completed = None
    process = None
    stdout_reader = None
    stderr_reader = None
    try:
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "local_ai_hub.mcp_server"],
            cwd=root,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        stdout_lines = []
        stderr_lines = []
        stdout_reader = threading.Thread(
            target=lambda: stdout_lines.extend(process.stdout), daemon=True
        )
        stderr_reader = threading.Thread(
            target=lambda: stderr_lines.extend(process.stderr), daemon=True
        )
        stdout_reader.start()
        stderr_reader.start()

        def send(rows):
            process.stdin.write("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))
            process.stdin.flush()

        def wait_for_responses(pending: set[int], timeout: float) -> None:
            deadline = time.monotonic() + timeout
            consumed = 0
            while pending and time.monotonic() < deadline:
                for line in stdout_lines[consumed:]:
                    consumed += 1
                    if line.strip():
                        pending.discard(json.loads(line).get("id"))
                if not pending or process.poll() is not None:
                    break
                time.sleep(0.05)
            assert not pending, f"MCP responses missing for {sorted(pending)}: {''.join(stderr_lines)[-2000:]}"

        send(messages[:1])
        wait_for_responses({1}, timeout=15)
        send(messages[1:])
        wait_for_responses({2, 3}, timeout=45)
        process.stdin.close()
        try:
            process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            terminate_tree(process.pid, grace_seconds=2.0)
            process.wait(timeout=5)
        stdout_reader.join(timeout=5)
        stderr_reader.join(timeout=5)
        completed = subprocess.CompletedProcess(
            process.args,
            process.returncode,
            "".join(stdout_lines),
            "".join(stderr_lines),
        )
        assert completed.returncode == 0, completed.stderr[-2000:]
        responses = [
            json.loads(line) for line in completed.stdout.splitlines() if line.strip()
        ]
        initialize = next(item for item in responses if item.get("id") == 1)
        assert initialize.get("result", {}).get("protocolVersion") == "2025-06-18"
        response = next((item for item in responses if item.get("id") == 2), None)
        assert response is not None, (
            f"missing JSON-RPC response id=2; stdout_tail={completed.stdout[-1400:]!r}; "
            f"stderr_tail={completed.stderr[-1400:]!r}"
        )
        result = response.get("result", {})
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            payload = next(
                json.loads(block["text"])
                for block in result.get("content", [])
                if block.get("type") == "text"
            )
        if payload.get("success") is not True:
            from collections import deque

            observations = []
            if ready_log.is_file():
                with ready_log.open(encoding="utf-8") as stream:
                    observations = list(deque(stream, maxlen=12))
            fields = ("success", "status_code", "terminal", "retryable",
                      "request_not_sent", "outcome_unknown", "connection_refused")
            safe_payload = {key: payload[key] for key in fields if key in payload}
            pytest.fail(
                f"cold start failed after {time.monotonic() - started:.3f}s; "
                f"status={safe_payload}; readiness={''.join(observations)!r}"
            )
        gpu_response = next((item for item in responses if item.get("id") == 3), None)
        assert gpu_response is not None, completed.stdout[-1400:]
        gpu_result = gpu_response.get("result", {})
        gpu_payload = gpu_result.get("structuredContent")
        if not isinstance(gpu_payload, dict):
            gpu_payload = next(
                json.loads(block["text"])
                for block in gpu_result.get("content", [])
                if block.get("type") == "text"
            )
        assert gpu_payload.get("success") is True, gpu_payload
        assert (state_dir / "hub.pid").is_file()
        assert child_log.is_file()
    finally:
        if process is not None and process.poll() is None:
            if process.stdin is not None:
                process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                terminate_tree(process.pid, process_handle=process, grace_seconds=2.0)
                process.wait(timeout=5)
        stop_env = dict(env)
        pids: set[int] = set()
        if child_log.is_file():
            pids.update(int(line) for line in child_log.read_text(encoding="ascii").splitlines() if line.strip())
        for name in ("supervisor.pid", "hub.pid"):
            try:
                pids.add(int((state_dir / name).read_text(encoding="utf-8").strip()))
            except (OSError, ValueError):
                pass
        try:
            stopped = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "from tools import service; service.kill_supervisor(); service.kill_hub()",
                ],
                cwd=root, env=stop_env, capture_output=True, text=True, timeout=20, check=False,
            )
            assert stopped.returncode == 0, stopped.stderr[-1000:]
        finally:
            for pid in pids:
                terminate_tree(pid, grace_seconds=2.0)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and any(pid_alive(pid) for pid in pids):
            time.sleep(0.1)
        alive = sorted(pid for pid in pids if pid_alive(pid))
        if process is not None:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
        for reader in (stdout_reader, stderr_reader):
            if reader is not None:
                reader.join(timeout=5)
        assert not alive, f"orphan Hub processes remain: {alive}; stderr={getattr(completed, 'stderr', '')[-1000:]}"


def test_stdio_main_does_not_gate_handshake_on_hub_startup(monkeypatch) -> None:
    from local_ai_hub import mcp_server

    startup_calls: list[float | None] = []
    run_calls: list[bool] = []

    def fail_startup(*, timeout=None):
        startup_calls.append(timeout)
        return False

    monkeypatch.setattr(mcp_server.CLIENT, "ensure_server", fail_startup)
    monkeypatch.setattr(mcp_server.mcp, "run", lambda: run_calls.append(True))

    mcp_server.main()

    assert startup_calls == []
    assert run_calls == [True]
