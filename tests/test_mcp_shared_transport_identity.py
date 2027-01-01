"""Shared HTTP transport identity is explicit, never inherited provider state."""
from __future__ import annotations

import ast
import asyncio
import builtins
import contextlib
import os
import types
from pathlib import Path

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from local_ai_hub.client_adapters.registry import ClientRegistry
from local_ai_hub.mcp_http import create_app
from local_ai_hub.mcp_transport_identity import shared_http_bootstrap, shared_http_bootstrap_active


ROOT = Path(__file__).resolve().parents[1]


def _tree(name):
    return ast.parse((ROOT / "src" / "local_ai_hub" / name).read_text(encoding="utf-8"))


def _execute_nodes(nodes, namespace):
    tree = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *nodes,
    ], type_ignores=[])
    exec(compile(ast.fix_missing_locations(tree), "exact-mcp-identity-excerpt.py", "exec"), namespace)


def _identity_namespace(ambient):
    """Run exact module bootstrap assignments/functions without importing Hub state."""
    tree = _tree("mcp_server.py")
    assignments = {"_SHARED_HTTP_TRANSPORT", "AGENT_NAME", "_client_adapter"}
    functions = {"_build_mcp_client", "prepare_shared_http_transport", "_adoption_client_identity"}

    class FakeClient:
        def __init__(self, *, config_path, auto_start, _loaded_config=None):
            self.agent = ambient.get("LOCAL_AI_AGENT_PROFILE") or ambient.get("LOCAL_AI_AGENT") or "generic"
            self.config_path = config_path
            self.auto_start = auto_start
            self.loaded_config = _loaded_config

    namespace = {
        "_SHARED_HTTP_TRANSPORT": False, "shared_http_bootstrap_active": shared_http_bootstrap_active,
        "_STATIC_SURFACE_RECEIPT": None, "_STATIC_SURFACE_FEATURES": None, "_STATIC_SURFACE_ATTEMPTED": False,
        "_STATIC_RECONNECT_REVISION": None,
        "os": types.SimpleNamespace(environ=ambient), "ClientRegistry": ClientRegistry,
        "HubClient": FakeClient, "_MCPHubClientAdapter": lambda client: client,
    }
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id in assignments for target in node.targets):
            nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in functions:
            nodes.append(node)
    _execute_nodes(nodes, namespace)
    namespace["CLIENT"] = namespace["_build_mcp_client"]("fixture-config")
    return namespace


def _finalization_adapter(services):
    """Evaluate the exact mcp_wire adapter expression, not a copied policy."""
    tree = _tree("mcp_wire.py")
    assignment = next(node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "active_adapter" for target in node.targets))
    expression = ast.Expression(body=assignment.value)
    return eval(compile(ast.fix_missing_locations(expression), "exact-mcp-wire-adapter.py", "eval"),
                {"services_module": services})


def test_bootstrap_scope_is_nested_and_restored_after_exception():
    assert not shared_http_bootstrap_active()
    with shared_http_bootstrap():
        assert shared_http_bootstrap_active()
        with shared_http_bootstrap():
            assert shared_http_bootstrap_active()
        assert shared_http_bootstrap_active()
        with pytest.raises(RuntimeError):
            with shared_http_bootstrap():
                raise RuntimeError("fixture")
        assert shared_http_bootstrap_active()
    assert not shared_http_bootstrap_active()


def test_explicit_canonical_generic_header_cannot_fall_back_to_ambient_provider(monkeypatch):
    monkeypatch.setenv("OPENCODE_SESSION", "fixture")
    monkeypatch.setenv("CODEX_HOME", "fixture")
    assert ClientRegistry.get(agent_header="generic_mcp").client_id == "generic_mcp"
    assert ClientRegistry.get(agent_header="opencode").client_id == "opencode"


@pytest.mark.parametrize("provider", ["opencode", "claude", "codex"])
def test_shared_bootstrap_is_neutral_before_client_and_schema_registration(provider, monkeypatch):
    ambient = {"LOCAL_AI_AGENT": provider, "LOCAL_AI_AGENT_PROFILE": provider}
    monkeypatch.setenv("OPENCODE_SESSION", "fixture")
    with shared_http_bootstrap():
        ns = _identity_namespace(ambient)
    assert ns["_SHARED_HTTP_TRANSPORT"] is True
    assert ns["AGENT_NAME"] == "agent"
    assert ns["_client_adapter"].client_id == "generic_mcp"
    assert not ns["_client_adapter"].capabilities.compact_mcp_schemas
    assert not ns["_client_adapter"].capabilities.prompt_cache_shield
    assert ns["CLIENT"].agent == "generic_mcp"
    assert ambient == {"LOCAL_AI_AGENT": provider, "LOCAL_AI_AGENT_PROFILE": provider}


def test_stdio_provider_identity_and_profile_are_unchanged():
    ambient = {"LOCAL_AI_AGENT": "opencode", "LOCAL_AI_AGENT_PROFILE": "opencode"}
    ns = _identity_namespace(ambient)
    assert ns["_SHARED_HTTP_TRANSPORT"] is False
    assert ns["AGENT_NAME"] == "opencode"
    assert ns["_client_adapter"].client_id == "opencode"
    assert ns["_client_adapter"].capabilities.compact_mcp_schemas
    assert ns["CLIENT"].agent == "opencode"


def test_shared_finalization_never_redetects_ambient_provider():
    with shared_http_bootstrap():
        ns = _identity_namespace({"LOCAL_AI_AGENT": "opencode", "LOCAL_AI_AGENT_PROFILE": "opencode"})
    services = types.SimpleNamespace(**ns)
    assert _finalization_adapter(services).client_id == "generic_mcp"
    assert not _finalization_adapter(services).capabilities.prompt_cache_shield


def test_stdio_finalization_retains_provider_adapter():
    ns = _identity_namespace({"LOCAL_AI_AGENT": "claude", "LOCAL_AI_AGENT_PROFILE": "claude"})
    assert _finalization_adapter(types.SimpleNamespace(**ns)).client_id == "claude"


def test_preloaded_named_stdio_schema_cannot_be_relabelled_shared():
    ns = _identity_namespace({"LOCAL_AI_AGENT": "opencode", "LOCAL_AI_AGENT_PROFILE": "opencode"})
    with pytest.raises(RuntimeError, match="provider-specific stdio adapter"):
        ns["prepare_shared_http_transport"]()
    assert ns["_SHARED_HTTP_TRANSPORT"] is False
    assert ns["_client_adapter"].client_id == "opencode"
    assert ns["CLIENT"].agent == "opencode"


def test_preloaded_generic_embedding_can_bind_neutral_client():
    with shared_http_bootstrap():
        ns = _identity_namespace({"LOCAL_AI_AGENT": "claude"})
    ns["_SHARED_HTTP_TRANSPORT"] = False
    ns["CLIENT"].agent = "stale-fixture"
    ns["prepare_shared_http_transport"]()
    assert ns["_SHARED_HTTP_TRANSPORT"] is True
    assert ns["CLIENT"].agent == "generic_mcp"


def test_supervisor_imports_mcp_under_explicit_bootstrap_without_environment_change():
    tree = _tree("supervisor.py")
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Supervisor")
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "_start_mcp_http")
    observed = []

    class Service:
        def __init__(self, port):
            self.port = port

        def start(self):
            observed.append("fake start")

    def importer(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 1 and name == "mcp_http":
            return types.SimpleNamespace(HTTPMCPService=Service)
        if level == 1 and name == "mcp_transport_identity":
            return types.SimpleNamespace(shared_http_bootstrap=shared_http_bootstrap)
        if level == 1 and name == "" and "mcp_server" in fromlist:
            observed.append(shared_http_bootstrap_active())
            return types.SimpleNamespace(mcp_server=types.SimpleNamespace(CFG={}))
        return builtins.__import__(name, globals, locals, fromlist, level)

    namespace = {"__builtins__": {**vars(builtins), "__import__": importer}, "__package__": "local_ai_hub", "Path": Path}
    _execute_nodes([method], namespace)
    def fake_bind(port: int, _attempt: int) -> None:
        service = Service(port)
        service.start()
        fake._mcp_http = service

    fake = types.SimpleNamespace(
        config={"mcp_http": {"enabled": True, "port": 12345}},
        _mcp_http=None,
        _bind_mcp_http=fake_bind,
    )
    before = dict(os.environ)
    namespace["_start_mcp_http"](fake)
    assert observed == [True, "fake start"]
    assert fake._mcp_http.port == 12345
    assert not shared_http_bootstrap_active()
    assert dict(os.environ) == before


def test_missing_sdk_cannot_begin_http_transport_binding(monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_http import HTTPMCPDependencyError

    placeholder = mcp_server._MissingMCP("fixture")
    monkeypatch.setattr(mcp_server, "mcp", placeholder)
    monkeypatch.setattr(mcp_server, "prepare_shared_http_transport",
                        lambda: pytest.fail("unavailable SDK changed transport binding"))
    with pytest.raises(HTTPMCPDependencyError, match="mcp>=1.29.0"):
        create_app()
    with pytest.raises(HTTPMCPDependencyError, match="mcp>=1.29.0"):
        create_app(server=placeholder)


def test_default_http_app_import_and_binding_use_explicit_bootstrap():
    tree = _tree("mcp_http.py")
    fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "create_app")
    observed = []

    class App:
        def add_middleware(self, middleware):
            pass

    server = types.SimpleNamespace(settings=types.SimpleNamespace(),
                                   session_manager=types.SimpleNamespace(max_request_body_size=4 * 1024 * 1024),
                                   streamable_http_app=lambda: App())
    mcp_module = types.SimpleNamespace(mcp=server, prepare_shared_http_transport=lambda: observed.append("neutral binding"))

    def importer(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 1 and name == "mcp_transport_identity":
            return types.SimpleNamespace(shared_http_bootstrap=shared_http_bootstrap)
        if level == 1 and name == "" and "mcp_server" in fromlist:
            observed.append(shared_http_bootstrap_active())
            return types.SimpleNamespace(mcp_server=mcp_module)
        if level == 1 and name == "mcp_server":
            observed.append(shared_http_bootstrap_active())
            return mcp_module
        return builtins.__import__(name, globals, locals, fromlist, level)

    namespace = {"__builtins__": {**vars(builtins), "__import__": importer}, "__package__": "local_ai_hub",
                 "_DisconnectCancellation": types.SimpleNamespace(_MAX_BODY_BYTES=4 * 1024 * 1024),
                 "_LoopbackOnly": object, "HTTPMCPDependencyError": RuntimeError}
    _execute_nodes([fn], namespace)
    assert isinstance(namespace["create_app"](), App)
    assert observed == [True, "neutral binding"]
    assert not shared_http_bootstrap_active()


def test_actual_sdk_sessions_keep_declared_codex_attribution_separate_from_ambient():
    async def run():
        with shared_http_bootstrap():
            ns = _identity_namespace({"LOCAL_AI_AGENT": "opencode", "LOCAL_AI_AGENT_PROFILE": "opencode"})
        server = FastMCP("fixture")
        ns["mcp"] = server

        @server.tool()
        async def identity() -> str:
            return ns["_adoption_client_identity"]()

        app = create_app(server=server)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://127.0.0.1:8000",
            ) as client:
                headers = {"Accept": "application/json, text/event-stream"}
                sessions = []
                for declared in ("codex-mcp-client", "fixture-unrecognized"):
                    response = await client.post("/mcp", headers=headers, json={
                        "jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                   "clientInfo": {"name": declared, "version": "fixture"}},
                    })
                    assert response.status_code == 200
                    sessions.append(response.headers["mcp-session-id"])

                async def call(session):
                    response = await client.post("/mcp", headers={
                        **headers, "Mcp-Session-Id": session, "X-LocalAI-Agent": "claude",
                    }, json={"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                             "params": {"name": "identity", "arguments": {}}})
                    assert response.status_code == 200
                    return response.json()["result"]["structuredContent"]["result"]

                assert await asyncio.gather(*(call(session) for session in sessions)) == [
                    "http_declared_codex", "generic_mcp",
                ]

    asyncio.run(run())
