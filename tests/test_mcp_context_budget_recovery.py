"""A minimal MCP context error must explain how to recover the full result."""

from __future__ import annotations

import asyncio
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
    # MCP text may be a short companion or an alternate representation.
    # structuredContent is the authoritative machine-readable recovery result.
    try:
        text = json.loads(contents[0].text)
    except ValueError:
        assert contents[0].text.strip()
        text = None
    return envelope, text, structured


@pytest.mark.parametrize("tool,action", [
    ("local_ai_coord", "context_compile"),
    ("local_ai_repo", "context"),
])
@pytest.mark.parametrize("profile", ["compact", "minimal"])
@pytest.mark.parametrize("artifact_id", ["artifact_exact", "artifact_" + "a" * 64])
def test_context_rejection_retains_recovery_before_optional_accounting(tool, action, profile, artifact_id):
    payload = {
        "success": True, "complete": True,
        "context_id": "context_exact", "etag": "revision_exact", "request_id": "req_context_exact",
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
        if budget > 128:
            assert structured["request_id"] == "req_context_exact"
        pointer = structured.get("task_context_artifact_id")
        if pointer:
            assert pointer == artifact_id
            assert structured.get("complete") is not True
            if text is not None:
                assert text["task_context_artifact_id"] == artifact_id
        else:
            assert budget == 128, "the larger budget must retain the exact retrieval identity"
            assert structured["success"] is False
            assert structured["error"] == "max_response_tokens too small"
            assert structured["next_action"] == "request_larger_response_budget"
            assert structured["response_budget"]["rejected"] is True
            if text is not None:
                assert text["next_action"] == structured["next_action"]
    assert payload["success"] is True
    assert payload["task_context_artifact_id"] == artifact_id


@pytest.mark.parametrize("action", ["context", "context_compile"])
@pytest.mark.parametrize("has_artifact", [False, True])
def test_context_source_failure_is_not_rewritten_as_a_budget_retry(action, has_artifact):
    tool = "local_ai_repo" if action == "context" else "local_ai_coord"
    envelope, _text, structured = _wire(mcp_server._mcp_budget_payload(tool, {
        "action": action, "max_response_tokens": 128, "response_profile": "minimal",
    }, {"success": False, "error": "Repository unavailable", "retryable": False,
        "terminal": True, "request_not_sent": True,
        **({"task_context_artifact_id": "artifact_exact"} if has_artifact else {})}))
    assert json_tokens(envelope) <= 128
    assert structured["success"] is False
    assert structured["error"] == "Repository unavailable"
    assert structured["retryable"] is False
    assert structured["terminal"] is True
    assert structured["request_not_sent"] is True
    assert "next_action" not in structured


@pytest.mark.parametrize("budget", [128, 256])
def test_write_preflight_keeps_minimum_budget_and_no_write_outcome(monkeypatch, tmp_path, budget):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.CLIENT, "coord", lambda **_kwargs: pytest.fail("rejected write was dispatched"))
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(tmp_path), "plan_id": "plan_test",
        "task_id": "task_test", "task_data": {"title": "Preserve the current plan"},
        "expected_revision": "a" * 64, "idempotency_key": "budget-preflight",
        "max_response_tokens": budget,
    }))
    envelope, _text, structured = _wire(result)
    assert json_tokens(envelope) <= budget
    assert structured["success"] is False and structured["status_code"] == 413
    assert structured["operation_not_started"] is True
    assert structured["mutation_applied"] is False
    assert structured["terminal"] is True and structured["retryable"] is False
    assert structured["error"] == "Mutation requires max_response_tokens of at least 512"
    assert structured["next_action"] == "request_larger_response_budget"
