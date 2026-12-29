from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub.client import HubClient
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.static_capability_surface import (
    STATIC_SURFACE_MAX_BYTES, STATIC_SURFACE_PATH, build_static_capability_surface,
)


def _pair(tmp_path, monkeypatch, *, profile="high", primary="", vram=16384):
    path = tmp_path / "config.toml"
    state = tmp_path / "state"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        f'[hardware]\nprofile="{profile}"\nauto_tune=true\n'
        '[server]\nstate_dir=' + json.dumps(str(state)) + '\nport=11435\n'
        '[mcp_http]\nenabled=true\nport=11436\n'
        '[ollama]\nenabled=true\n'
        + ('[models]\nprimary=' + json.dumps(primary) + '\n' if primary else ""),
        encoding="utf-8",
    )
    def inventory(_requested):
        return {"profile": "high" if profile == "auto" else profile,
                "platform": "win32", "os": "windows", "arch": "AMD64",
                "ram": {"total_gb": 32, "available_gb": 12}, "gpus": [
                    {"vendor": "nvidia", "integrated": False, "name": "synthetic",
                     "vram_mb": vram}], "openvino_devices": [], "npus": [],
                "basalt": {"compatible": False}}
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", inventory)
    local = load_config(path, probe_hardware=False, include_capability_evidence=False)
    server = load_config(path, include_capability_evidence=False)
    return path, state, local, server


@pytest.fixture
def isolated_mcp(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.client_adapters.registry import ClientRegistry
    from local_ai_hub.ollama_subagents import OllamaSubagentCatalog

    _, state, local, server = _pair(tmp_path, monkeypatch)
    tools = {name: deepcopy(tool) for name, tool in mcp_server._ALL_REGISTERED_TOOLS.items()}
    monkeypatch.setattr(mcp_server.mcp._tool_manager, "_tools", dict(tools))
    monkeypatch.setattr(mcp_server, "_ALL_REGISTERED_TOOLS", tools)
    monkeypatch.setattr(mcp_server.local_ai_repo, "__annotations__", dict(mcp_server.local_ai_repo.__annotations__))
    monkeypatch.setattr(mcp_server.local_ai_repo, "__signature__", mcp_server.local_ai_repo.__signature__)
    monkeypatch.setattr(mcp_server, "_client_adapter", ClientRegistry.get(client_id="generic_mcp"))
    monkeypatch.setattr(mcp_server, "_SHARED_HTTP_TRANSPORT", False)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_ATTEMPTED", False)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_RECEIPT", None)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_FEATURES", None)
    monkeypatch.setattr(mcp_server, "CFG", local)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(local))
    monkeypatch.setattr(mcp_server, "PROFILE_CATALOG", OllamaSubagentCatalog(local))
    mcp_server._reconcile_feature_catalog(FeatureSet(local))
    return mcp_server, state, local, server


def _selectors(result):
    return {tool.name: tool.inputSchema["properties"][
        "detail" if tool.name == "local_ai_status" else "action"
    ]["enum"] for tool in result.tools}


def _deny(*_args, **_kwargs):
    pytest.fail("unexpected start, repeated query, hardware probe, or evidence read")


@pytest.mark.parametrize("outcome", ["valid", "missing", "unknown", "changed"])
def test_real_sdk_lists_use_one_passive_static_receipt_and_never_mode_regenerate(
    isolated_mcp, monkeypatch, outcome
):
    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub.operational_mode import set_operational_mode

    module, state, local, server = isolated_mcp
    assert not module.FEATURES.tasks and FeatureSet(server).complex_text_enabled
    code, receipt = build_static_capability_surface(server)
    assert code == 200
    if outcome == "missing":
        receipt = None
    elif outcome == "unknown":
        receipt = {"success": True, "surface": "static"}
    elif outcome == "changed":
        receipt = {**receipt, "config_revision": "a" * 64}
    requests = []
    monkeypatch.setattr(module.CLIENT._client, "read_static_capability_surface", lambda: requests.append("static") or receipt)
    monkeypatch.setattr(module.CLIENT, "ensure_server", _deny)
    monkeypatch.setattr(module.CLIENT, "post", _deny)
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _deny)
    monkeypatch.setattr("local_ai_hub.model_capability_matrix.load_capability_evidence", _deny)

    async def observe():
        async with create_connected_server_and_client_session(module.mcp) as session:
            first = await session.list_tools()
            same = []
            for mode in ("active", "gaming", "preprocessing", "maintenance"):
                set_operational_mode(state, mode)
                same.append(await session.list_tools())
            return first, same
    first, following = asyncio.run(observe())
    selectors = _selectors(first)
    assert requests == ["static"]
    assert all(_selectors(page) == selectors for page in following)
    assert all(page.model_dump() == first.model_dump() for page in following)
    assert "status" in selectors["local_ai_task"] and "compress" in selectors["local_ai_task"]
    assert "review_diff" in selectors["local_ai_repo"]
    assert "get" in selectors["local_ai_work"]
    enabled = outcome == "valid"
    assert ("assist" in selectors["local_ai_task"]) is enabled
    assert ("reason" in selectors["local_ai_task"]) is enabled
    assert ("submit" in selectors["local_ai_work"]) is enabled
    # The fixture also supports explicitly named Ollama vision models,
    # independent of discovery of a configured default text model.
    assert FeatureSet(local).vision and FeatureSet(server).vision
    assert "vision" in selectors["local_ai_task"]
    assert module._validated_static_surface_active() is enabled


def test_verified_profile_surface_reaches_backend_and_keeps_scope_validation(isolated_mcp, monkeypatch, tmp_path):
    from local_ai_hub.mcp_tools_task import local_ai_task
    module, state, local, server = isolated_mcp
    assert not module.PROFILE_CATALOG.enabled and FeatureSet(server).subagents
    status, receipt = build_static_capability_surface(server)
    assert status == 200 and module._adopt_static_surface(receipt)
    assert module._validated_static_surface_active() and module.FEATURES.subagents
    calls = []
    monkeypatch.setattr(module.CLIENT, "post", lambda path, payload, **kw: calls.append((path, payload)) or
                        {"success": True, "job_id": "job-fixture", "state": "queued"})
    monkeypatch.setattr(module, "_load_task_context", _deny)
    args = {"action": "submit", "job_action": "delegate", "task": "bounded fixture",
            "root": str(tmp_path), "profile": "qwen-explorer"}
    result = local_ai_task(**args)
    assert result["success"] is True and len(calls) == 1
    assert calls[0][0] == "/api/async-jobs"
    assert calls[0][1]["profile"] == "qwen-explorer"
    assert "model" not in calls[0][1]  # no fabricated role/model identity
    for changes in ({"profile": "foreign-profile"}, {"root": ""}, {"root": "relative"},
                    {"model": " invalid "}, {"profile": "qwen-explorer", "action": "compress", "text": "fixture"}):
        rejected = local_ai_task(**{**args, **changes})
        assert rejected["success"] is False
    assert len(calls) == 1
    # A replaced local feature snapshot invalidates the static receipt owner.
    monkeypatch.setattr(module, "FEATURES", FeatureSet(server))
    assert not module._validated_static_surface_active()
    assert local_ai_task(**args)["success"] is False
    assert len(calls) == 1


@pytest.mark.parametrize("reply", ["valid", "unavailable", "invalid_json", "oversize", "wrong_request"])
def test_passive_client_never_starts_or_retries_and_reads_exact_static_path(tmp_path, monkeypatch, reply):
    path, _, _, _ = _pair(tmp_path, monkeypatch)
    client = HubClient(config_path=str(path), auto_start=True)
    calls = []
    def open_once(method, path, body, headers, timeout, **kwargs):
        calls.append((method, path, body, timeout, kwargs))
        if reply == "unavailable":
            raise OSError("fixture absent")
        if reply == "wrong_request":
            return b'{"success":true,"surface":"static","request_id":"req_wrong"}'
        if reply == "invalid_json":
            return b"not-json"
        if reply == "oversize":
            return b"x" * (STATIC_SURFACE_MAX_BYTES + 1)
        return b'{"success":true,"surface":"static"}'
    monkeypatch.setattr(client, "_open", open_once)
    monkeypatch.setattr(client, "ensure_server", _deny)
    monkeypatch.setattr(client, "_online", _deny)
    monkeypatch.setattr(client, "get", _deny)
    try:
        result = client.read_static_capability_surface()
        assert len(calls) == 1
        method, target, body, timeout, kwargs = calls[0]
        assert (method, target, body) == ("GET", STATIC_SURFACE_PATH, None)
        assert 0 < timeout <= 0.5
        assert kwargs == {"operational_action": "brief", "requires_heavy_work": False}
        assert result == ({"success": True, "surface": "static"} if reply == "valid" else None)
    finally:
        client.close()


def test_actual_pooled_static_response_read_is_bounded_and_connection_discarded(tmp_path, monkeypatch):
    path, _, _, _ = _pair(tmp_path, monkeypatch)
    client = HubClient(config_path=str(path), auto_start=True)
    sizes, dropped = [], []
    class Response:
        status = 200
        will_close = False
        def read(self, size=None):
            sizes.append(size)
            return b"x" * (STATIC_SURFACE_MAX_BYTES + 1)
    class Connection:
        sock = SimpleNamespace(settimeout=lambda *_: None)
        def request(self, *_args, **_kwargs): pass
        def getresponse(self): return Response()
        def close(self): dropped.append(True)
    conn = Connection()
    monkeypatch.setattr(client, "_connection", lambda *_: conn)
    monkeypatch.setattr(client, "_drop_connection", lambda: conn.close())
    monkeypatch.setattr(client, "ensure_server", _deny)
    assert client.read_static_capability_surface() is None
    assert sizes == [STATIC_SURFACE_MAX_BYTES + 1] and dropped == [True]


def test_owned_client_snapshot_never_rereads_or_retargets_endpoint(tmp_path, monkeypatch):
    path, _, _, server = _pair(tmp_path, monkeypatch)
    from local_ai_hub import client as client_module
    monkeypatch.setattr(client_module, "load_config", _deny)
    client = HubClient(config_path=str(path), _loaded_config=server)
    try:
        assert client.config == server and client.config is not server
        assert client.config["models"] is not server["models"]
        assert client.base_url == "http://127.0.0.1:11435"
        with pytest.raises(ValueError, match="identity differs"):
            HubClient(config_path=str(tmp_path / "foreign.toml"), _loaded_config=server)
    finally:
        client.close()


def test_shared_bootstrap_context_preserves_exact_owner_and_restores_nested_scopes():
    from local_ai_hub.mcp_transport_identity import shared_http_bootstrap, shared_http_bootstrap_active, shared_http_bootstrap_config
    owner = {"fixture": True}
    assert not shared_http_bootstrap_active() and shared_http_bootstrap_config() is None
    with shared_http_bootstrap(owner):
        assert shared_http_bootstrap_active() and shared_http_bootstrap_config() is owner
        with shared_http_bootstrap():
            assert shared_http_bootstrap_config() is owner
        with pytest.raises(RuntimeError):
            with shared_http_bootstrap({"other": True}):
                raise RuntimeError("fixture")
        assert shared_http_bootstrap_config() is owner
    assert not shared_http_bootstrap_active() and shared_http_bootstrap_config() is None


def test_actual_supervisor_binds_preloaded_generic_schema_to_exact_owner(isolated_mcp, monkeypatch):
    from local_ai_hub import mcp_http
    from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
    from local_ai_hub.supervisor import Supervisor

    module, _, local, server = isolated_mcp
    client = HubClient(config_path=local["_config_path"], auto_start=False)
    monkeypatch.setattr(module, "CLIENT", _MCPHubClientAdapter(client))
    monkeypatch.setattr(module, "PROJECTOR", module.PROJECTOR)
    monkeypatch.setattr(module, "AGENT_NAME", module.AGENT_NAME)
    monkeypatch.setattr(client, "read_static_capability_surface", _deny)
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _deny)
    events = []
    class FakeService:
        def __init__(self, *, port):
            events.append(("service", port))
        def start(self):
            events.append("start")
        def stop(self):
            events.append("stop")
    monkeypatch.setattr(mcp_http, "HTTPMCPService", FakeService)
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = server
    supervisor.config_path = server["_config_path"]
    supervisor._mcp_http = None
    try:
        # A preloaded client bound to another raw configuration is never
        # silently retargeted even when the module-level fixture matches.
        client.config["_static_capability_config_revision"] = "b" * 64
        with pytest.raises(RuntimeError, match="owner configuration differs"):
            supervisor._start_mcp_http()
        assert events == []
        client.config["_static_capability_config_revision"] = local["_static_capability_config_revision"]
        supervisor._start_mcp_http()
        assert module._SHARED_HTTP_TRANSPORT and module.CLIENT.agent == "generic_mcp"
        assert module.CFG == server and module.FEATURES.complex_text_enabled
        assert module.PROFILE_CATALOG.enabled and "submit" in module.FEATURES.supported_work_actions()
        assert module._STATIC_SURFACE_RECEIPT is None
        supervisor._stop_mcp_http()
        assert events == [("service", 11436), "start", "stop"]
    finally:
        client.close()


@pytest.mark.parametrize("owned", [False, True])
def test_actual_mcp_import_reuses_deferred_or_supervisor_snapshot_without_probe(tmp_path, monkeypatch, owned):
    path, _, _, server = _pair(tmp_path, monkeypatch, profile="auto")
    source_root = Path(__file__).resolve().parents[1]
    code = r'''
import contextlib,json,sys
from unittest.mock import patch
from local_ai_hub import client, config
from local_ai_hub.mcp_transport_identity import shared_http_bootstrap
path=sys.argv[1]
owner=json.load(sys.stdin.buffer)
calls=[]
original=config.load_config
def load(path,*args,**kwargs):
    calls.append((path,kwargs))
    return original(path,*args,**kwargs)
def forbidden(*args,**kwargs): raise AssertionError("unexpected physical discovery or extra static request")
with patch.object(client,"load_config",load), patch.object(config,"load_config",load), patch("local_ai_hub.hardware.detect_hardware",forbidden), patch.object(client.HubClient,"read_static_capability_surface",forbidden,create=True):
    with shared_http_bootstrap(owner) if owner else contextlib.nullcontext():
        from local_ai_hub import mcp_server
    if owner:
        assert calls == []
        assert mcp_server.CFG["_config_path"] == owner["_config_path"]
        assert mcp_server.FEATURES.complex_text_enabled
        assert mcp_server.CLIENT.agent == "generic_mcp"
        assert not mcp_server.CFG["_hardware"].get("inventory_deferred")
    else:
        assert calls == [(path,{"probe_hardware":False,"include_capability_evidence":False})],calls
        assert mcp_server.CFG["_hardware"]["inventory_deferred"] is True
        assert not mcp_server.FEATURES.tasks
    print("owned" if owner else "deferred",len(calls))
'''
    env = dict(os.environ)
    env["LOCAL_AI_CONFIG"] = str(tmp_path / "ambient-foreign.toml") if owned else str(path)
    env["LOCAL_AI_AGENT"] = "opencode"
    env["LOCAL_AI_AGENT_PROFILE"] = "opencode"
    # The test runner already supplies isolated dependencies/config guards.
    env["PYTHONPATH"] = str(source_root / "src") + os.pathsep + env.get("PYTHONPATH", "")
    # The complete supervisor snapshot can exceed the Windows command line limit.
    result = subprocess.run([sys.executable, "-B", "-c", code, str(path)], env=env,
                            input=json.dumps(server if owned else None),
                            capture_output=True, text=True, timeout=15, check=False)
    assert result.returncode == 0, result.stderr[-3000:]
    assert result.stdout.strip().endswith("owned 0" if owned else "deferred 1")
