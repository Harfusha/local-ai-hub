"""Check batch service results through the MCP task projection without inference."""
from types import SimpleNamespace

from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_task import local_ai_task
from local_ai_hub.services import LocalAIServices


def test_batch_mcp_preserves_pre_dispatch_rejection_and_item_order(monkeypatch):
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "balanced")
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.FEATURES, "execution_manifest", None)
    service = object.__new__(LocalAIServices)
    service.scheduler = SimpleNamespace(status=lambda: {"active_model": "fast"})
    calls = []

    def delegate(item):
        calls.append(item["task"])
        return {"success": True, "text": item["task"]}

    service.delegate = delegate

    def post(path, payload, **_kwargs):
        assert path == "/api/delegate/batch"
        return service.batch_delegate(payload)

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    rejected = local_ai_task(action="batch", tasks=[
        {"id": "same", "task": "first", "model": "slow"},
        {"id": "same", "task": "second", "model": "fast"},
    ])
    assert rejected["success"] is False
    assert rejected["request_not_sent"] is True
    assert rejected["terminal"] is True and rejected["retryable"] is False
    assert calls == []

    result = local_ai_task(action="batch", tasks=[
        {"id": "one", "task": "first", "model": "slow"},
        {"id": "two", "task": "second", "model": "fast"},
    ])
    assert calls == ["second", "first"]
    assert [item["id"] for item in result["results"]] == ["one", "two"]
