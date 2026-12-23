import asyncio

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet


def test_existing_jobs_remain_manageable_without_local_models(monkeypatch, mcp_diagnostics_enabled):
    features = FeatureSet({"features": {"tasks": True, "local_models": False}})
    assert not features.tasks
    assert features.task_tool_available
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "status": "cancelled"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    for action in ("status", "cancel"):
        result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": action, "job_id": "job_fixture"},
        ))
        assert result[1]["success"] is True
    assert [(path, payload["action"]) for path, payload in calls if path == "/api/async-jobs"] == [
        ("/api/async-jobs", "status"), ("/api/async-jobs", "cancel"),
    ]
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "reason", "task": "fixture"}))
    assert result[1]["success"] is False
