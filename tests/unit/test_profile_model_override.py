from types import SimpleNamespace
from unittest.mock import Mock
import asyncio

from local_ai_hub.features import FeatureSet
from local_ai_hub.ollama_subagents import OllamaSubagentCatalog
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.router import ModelRouter
from local_ai_hub.service_delegation import ServiceDelegationMixin
from local_ai_hub.tool_agent import ToolAwareLocalAgent


def make_service():
    config = {"models": {"fast_code": "fast", "reasoning": "reason"}}
    service = ServiceDelegationMixin()
    service.config = config
    service.router = ModelRouter(config)
    service.profile_catalog = OllamaSubagentCatalog(config)
    service.runtime = SimpleNamespace(installed_models=lambda: ["fast", "reason"])
    service._generate = Mock(return_value={"success": True, "text": "answer"})
    return service


def test_profile_honors_configured_model_override():
    service = make_service()
    result = service.delegate_profile({"profile": "qwen-critic", "task": "Review", "model": "reason"})
    assert result["success"] is True
    assert result["resolved_model"] == "reason"
    assert result["model_fallback"] is False
    assert service._generate.call_args.args[0] == "reason"


def test_profile_rejects_unconfigured_override_before_execution():
    service = make_service()
    result = service.delegate_profile({"profile": "qwen-critic", "task": "Review", "model": "unknown"})
    assert result["operation_not_started"] is True
    service._generate.assert_not_called()


def test_repository_profile_uses_override_for_actual_agent():
    service = make_service()
    agent = SimpleNamespace(profile_catalog=service.profile_catalog, services=service)
    agent.run = Mock(return_value={"success": True})
    service.tool_agent = SimpleNamespace(run_profile=lambda *a, **kw: ToolAwareLocalAgent.run_profile(agent, *a, **kw))
    result = service.delegate_profile({"profile": "qwen-critic", "task": "Review", "root": "project", "model": "reason"})
    assert result["resolved_model"] == "reason"
    assert agent.run.call_args.args[0] == "reason"
    assert agent.run.call_args.kwargs["profile"].model == "reason"


def test_mcp_forwards_profile_model(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server
    features = FeatureSet({"hardware": {"profile": "high"}, "features": {"tasks": True, "local_semantic_analysis": True}, "models": {"fast_code": "fast"}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(features, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    post = Mock(return_value={"success": True, "text": "answer"})
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    out = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
        "action": "delegate", "task": "Explain", "profile": "qwen-critic", "model": "reason", "root": str(tmp_path),
    }))[1]
    assert post.called, out
    assert post.call_args.args[1]["model"] == "reason"

def test_repository_profile_rejects_empty_inventory():
    service = make_service()
    service.runtime.installed_models = lambda: []
    agent = SimpleNamespace(profile_catalog=service.profile_catalog, services=service)
    agent.run = Mock(return_value={"success": True})
    service.tool_agent = SimpleNamespace(run_profile=lambda *a, **kw: ToolAwareLocalAgent.run_profile(agent, *a, **kw))
    result = service.delegate_profile({"profile": "qwen-critic", "task": "Review", "root": "project", "model": "reason"})
    assert result["success"] is False
    assert "unavailable" in result["error"]
    agent.run.assert_not_called()

def test_profile_override_resolves_ollama_default_tag():
    service = make_service()
    service.config["ollama"] = {"enabled": True}
    service.runtime.installed_models = lambda: ["fast:latest", "reason:latest"]
    agent = SimpleNamespace(profile_catalog=service.profile_catalog, services=service)
    agent.run = Mock(return_value={"success": True})
    service.tool_agent = SimpleNamespace(run_profile=lambda *a, **kw: ToolAwareLocalAgent.run_profile(agent, *a, **kw))
    result = service.delegate_profile({"profile": "qwen-critic", "task": "Review", "root": "project", "model": "reason"})
    assert result["resolved_model"] == "reason:latest"
    assert agent.run.call_args.args[0] == "reason:latest"

def test_repository_profile_receives_review_candidate():
    service = make_service()
    agent = SimpleNamespace(profile_catalog=service.profile_catalog, services=service)
    agent.run = Mock(return_value={"success": True})
    service.tool_agent = SimpleNamespace(run_profile=lambda *a, **kw: ToolAwareLocalAgent.run_profile(agent, *a, **kw))
    service.delegate_profile({"profile": "qwen-critic", "operation": "review", "root": "project",
                              "candidate": "def add(a, b): return a + b", "context": "Caller context"})
    args, kwargs = agent.run.call_args
    assert "Review" in args[2]
    assert "def add(a, b): return a + b" in kwargs["seed_context"]
    assert "Caller context" in kwargs["seed_context"]

def test_mcp_http_review_reaches_repository_profile_with_model_and_candidate(monkeypatch, tmp_path):
    import threading
    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    config = tmp_path / "config.toml"
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        'auto_start_ollama = false\n[ollama]\nenabled = false\n'
        '[observability]\nenabled = false\n[background_gpu]\nenabled = false\n'
        '[preprocessing]\nenabled = false\n[models]\nfast_code = "fast"\nreasoning = "reason"\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(app.services.runtime, "installed_models", lambda: ["fast", "reason"])
    agent = SimpleNamespace(profile_catalog=app.services.profile_catalog, services=app.services)
    agent.run = Mock(return_value={"success": True, "text": "review"})
    monkeypatch.setattr(app.services, "tool_agent", SimpleNamespace(
        run_profile=lambda *a, **kw: ToolAwareLocalAgent.run_profile(agent, *a, **kw)))
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HubClient(config_path=str(config), auto_start=False)
    client._http_port = server.server_address[1]
    client.base_url = f"http://127.0.0.1:{client._http_port}"
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    features = FeatureSet({"hardware": {"profile": "high"}, "features": {"tasks": True, "local_semantic_analysis": True}, "models": {"fast_code": "fast"}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(features, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_a, **_kw: None)
    try:
        out = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "review", "code": "def add(a, b): return a + b", "profile": "qwen-critic",
            "model": "reason", "root": str(tmp_path),
        }))[1]
        assert out["success"] is True, out
        args, kwargs = agent.run.call_args
        assert args[0] == "reason"
        assert "def add(a, b): return a + b" in kwargs["seed_context"]
        assert "Review" in args[2]
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()
