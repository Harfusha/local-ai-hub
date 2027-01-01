from unittest.mock import Mock

import pytest

from local_ai_hub.conversations import ConversationStore
from local_ai_hub.services import LocalAIServices


@pytest.fixture
def service():
    hub = object.__new__(LocalAIServices)
    hub.config = {}
    hub.conversations = ConversationStore(idle_ttl_seconds=60, max_turns=3)
    hub._generate = Mock()
    return hub


def start(hub):
    return hub._start_conversation(
        prompt="first question", route={"model": "chosen"}, system="system",
        max_tokens=128, temperature=0.1, source="test", priority=1,
    )


def test_incomplete_start_is_discarded(service):
    service._generate.return_value = {"success": True, "text": "partial", "complete": False}
    result = start(service)
    assert result["success"] is False
    assert result["error_code"] == "incomplete_conversation_turn"
    assert not service.conversations._items


def test_incomplete_turn_does_not_enter_history(service):
    service._generate.side_effect = [
        {"success": True, "text": "first answer"},
        {"success": True, "text": "partial answer", "output_truncated": True},
        {"success": True, "text": "next answer"},
    ]
    cid = start(service)["conversation_id"]
    failed = service.continue_conversation({"conversation_id": cid, "task": "second"})
    assert failed["success"] is False
    result = service.continue_conversation({"conversation_id": cid, "task": "third"})
    assert result["success"] is True
    prompt = service._generate.call_args.args[1]
    assert "first answer" in prompt and "partial answer" not in prompt


def test_continuation_rejects_different_model_without_losing_conversation(service):
    service._generate.return_value = {"success": True, "text": "answer"}
    cid = start(service)["conversation_id"]
    rejected = service.continue_conversation({"conversation_id": cid, "task": "next", "model": "other"})
    assert rejected["error_code"] == "conversation_model_mismatch"
    assert service._generate.call_count == 1
    assert service.continue_conversation({"conversation_id": cid, "task": "next", "model": "chosen"})["success"]


def test_mcp_continuation_forwards_model(mcp_diagnostics_enabled, monkeypatch):
    import asyncio
    from local_ai_hub import mcp_server
    from unittest.mock import patch

    # This test exercises the feature-aware MCP dispatcher. The host config may
    # omit text routes, so enable the task capability only for this test.
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "text": "answer"}) as post:
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "continue", "conversation_id": "conv_test", "task": "next", "model": "chosen",
        }))
    calls = [call.args[1] for call in post.call_args_list if call.args[0] == "/api/conversations/continue"]
    assert calls, response[1].get("error")
    assert calls[0]["model"] == "chosen"


def test_sdk_forwards_optional_model_to_drift_and_conversation():
    from local_ai_hub.client import HubClient

    client = object.__new__(HubClient)
    client.post = Mock(return_value={"success": True})
    client.eval_drift("demo", model="chosen")
    assert client.post.call_args.args == ("/api/task/eval_drift", {"suite_name": "demo", "model": "chosen"})
    client.continue_conversation("conv_test", "next", model="chosen")
    assert client.post.call_args.args[1]["model"] == "chosen"
