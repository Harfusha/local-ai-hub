import tomllib
from pathlib import Path

import pytest

from local_ai_hub.config import ConfigError, load_config
from local_ai_hub import mcp_server


@pytest.fixture(autouse=True)
def qualified_review_actions(monkeypatch):
    from capability_evidence_support import execution_manifest_for_operations

    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "balanced")
    monkeypatch.setattr(mcp_server.FEATURES, "local_semantic_analysis", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.FEATURES, "execution_manifest",
                        execution_manifest_for_operations([("local_ai_repo", "review_diff")]))


def test_mcp_timeout_defaults_are_in_the_consumed_section_and_user_override_wins(tmp_path):
    defaults = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "defaults.toml"
    raw = defaults.read_bytes()
    assert (Path(__file__).resolve().parents[1] / "defaults.toml").read_bytes() == raw
    parsed = tomllib.loads(raw.decode("utf-8"))
    expected = {
        "quick_timeout_seconds": 180,
        "context_timeout_seconds": 600,
        "model_timeout_seconds": 600,
        "long_timeout_seconds": 600,
        "host_tool_timeout_seconds": 900,
    }
    assert {key: parsed["mcp"].get(key) for key in expected} == expected
    assert not set(expected).intersection(parsed["mcp"]["response_budget"])

    (tmp_path / "defaults.toml").write_bytes(raw)
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n[mcp]\nlong_timeout_seconds = 77\n", encoding="utf-8")
    loaded = load_config(str(config), probe_hardware=False)
    assert loaded["mcp"]["long_timeout_seconds"] == 77
    assert loaded["mcp"]["quick_timeout_seconds"] == 180
    assert loaded["mcp"]["host_tool_timeout_seconds"] == 900
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n[mcp]\nlong_timeout_seconds = 0\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(str(config), probe_hardware=False)


def test_setup_preserves_existing_http_host_timeout_but_sets_default_for_new_entry(tmp_path):
    from tools import setup

    servers = {"local-ai": {"url": "http://127.0.0.1:11435/mcp"}}
    existing = tmp_path / "existing.toml"
    setup.codex_mcp_merge(existing, servers, False, tool_timeout=900)
    setup.codex_mcp_merge(existing, servers, False, tool_timeout=2400)
    assert tomllib.loads(existing.read_text(encoding="utf-8"))["mcp_servers"]["local-ai"]["tool_timeout_sec"] == 900

    fresh = tmp_path / "fresh.toml"
    setup.codex_mcp_merge(fresh, servers, False, tool_timeout=2400)
    assert tomllib.loads(fresh.read_text(encoding="utf-8"))["mcp_servers"]["local-ai"]["tool_timeout_sec"] == 2400


def test_mcp_timeout_fallbacks_leave_host_margin_and_honor_override(monkeypatch):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "MCP_CFG", {})
    assert mcp_server._timeout("model") == 600
    assert mcp_server._timeout("long") == 600
    assert mcp_server._timeout("context") == 600
    monkeypatch.setattr(mcp_server, "MCP_CFG", {"long_timeout_seconds": 1200})
    assert mcp_server._timeout("long") == 1200


def test_mcp_review_forwards_bounded_timeout_and_preserves_unknown(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server

    calls = []

    class Client:
        def post(self, endpoint, payload, **kwargs):
            calls.append((endpoint, kwargs.get("timeout")))
            return {"success": False, "error": "request outcome is unknown after a transport failure",
                    "request_id": "req-example", "outcome_unknown": True, "retryable": False, "terminal": True}

    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    monkeypatch.setattr(mcp_server, "MCP_CFG", {})
    result = mcp_server.local_ai_repo(action="review_diff", root=str(tmp_path))
    assert [call for call in calls if not call[0].startswith("/api/telemetry")] == [("/api/review/diff", 600)]
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["request_id"] == "req-example"


def test_review_transport_timeout_reports_unknown_without_duplicate_dispatch(tmp_path):
    import os
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from local_ai_hub.client import HubClient

    root = tmp_path / "repo"
    root.mkdir()
    template = tmp_path / "empty-template"
    template.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    subprocess.run(["git", "init", "-q", "--template", str(template), str(root)], env=env, check=True)
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path != "/api/review/diff":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"success":true}')
                return
            requests.append(self.path)
            started.set()
            release.wait(3)
            finished.set()
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"success":true}')
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = tmp_path / "client.toml"
    config.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n[server]\nport = {server.server_port}\n', encoding="utf-8")
    client = HubClient(config_path=str(config), auto_start=False)
    try:
        result = client.post("/api/review/diff", {"root": str(root), "task": "test"}, timeout=0.25)
        assert started.is_set()
        assert not finished.is_set()
        assert result["success"] is False
        assert result["outcome_unknown"] is True
        assert result["retryable"] is False
        assert result["request_id"]
        release.set()
        assert finished.wait(3)
        assert requests == ["/api/review/diff"]
    finally:
        release.set()
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_mcp_review_timeout_preserves_unknown_without_duplicate_dispatch(tmp_path):
    from capability_evidence_support import evidence
    from local_ai_hub.config import load_config
    from local_ai_hub.model_capability_matrix import current_hardware_fingerprint, current_host_identity

    import json
    import os
    import subprocess
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    root = tmp_path / "repo"
    root.mkdir()
    template = tmp_path / "empty-template"
    template.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_") and key not in {"LOCAL_AI_TENANT", "LOCAL_AI_HUB_TOKEN"}}
    subprocess.run(["git", "init", "-q", "--template", str(template), str(root)], env=env, check=True)
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path != "/api/review/diff":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"success":true}')
                return
            requests.append(self.path)
            started.set()
            release.wait(6)
            finished.set()
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"success":true}')
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = tmp_path / "client.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nport = {server.server_port}\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        'auto_start_ollama = false\n'
        '[hardware]\nprofile = "balanced"\n[features]\nlocal_semantic_analysis = true\n'
        '[mcp]\nlong_timeout_seconds = 1\n', encoding="utf-8"
    )
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    from local_ai_hub.state_lifecycle import write_state_version
    write_state_version(state_dir)
    synthetic_evidence = evidence()
    host_id = current_host_identity()
    synthetic_evidence["installed"][0]["host_id"] = host_id
    synthetic_evidence["host_results"][0].update(
        host_id=host_id,
        hardware_fingerprint=current_hardware_fingerprint(load_config(config)),
    )
    synthetic_evidence["qualifications"] = [
        synthetic_evidence["qualifications"][0] | {
            "task_kind": "repository_review",
            "purpose": "local_ai_repo.review_diff",
        }
    ]
    (state_dir / "model-capability-evidence.json").write_text(
        json.dumps(synthetic_evidence), encoding="utf-8"
    )
    env.update(LOCAL_AI_CONFIG=str(config), PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
               PYTHONDONTWRITEBYTECODE="1")
    # Bind the synthetic receipt to the host fingerprint with a balanced test profile.
    runner = (
        "import runpy; import local_ai_hub.config as config; "
        "config.load_mcp_config = config.load_config; "
        "runpy.run_module('local_ai_hub.mcp_server', run_name='__main__')"
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-c", runner],
                                   env=env, cwd=str(tmp_path))

    async def call():
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool("local_ai_repo", {"action": "review_diff", "root": str(root)})
                return json.loads(result.content[0].text)

    try:
        result = anyio.run(call)
        assert started.is_set(), json.dumps(result, indent=2)
        assert not finished.is_set()
        assert result["success"] is False
        assert result["outcome_unknown"] is True
        assert result["retryable"] is False
        assert result["request_id"]
        release.set()
        assert finished.wait(3)
        assert requests == ["/api/review/diff"]
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
