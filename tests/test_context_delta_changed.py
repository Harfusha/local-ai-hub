from collections import OrderedDict
import asyncio
import json

import pytest

from local_ai_hub import mcp_server


def _project_pair(monkeypatch, first, second, budget=1000):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", OrderedDict())
    options = {"response_profile": "compact", "reuse_key": "delta-changed-regression", "max_response_tokens": budget}
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(options)
    try:
        mcp_server._context_pack_projection(first)
        mcp_server._CURRENT_RESPONSE_OPTIONS.set({**options, "response_profile": "delta"})
        return mcp_server._context_pack_projection(second)
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)


def test_changed_metadata_does_not_repeat_unchanged_context(monkeypatch):
    first = {"success": True, "context": "stable context marker", "request_id": "first", "context_id": "ctx", "revision": "1"}
    result = _project_pair(monkeypatch, first, {**first, "request_id": "second", "revision": "2"})
    assert "context" not in result
    assert result["delta"]["changed"]["revision"] == "2"
    assert result["request_id"] == "second"
    assert "request_id" not in result["delta"]["changed"]


def test_verification_state_delta_preserves_semantic_context_cache(monkeypatch):
    first = {
        "success": True,
        "context": "semantic group: unchanged analysis",
        "request_id": "first",
        "context_id": "ctx",
        "evidence_ids": ["evidence-1"],
        "stale": False,
    }
    result = _project_pair(monkeypatch, first, {**first, "request_id": "second", "stale": True})

    assert result["delta"]["changed"] == {"stale": True}
    assert result["request_id"] == "second"
    assert "context" not in result
    assert "evidence_ids" not in result["delta"]["changed"]
    assert "delta-changed-regression" in mcp_server._REUSE_DIGESTS
    assert "delta-changed-regression" in mcp_server._REUSE_VALUES


@pytest.mark.parametrize("budget", [128, 256, 512, 3200])
def test_changed_context_must_be_delivered_or_explicitly_rejected(monkeypatch, budget):
    first = {"success": True, "context": "x" * 22000, "request_id": "first", "context_id": "ctx", "root": "C:/fixture", "evidence_ids": ["evidence"]}
    result = _project_pair(monkeypatch, first, {**first, "request_id": "second", "context": "y" * 22000}, budget=budget)
    assert result.get("success") is False or "context" in result.get("delta", {}).get("changed", {})
    if result.get("success") is False:
        assert result["status_code"] == 413
        assert result["request_id"] == "second"
        assert result["root"] == "C:/fixture"
        assert result["response_budget"]["returned_tokens"] == mcp_server.json_tokens(result)
        assert result["response_budget"]["returned_tokens"] <= budget
        assert "delta-changed-regression" not in mcp_server._REUSE_DIGESTS
        assert "delta-changed-regression" not in mcp_server._REUSE_VALUES


def test_mcp_wire_budget_covers_text_and_structured_envelope(monkeypatch):
    budget = 256

    class _LargeContextTool:
        async def run(self, _arguments, convert_result=False):
            assert convert_result is False
            return {
                "success": True,
                "context": "wire-context " * 4000,
                "request_id": "wire-budget-regression",
                "context_id": "ctx-wire",
                "root": "C:/fixture",
                "evidence_ids": ["evidence-wire"],
            }

    monkeypatch.setattr(mcp_server.mcp._tool_manager, "get_tool", lambda _name: _LargeContextTool())
    monkeypatch.setattr(mcp_server, "validate_operation_call", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "validate_operation_output", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "agent_response_budget_enabled", lambda *_args, **_kwargs: True)

    contents, structured = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord",
        {
            "action": "context",
            "root": "C:/fixture",
            "query": "wire budget regression",
            "max_response_tokens": budget,
            "response_profile": "compact",
        },
    ))
    text_payloads = [json.loads(item.text) for item in contents]
    envelope = {
        "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
        "structuredContent": structured,
        "isError": False,
    }
    emitted_tokens = mcp_server.json_tokens(envelope)

    assert emitted_tokens <= budget
    assert isinstance(structured, dict)
    assert "response_budget" in structured, structured
    assert structured["response_budget"]["returned_tokens"] == emitted_tokens
    assert text_payloads
    for payload in text_payloads:
        assert payload["response_budget"]["returned_tokens"] == emitted_tokens
    if structured.get("success") is False:
        assert structured["status_code"] in {400, 413}
        assert structured.get("next_action") == "request_larger_response_budget"
        assert structured["request_id"] == "wire-budget-regression"
    else:
        assert structured.get("success") is True
        assert "context" in structured
