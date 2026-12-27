"""A minimal MCP context error must explain how to recover the full result."""

from __future__ import annotations

import asyncio
import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.token_accounting import json_tokens
from tests.api_spec_test_support import api_spec_fixture_post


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
        assert "response_budget" not in structured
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
            assert "response_budget" not in structured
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
def test_plan_edit_accepts_a_budget_that_fits_its_acknowledgement(monkeypatch, tmp_path, budget):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    calls = []
    def edit(**kwargs):
        calls.append(kwargs)
        return {"success": True, "mutation_applied": True, "plan_id": "plan_test",
                "task_id": "task_test", "file_revision": "b" * 64, "no_op": False,
                "description": "large result " * 1000}
    monkeypatch.setattr(mcp_server.CLIENT, "coord", edit)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(tmp_path), "plan_id": "plan_test",
        "task_id": "task_test", "task_data": {"title": "Preserve the current plan"},
        "expected_revision": "a" * 64, "idempotency_key": "budget-preflight",
        "max_response_tokens": budget,
    }))
    envelope, _text, structured = _wire(result)
    assert len(calls) == 1
    assert json_tokens(envelope) <= budget
    assert structured["success"] is True
    assert structured["mutation_applied"] is True
    assert structured["plan_id"] == "plan_test" and structured["task_id"] == "task_test"
    assert structured["file_revision"] == "b" * 64


def test_plan_edit_rejects_only_when_acknowledgement_cannot_fit(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.CLIENT, "coord", lambda **_kwargs: pytest.fail("rejected write was dispatched"))
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_task_edit", "root": str(tmp_path), "plan_id": "plan_test",
        "task_id": "task_test" + "x" * 100, "task_data": {"title": "Preserve the current plan"},
        "expected_revision": "a" * 64, "idempotency_key": "budget-preflight",
        "max_response_tokens": 128,
    }))
    envelope, _text, structured = _wire(result)
    assert json_tokens(envelope) <= 128
    assert structured["success"] is False
    assert structured["operation_not_started"] is True
    assert structured["mutation_applied"] is False
    assert "acknowledgement" in structured["error"]


@pytest.mark.parametrize("action", [
    "claim", "release", "gpu_reservation_release",
    "gpu_reservation_release_authorized", "gpu_capacity_lease_release",
    "gpu_scheduler_capacity_lease_release",
])
def test_coord_mutation_budget_uses_shared_preflight(monkeypatch, action):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.CLIENT, "coord", lambda **_kwargs: pytest.fail("write dispatched"))
    controls = {}
    if action.startswith("gpu_"):
        controls.update(consent=True, audit_reason="synthetic test")
        if action != "gpu_reservation_release_authorized":
            controls["generation"] = "generation-1"
        if "capacity_lease" in action:
            controls.update(lease_id="lease-1", owner="test-owner")
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": action, "max_response_tokens": 256, **controls,
    }))
    _envelope, _text, structured = _wire(result)
    assert structured["status_code"] == 413, structured
    assert structured["operation_not_started"] is True
    assert structured["mutation_applied"] is False
    assert structured["error"] == "Mutation requires max_response_tokens of at least 512"


@pytest.mark.parametrize("budget", [256, 512])
def test_api_spec_small_budget_reads_available_endpoint_evidence(monkeypatch, tmp_path, budget):
    monkeypatch.setattr(mcp_server.FEATURES, "repo", True)
    calls = []
    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return api_spec_fixture_post({"success": True, "total_endpoints": 1,
                "endpoints": [{"method": "GET", "path": "/health"}],
                "paths": {"/health": {"get": {}}}})(path, payload, **kwargs)
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "api_spec", "root": str(tmp_path), "max_response_tokens": budget,
    }))
    envelope, _text, structured = _wire(result)
    assert sum(path == "/api/repo/api_spec" for path, _ in calls) == 1
    assert json_tokens(envelope) <= budget
    if budget == 256:
        assert structured["success"] is False and structured["status_code"] == 413
        assert "endpoints" not in structured
    else:
        assert structured["success"] is True
        assert structured["total_endpoints"] == 1
        assert structured["endpoints"][0]["path"] == "/health"
        assert structured["has_more"] is False and structured["next_offset"] is None


@pytest.mark.parametrize("budget", [128, 256, 512])
def test_api_spec_prefix_accounts_for_actual_structured_wire(monkeypatch, tmp_path, budget):
    monkeypatch.setattr(mcp_server.FEATURES, "repo", True)
    endpoints = [{"method": "GET", "path": f"/api/{i}"} for i in range(80)]
    monkeypatch.setattr(mcp_server.CLIENT, "post", api_spec_fixture_post({
        "success": True, "total_endpoints": 80, "endpoints": endpoints,
        "paths": {item["path"]: {"get": {}} for item in endpoints},
    }))
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "api_spec", "root": str(tmp_path), "max_response_tokens": budget,
    }))
    envelope, _text, structured = _wire(result)
    if budget < 512:
        assert structured["success"] is False and structured["status_code"] == 413
        assert "endpoints" not in structured
    else:
        assert structured["success"] is True
        assert structured["total_endpoints"] == 80
        assert structured["endpoints"] and structured["paths_omitted"] is True
        assert structured["next_offset"] == len(structured["endpoints"])
    if "response_budget" in structured:
        assert structured["response_budget"]["returned_tokens"] == json_tokens(envelope)
    assert json_tokens(envelope) <= budget


def test_explicit_budget_still_applies_when_automatic_budgeting_is_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", False)
    assert mcp_server._response_budget("api_spec", {})[3] is False
    assert mcp_server._response_budget("api_spec", {"max_response_tokens": 256})[3] is True
    endpoints = [{"method": "GET", "path": f"/api/{i}"} for i in range(80)]
    monkeypatch.setattr(mcp_server.CLIENT, "post", api_spec_fixture_post({
        "success": True, "total_endpoints": 80, "endpoints": endpoints,
        "paths": {item["path"]: {"get": {}} for item in endpoints},
    }))
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "api_spec", "root": str(tmp_path), "max_response_tokens": 256,
    }))
    envelope, _text, structured = _wire(result)
    assert json_tokens(envelope) <= 256
    assert structured["success"] is False and structured["status_code"] == 413
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "api_spec", "root": str(tmp_path), "max_response_tokens": 512,
    }))
    envelope, _text, structured = _wire(result)
    assert json_tokens(envelope) <= 512
    assert structured["total_endpoints"] == 80 and structured["endpoints"]
    assert structured["next_offset"] == len(structured["endpoints"])
