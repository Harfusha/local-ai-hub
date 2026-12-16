from types import SimpleNamespace

from local_ai_hub.tool_agent import ToolAwareLocalAgent
from test_local_tool_call_validation import _ToolAgentServices, call


def test_unknown_tool_metadata_allows_bounded_verified_tool_call(tmp_path):
    requests = []
    execution = SimpleNamespace(cache_scope=lambda: {"num_ctx": 16384})

    def request(endpoint, payload, **_kwargs):
        assert endpoint != "/api/show"  # the parent already observed metadata
        requests.append(payload)
        if len(requests) == 1:
            return {"message": {"role": "assistant", "content": "", "tool_calls": [
                call("repo_search", {"query": "example"})]}}
        return {"message": {"role": "assistant", "content": "done"}}

    services = _ToolAgentServices(
        model_policy=SimpleNamespace(
            profile=lambda *a, **k: execution,
            apply_payload=lambda model, payload, **kwargs: (payload, execution)),
        runtime=SimpleNamespace(request=request, model_digest=lambda model: "a" * 64),
        scheduler=SimpleNamespace(submit=lambda model, execute, **kwargs: execute()),
        repo_tools=SimpleNamespace(_root=lambda root: root),
        _repo_cache_state=lambda root: {"fingerprint": "1"},
        generation_cache=SimpleNamespace(get_or_compute=lambda key, compute: (compute(), False, False)),
    )
    preprocessor = SimpleNamespace(touch_if_registered=lambda root: None,
        context_revision=lambda root: "1", compact_context=lambda *args: "")
    agent = ToolAwareLocalAgent({"local_tools": {"bootstrap_deterministic_tools": False}},
        services, preprocessor, SimpleNamespace(workspace_id=lambda root: "test"))
    agent._execute_tool = lambda *_args: {"success": True, "text": "verified"}
    result = agent.run("model", "worker", "task", str(tmp_path), 128, 5,
                       allowed_tool_names=["repo_search"], tool_capability_observation=None)
    assert result["success"]
    assert requests[0]["tools"]
    assert result["tool_agent"]["tool_evidence"]["completed"] == 1
    assert result["tool_agent"]["tool_fallback"] is False


def test_bounded_work_uses_actual_tool_evidence_when_metadata_is_unknown(tmp_path, monkeypatch):
    from test_bounded_app_integration import test_registered_mcp_http_bounded_patch_and_real_broker

    observations = []

    def unknown(runtime, model):
        observations.append(model)
        return None

    monkeypatch.setattr(ToolAwareLocalAgent, "_tool_capability", staticmethod(unknown))
    test_registered_mcp_http_bounded_patch_and_real_broker(tmp_path, monkeypatch, "qualified_tools")
    assert observations == ["local:model"]
