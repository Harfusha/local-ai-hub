from __future__ import annotations

from agent_fixture_support import task_contract
from local_ai_hub.agent_identity import ScopeContext
from test_mcp_explicit_task_fencing import _call, _checkpoint, active_mcp, live_task_api


def test_session_checkpoint_retry_replays_once_and_returns_renewed_fence(live_task_api):
    app, _client, root = live_task_api
    task_id, session_id = "checkpoint-retry-task", "checkpoint-retry-session"
    contract = task_contract("Replay one session-bound checkpoint safely")
    app.agent_tasks.create(
        contract,
        ScopeContext(session_id=session_id, task_id=task_id),
        task_id=task_id,
        actor="agent",
        repo_root=str(root),
    )

    now = [1000.0]
    app.agent_tasks.fencing_store._clock = lambda: now[0]
    claim = _call({
        "action": "task_claim",
        "root": str(root),
        "task_id": task_id,
        "session_id": session_id,
        "client_instance_id": "checkpoint-retry-client",
        "max_response_tokens": 4096,
    })
    assert claim["success"] is True, claim

    current = _call({
        "action": "task_get",
        "root": str(root),
        "task_id": task_id,
        "max_response_tokens": 4096,
    })
    assert current["success"] is True, current
    checkpoint = _checkpoint()
    checkpoint["state_data"]["memory_audit"] = {
        "used_ids": [],
        "not_used_reason": "The fixture does not need reusable memory.",
    }
    request = {
        "action": "task_checkpoint",
        "root": str(root),
        "task_id": task_id,
        "session_id": session_id,
        "attempt_fence": claim["attempt_fence"],
        "checkpoint": checkpoint,
        "expected_revision": current["task"]["checkpoint_revision"],
        "expected_binding_revision": current["task"]["binding_revision"],
        "expected_binding": {"goal": contract.goal, "session_id": session_id},
        "expected_root": str(root),
        "expected_criteria": list(contract.acceptance_criteria),
        "idempotency_key": "checkpoint-retry-once",
        "max_response_tokens": 4096,
    }
    before_events = len(app.agent_state.events(f"task:{task_id}"))

    now[0] += 10
    first = _call(request)
    assert first["success"] is True, first
    renewed = first["attempt_fence"]
    assert renewed["attempt_id"] == claim["attempt_fence"]["attempt_id"]
    assert renewed["fencing_token"] == claim["attempt_fence"]["fencing_token"]
    assert renewed["expires_at"] > claim["attempt_fence"]["expires_at"]
    first_events = len(app.agent_state.events(f"task:{task_id}"))
    assert first_events == before_events + 1
    after_first = _call({
        "action": "task_get",
        "root": str(root),
        "task_id": task_id,
        "max_response_tokens": 4096,
    })["task"]

    # Simulate the MCP caller retrying the unchanged request after losing its
    # first response. The original fence token and idempotency key are reused.
    now[0] += 10
    replay = _call(request)
    assert replay["success"] is True, replay
    replay_fence = replay["attempt_fence"]
    assert replay_fence["attempt_id"] == renewed["attempt_id"]
    assert replay_fence["fencing_token"] == renewed["fencing_token"]
    assert replay_fence["expires_at"] > renewed["expires_at"]
    after_replay = _call({
        "action": "task_get",
        "root": str(root),
        "task_id": task_id,
        "max_response_tokens": 4096,
    })["task"]
    assert len(app.agent_state.events(f"task:{task_id}")) == first_events
    assert after_replay["checkpoint_revision"] == after_first["checkpoint_revision"]
    assert after_replay["binding_revision"] == current["task"]["binding_revision"]
