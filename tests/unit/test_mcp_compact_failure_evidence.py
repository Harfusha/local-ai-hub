from __future__ import annotations

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.token_accounting import json_tokens


def test_mcp_compact_keeps_failure_identity_evidence_and_continuation_under_budget() -> None:
    value = {
        "success": False,
        "status_code": 503,
        "terminal": True,
        "retryable": False,
        "outcome_unknown": True,
        "error": "backend timed out",
        "context_id": "ctx-0123456789abcdef",
        "evidence_ids": ["E0123456789abcdef"],
        "complete": False,
        "partial": True,
        "cursor": "cursor-0123456789abcdef",
        "has_more": True,
        "next_action": "continue_with_cursor",
        "details": "x" * 4000,
    }
    options = {
        "max_response_tokens": 128,
        "response_profile": "compact",
        "reuse_key": "core04-failure-continuation",
        "tool": "local_ai_task",
        "action": "explore",
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(options)
    try:
        result = mcp_server._compact(value, "general")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["success"] is False
    assert result["status_code"] == 503
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["outcome_unknown"] is True
    assert result["error"] == "backend timed out"
    assert result["context_id"] == "ctx-0123456789abcdef"
    assert result["evidence_ids"] == ["E0123456789abcdef"]
    assert result["complete"] is False
    assert result["partial"] is True
    assert result["cursor"] == "cursor-0123456789abcdef"
    assert result["has_more"] is True
    assert result["next_action"] == "continue_with_cursor"
    wire_result = {key: item for key, item in result.items() if not key.startswith("_")}
    assert "reuse_key" not in wire_result
    assert json_tokens(wire_result) <= 128
    assert result["response_budget"]["returned_tokens"] == json_tokens(wire_result)


@pytest.mark.parametrize(
    ("status_code", "terminal", "retryable", "outcome_unknown"),
    [
        (200, True, False, False),
        (429, False, True, False),
        (503, False, False, True),
        (502, True, False, False),
    ],
    ids=["http-200-operation-error", "retryable-throttle", "unknown-outcome", "output-contract-error"],
)
def test_compact_failure_variants_keep_reliability_identity_and_page_continuation(
    status_code, terminal, retryable, outcome_unknown,
):
    value = {
        "success": False,
        "status_code": status_code,
        "terminal": terminal,
        "retryable": retryable,
        "outcome_unknown": outcome_unknown,
        "error": "bounded synthetic failure",
        "request_id": "req_0123456789abcdef",
        "context_id": "ctx-0123456789abcdef",
        "evidence_ids": ["E0123456789abcdef"],
        "complete": False,
        "partial": True,
        "cursor": "cursor-0123456789abcdef",
        "has_more": True,
        "next_action": "continue_with_cursor",
        "details": "x" * 4000,
    }
    options = {
        "max_response_tokens": 128,
        "response_profile": "compact",
        "reuse_key": f"core04-failure-{status_code}-{int(outcome_unknown)}",
        "tool": "local_ai_task",
        "action": "explore",
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(options)
    try:
        result = mcp_server._compact(value, "general")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["success"] is False
    assert result["status_code"] == status_code
    assert result["terminal"] is terminal
    assert result["retryable"] is retryable
    assert result["outcome_unknown"] is outcome_unknown
    assert result["error"].startswith("bounded")
    assert result["request_id"] == "req_0123456789abcdef"
    assert result["context_id"] == "ctx-0123456789abcdef"
    assert result["evidence_ids"] == ["E0123456789abcdef"]
    assert result["complete"] is False
    assert result["partial"] is True
    assert result["cursor"] == "cursor-0123456789abcdef"
    assert result["has_more"] is True
    assert result["next_action"] == "continue_with_cursor"
    wire_result = {key: item for key, item in result.items() if not key.startswith("_")}
    assert json_tokens(wire_result) <= 128
    assert result["response_budget"]["returned_tokens"] == json_tokens(wire_result)
