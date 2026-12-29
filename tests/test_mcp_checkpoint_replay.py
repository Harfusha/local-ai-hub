from agent_fixture_support import task_contract
from local_ai_hub.agent_identity import ScopeContext
from test_mcp_explicit_task_fencing import _call, _checkpoint, active_mcp, live_task_api


def test_lost_checkpoint_ack_replays_once_after_same_client_reclaims(live_task_api):
    app, _, root = live_task_api
    tasks = app.agent_tasks
    task_id, session_id = "replay-task", "replay-session"
    tasks.create(
        task_contract("Recover an unacknowledged checkpoint"),
        ScopeContext(session_id=session_id, task_id=task_id),
        task_id=task_id, actor="agent", repo_root=str(root),
    )
    now = [1000.0]
    tasks.fencing_store._clock = lambda: now[0]
    scope = {"root": str(root), "task_id": task_id, "max_response_tokens": 2048}
    claim = dict(scope, action="task_claim", session_id=session_id, client_instance_id="replay-client")

    def claim_fence():
        result = _call(claim)
        if result.get("success") is not True or not isinstance(result.get("attempt_fence"), dict):
            raise AssertionError({
                key: result.get(key) for key in ("status_code", "error_code", "terminal", "retryable")
            })
        return result["attempt_fence"]

    original = claim_fence()
    before = _call(dict(scope, action="task_get"))["task"]
    checkpoint = _checkpoint()
    checkpoint["state_data"]["memory_audit"] = {
        "used_ids": [], "not_used_reason": "Isolated replay fixture has no reusable memory.",
    }
    request = dict(
        scope, action="task_checkpoint", session_id=session_id, checkpoint=checkpoint,
        expected_revision=before["checkpoint_revision"],
        expected_binding_revision=before["binding_revision"], idempotency_key="lost-ack",
    )
    now[0] += 10
    stream = f"task:{task_id}"
    before_events = len(tasks.state_store.events(stream))
    _call(dict(request, attempt_fence=original))  # Client loses the entire response.
    committed = tasks.get(task_id, repo_root=str(root))
    assert committed.checkpoint.phase == "implement"
    committed_events = len(tasks.state_store.events(stream))
    assert committed_events == before_events + 1
    event = tasks.state_store.event_by_idempotency_key(stream, "lost-ack")
    assert event is not None

    # Even the same client cannot reclaim a live attempt. The lost response
    # renewed it for 300 seconds beyond the checkpoint, not the initial claim.
    now[0] = original["expires_at"] + 1
    conflict = _call(claim)
    assert conflict.get("success") is False
    assert conflict.get("error_code") == "task_attempt_already_active"
    now[0] += 10
    recovered = claim_fence()
    assert recovered["fencing_token"] > original["fencing_token"]
    assert recovered["expires_at"] > now[0]
    reclaimed = tasks.get(task_id, repo_root=str(root))
    assert reclaimed.checkpoint == committed.checkpoint
    now[0] += 10
    replay = _call(dict(request, attempt_fence=recovered))
    assert replay.get("success") is True, replay.get("error_code")
    assert replay["attempt_fence"]["expires_at"] > recovered["expires_at"]
    assert len(tasks.state_store.events(stream)) == committed_events
    assert tasks.state_store.event_by_idempotency_key(stream, "lost-ack") == event
    assert tasks.get(task_id, repo_root=str(root)) == reclaimed
    after = _call(dict(scope, action="task_get"))["task"]
    assert after["checkpoint_revision"] != before["checkpoint_revision"]
    assert after["binding_revision"] == before["binding_revision"]
