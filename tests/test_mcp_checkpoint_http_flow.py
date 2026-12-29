from __future__ import annotations

from pathlib import Path

from agent_fixture_support import task_contract
from local_ai_hub.agent_identity import ScopeContext
from test_mcp_explicit_task_fencing import _call, _checkpoint, active_mcp, live_task_api


def test_isolated_http_and_mcp_checkpoint_revision_cas(
    tmp_path: Path, live_task_api,
) -> None:
    app, client, root = live_task_api
    task_id, session_id = "http-mcp-checkpoint-task", "http-mcp-checkpoint-session"
    contract = task_contract("Check checkpoint revision across HTTP and MCP")
    app.agent_tasks.create(
        contract,
        ScopeContext(session_id=session_id, task_id=task_id),
        task_id=task_id,
        actor="agent",
        repo_root=str(root),
    )

    now = [1000.0]
    app.agent_tasks.fencing_store._clock = lambda: now[0]
    claimed = _call({
        "action": "task_claim",
        "root": str(root),
        "task_id": task_id,
        "session_id": session_id,
        "client_instance_id": "http-mcp-checkpoint-client",
        "max_response_tokens": 2048,
    })
    assert claimed["success"] is True, claimed
    fence = claimed["attempt_fence"]

    http_task = client.post("/api/agent-state/tasks", {
        "action": "get", "root": str(root), "task_id": task_id,
    })
    mcp_task = _call({
        "action": "task_get", "root": str(root), "task_id": task_id,
        "max_response_tokens": 2048,
    })
    assert http_task["success"] is True, http_task
    assert mcp_task["success"] is True, mcp_task
    checkpoint_revision = http_task["task"]["checkpoint_revision"]
    binding_revision = http_task["task"]["binding_revision"]
    assert mcp_task["task"]["checkpoint_revision"] == checkpoint_revision
    assert len(checkpoint_revision) == 64

    checkpoint = _checkpoint()
    checkpoint["state_data"]["memory_audit"] = {
        "used_ids": [],
        "not_used_reason": "No reusable memory is relevant to this fixture.",
    }
    now[0] += 10
    checkpointed = _call({
        "action": "task_checkpoint",
        "root": str(root),
        "task_id": task_id,
        "session_id": session_id,
        "attempt_fence": fence,
        "checkpoint": checkpoint,
        "expected_revision": mcp_task["task"]["checkpoint_revision"],
        "expected_binding_revision": mcp_task["task"]["binding_revision"],
        "expected_binding": {"goal": contract.goal, "session_id": session_id},
        "expected_root": str(root),
        "expected_criteria": list(contract.acceptance_criteria),
        "idempotency_key": "http-mcp-checkpoint-1",
        "max_response_tokens": 2048,
    })
    assert checkpointed["success"] is True, checkpointed
    renewed_fence = checkpointed["attempt_fence"]
    updated_http = client.post("/api/agent-state/tasks", {
        "action": "get", "root": str(root), "task_id": task_id,
    })
    stored = app.agent_tasks.get(task_id, repo_root=str(root))
    assert stored.checkpoint.phase == "implement"
    assert updated_http["task"]["checkpoint_revision"] != checkpoint_revision

    stale = _call({
        "action": "task_checkpoint",
        "root": str(root),
        "task_id": task_id,
        "session_id": session_id,
        "attempt_fence": renewed_fence,
        "checkpoint": checkpoint,
        "expected_revision": checkpoint_revision,
        "expected_binding_revision": binding_revision,
        "expected_binding": {"goal": contract.goal, "session_id": session_id},
        "expected_root": str(root),
        "expected_criteria": list(contract.acceptance_criteria),
        "idempotency_key": "http-mcp-checkpoint-stale-2",
        "max_response_tokens": 2048,
    })
    assert stale["success"] is False, stale
    assert stale["status_code"] == 409
    assert stale["error_code"] == "task_checkpoint_revision_mismatch"
    assert stale["mutation_applied"] is False
    assert stale["terminal"] is True and stale["retryable"] is False
    after_stale_http = client.post("/api/agent-state/tasks", {
        "action": "get", "root": str(root), "task_id": task_id,
    })
    assert after_stale_http["task"]["checkpoint_revision"] == updated_http["task"]["checkpoint_revision"]
    assert app.agent_tasks.get(task_id, repo_root=str(root)).checkpoint.phase == "implement"
