"""Isolated HTTP/MCP behavior for Laya evaluation and learning routes."""

from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from test_laya_mcp_contract import _http_post_via_handler


@pytest.mark.parametrize(
    ("action", "method", "body"),
    [
        ("evaluate_decision", "evaluate_laya_decision", {"decision": {"category": "context_budget"}}),
        ("evaluate_context_source", "evaluate_laya_context_source", {"evidence": {"gap_code": "unresolved_evidence_gap"}}),
    ],
)
def test_laya_evaluation_http_mcp_bind_root(monkeypatch, tmp_path, action, method, body):
    operation = {"action": action, **body}
    payload = {"action": "laya_decision", "root": str(tmp_path), "laya_operation": operation}
    result = {"success": True, "decision": {"status": "abstain"}}
    evaluated = []

    def evaluate(value, *, root):
        evaluated.append((value, root))
        return result

    status, response = _http_post_via_handler(
        monkeypatch, tmp_path, payload, path="/api/laya/decision",
        app_overrides={method: evaluate},
    )
    assert (status, response) == (200, result)
    assert evaluated == [(operation, str(tmp_path))]

    denied = _http_post_via_handler(
        monkeypatch, tmp_path, {**payload, "root": str(tmp_path / "other")},
        path="/api/laya/decision", app_overrides={method: evaluate},
    )
    assert denied[0] == 403
    assert evaluated == [(operation, str(tmp_path))]

    calls = []
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(
        post=lambda path, value, *, timeout: calls.append((path, value)) or result,
    ))
    assert mcp_server.local_ai_coord(
        action="laya_decision", root=str(tmp_path), laya_operation=operation,
    ) == result
    assert calls == [("/api/laya/decision", payload)]


@pytest.mark.parametrize("operation", [
    {"action": "model_review", "candidate_id": "candidate-1", "decision": "fast", "confidence": 0.8},
    {"action": "model_review_history", "candidate_id": "candidate-1"},
    {"action": "prepare_splits"},
    {"action": "declare_evaluation_policy", "evaluation_policy": {"min_test_groups": 4}},
    {"action": "evaluate_snapshot"},
])
def test_laya_learning_http_mcp_forward_scoped_operation(monkeypatch, tmp_path, operation):
    # Use the same explicit curation defaults that the MCP client sends.
    payload = {
        "action": "curate_dataset", "root": str(tmp_path), "laya_operation": operation,
        "output_path": "training_dataset.jsonl", "min_receipts": 1, "format": "jsonl",
    }
    handled = []
    result = {"success": True, "status": "recorded"}
    candidates = SimpleNamespace(handle=lambda value, **scope: handled.append((value, scope)) or result)
    status, response = _http_post_via_handler(
        monkeypatch, tmp_path, payload,
        app_overrides={"laya_candidates": candidates, "evidence": object()},
    )
    assert (status, response) == (200, result)
    assert handled[0][0] == operation
    assert handled[0][1]["root"] == str(tmp_path)
    assert handled[0][1]["task_store"] is not None

    calls = []
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(
        post=lambda path, value, *, timeout: calls.append((path, value)) or result,
    ))
    assert mcp_server.local_ai_coord(
        action="curate_dataset", root=str(tmp_path), laya_operation=operation,
    ) == result
    assert [call for call in calls if call[0] == "/api/agent-state/tasks"] == [
        ("/api/agent-state/tasks", payload),
    ]
