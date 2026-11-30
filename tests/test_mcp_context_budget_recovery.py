"""A minimal MCP context error must explain how to recover the full result."""

from __future__ import annotations

import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.token_accounting import json_tokens


def _wire(result):
    contents, structured = result
    envelope = {
        "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
        "structuredContent": structured,
        "isError": False,
    }
    return envelope, json.loads(contents[0].text), structured


@pytest.mark.parametrize("tool,action", [
    ("local_ai_coord", "context_compile"),
    ("local_ai_repo", "context"),
])
@pytest.mark.parametrize("profile", ["compact", "minimal"])
def test_context_rejection_retains_recovery_before_optional_accounting(tool, action, profile):
    artifact_id = "artifact_exact"
    payload = {
        "success": True, "complete": True,
        "context_id": "context_exact", "etag": "revision_exact",
        "task_context_artifact_id": artifact_id,
        "task_context": {
            "success": True, "complete": True, "artifact_id": artifact_id,
            "task_id": "task_exact", "text": "scope context identity " * 2000,
        },
    }
    for budget in (128, 512):
        envelope, text, structured = _wire(mcp_server._mcp_budget_payload(tool, {
            "action": action, "max_response_tokens": budget, "response_profile": profile,
        }, payload))
        measured = json_tokens(envelope)
        assert measured <= budget
        assert structured["response_budget"]["returned_tokens"] == measured
        assert structured["success"] is False
        assert structured["error"] == "max_response_tokens too small"
        assert structured["next_action"] == "request_larger_response_budget"
        assert text["next_action"] == structured["next_action"]
        if budget == 128:
            assert "task_context_artifact_id" not in structured
        else:
            assert structured["task_context_artifact_id"] == artifact_id
            assert text["task_context_artifact_id"] == artifact_id
    assert payload["success"] is True
    assert payload["task_context_artifact_id"] == artifact_id


@pytest.mark.parametrize("action", ["context", "context_compile"])
def test_context_source_failure_is_not_rewritten_as_a_budget_retry(action):
    tool = "local_ai_repo" if action == "context" else "local_ai_coord"
    envelope, _text, structured = _wire(mcp_server._mcp_budget_payload(tool, {
        "action": action, "max_response_tokens": 128, "response_profile": "minimal",
    }, {"success": False, "error": "Repository unavailable", "retryable": False,
        "terminal": True, "request_not_sent": True}))
    assert json_tokens(envelope) <= 128
    assert structured["success"] is False
    assert structured["error"] == "Repository unavailable"
    assert structured["retryable"] is False
    assert structured["terminal"] is True
    assert structured["request_not_sent"] is True
    assert "next_action" not in structured
