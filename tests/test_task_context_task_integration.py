from local_ai_hub import mcp_server
import pytest


@pytest.fixture(autouse=True)
def isolated_task_context_transport(monkeypatch):
    from capability_evidence_support import execution_manifest_for_operations
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _state_dir: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "balanced")
    # Synthetic qualification keeps admission enabled without inheriting host evidence.
    monkeypatch.setattr(
        mcp_server.FEATURES, "execution_manifest",
        execution_manifest_for_operations((("local_ai_task", "reason"),)),
    )


def test_local_ai_task_loads_unified_context_before_model_call(monkeypatch):
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        if path == "/api/agent-state/context":
            return {
                "success": True,
                "complete": True,
                "task_context": {
                    "success": True, "complete": True,
                    "context_id": "taskctx-1",
                    "etag": "etag-1",
                    "evidence_ids": ["E1"],
                    "text": "Task goal and indexed evidence",
                },
                "text": "Task goal and indexed evidence",
            }
        return {"success": True, "text": "ok"}

    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(
        action="reason",
        problem="Assess the change",
        context="Caller notes",
        task_id="task-1",
        include_task_context=True,
        root="C:\\repo",
        phase="review",
        focus=["context"],
    )

    assert result["success"] is True
    assert result["task_context_id"] == "taskctx-1"
    assert result["task_context_evidence_ids"] == ["E1"]
    assert calls[0][0] == "/api/agent-state/context"
    assert calls[0][1]["task_id"] == "task-1"
    model_call = next(payload for path, payload in calls if path == "/api/reason")
    assert "Caller notes" in model_call["context"]
    assert "Task goal and indexed evidence" in model_call["context"]
    assert "taskctx-1" not in model_call["context"]
    assert "etag-1" not in model_call["context"]
    assert "Evidence IDs: E1" in model_call["context"]


def test_local_ai_task_uses_agent_only_context_without_repository_root(monkeypatch):
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        if path == "/api/agent-state/context":
            assert payload["task_id"] == "task-agent-only"
            return {
                "success": True,
                "complete": True,
                "task_context": {
                    "success": True, "complete": True,
                    "context_id": "taskctx-agent-only",
                    "etag": "etag-agent-only",
                    "evidence_ids": [],
                    "text": "Durable Agent OS task state",
                },
                "text": "Durable Agent OS task state",
            }
        return {"success": True, "text": "ok"}

    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(
        action="reason",
        problem="Summarize task state",
        task_id="task-agent-only",
        include_task_context=True,
    )

    assert result["success"] is True
    model_call = next(payload for path, payload in calls if path == "/api/reason")
    assert "Durable Agent OS task state" in model_call["context"]


def test_task_identity_alone_does_not_compile_context(monkeypatch):
    calls = []

    def post(path, payload, **_kwargs):
        calls.append((path, payload))
        return {"success": True, "text": "answer"}

    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(action="reason", problem="Explain this", task_id="tracking-id")
    assert result["success"] is True
    assert [path for path, _ in calls] == ["/api/reason"]
    assert "task_context_id" not in result


def test_context_opt_in_is_exposed_by_mcp_schema(monkeypatch):
    import asyncio

    calls = []

    def post(path, payload, **_kwargs):
        calls.append(path)
        if path == "/api/agent-state/context":
            return {"success": True, "complete": True, "task_context": {
                "success": True, "complete": True, "text": "task facts", "context_id": "ctx",
            }}
        return {"success": True, "text": "answer"}

    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
        "action": "reason", "problem": "Explain", "task_id": "task-1", "include_task_context": True,
    }))
    assert calls == ["/api/agent-state/context", "/api/reason"]


def test_local_ai_task_returns_reason_without_an_extra_semantic_gate(monkeypatch):
    calls = []

    def post(path, payload, **kwargs):
        calls.append(path)
        if path == "/api/reason":
            return {"success": True, "text": "Fix src/Calculator.java"}
        return {
            "success": True,
            "complete": True,
            "task_context": {"success": True, "complete": True, "context_id": "taskctx-1", "etag": "etag-1", "text": "facts"},
            "text": "facts",
        }

    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_task(
        action="reason",
        problem="Diagnose src/auth.py",
        task_id="task-2",
        include_task_context=True,
        root="C:\\repo",
        changed_paths=["src/auth.py"],
    )

    assert result["success"] is True
    assert result["text"] == "Fix src/Calculator.java"
    assert calls.count("/api/reason") == 1
    assert not {"/api/review", "/api/second_opinion"} & set(calls)
    assert "bypass_reason" not in result
    assert "quality_warning" not in result
    assert "semantic_quality" not in result
