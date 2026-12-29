from __future__ import annotations

from agent_fixture_support import task_contract
from local_ai_hub import http_server
from local_ai_hub.agent_identity import ScopeContext
from test_mcp_explicit_task_fencing import _checkpoint, active_mcp, live_task_api


def test_http_checkpoint_rejects_stale_revision_without_overwrite(live_task_api, monkeypatch):
    app, client, root = live_task_api
    task_id, session_id = "http-cas-task", "http-cas-session"
    contract = task_contract("Verify HTTP checkpoint compare-and-swap")
    app.agent_tasks.create(
        contract, ScopeContext(session_id=session_id, task_id=task_id),
        task_id=task_id, actor="agent", repo_root=str(root),
    )
    now = [1000.0]
    monkeypatch.setattr(app.agent_tasks.fencing_store, "_clock", lambda: now[0])
    path = "/api/agent-state/tasks"
    scope = {"root": str(root), "task_id": task_id}
    claimed = client.post(path, {
        **scope, "action": "claim", "session_id": session_id, "client_instance_id": "http-cas-client",
    })
    assert claimed["success"] is True, claimed
    initial = client.post(path, {**scope, "action": "get"})["task"]
    checkpoint = _checkpoint()
    checkpoint["state_data"]["memory_audit"] = {
        "used_ids": [], "not_used_reason": "No reusable memory is relevant to this fixture.",
    }
    request = {
        **scope, "action": "checkpoint", "session_id": session_id,
        "checkpoint": checkpoint, "attempt_fence": claimed["attempt_fence"],
        "expected_revision": initial["checkpoint_revision"],
        "expected_binding_revision": initial["binding_revision"],
        "expected_binding": {"goal": contract.goal, "session_id": session_id},
        "expected_root": str(root), "expected_criteria": list(contract.acceptance_criteria),
        "idempotency_key": "http-cas-write",
    }

    # Observe the actual HTTP status independently of the client's decoded body.
    statuses = []
    send_response = http_server.Handler.send_response

    def observe(handler, code, *args, **kwargs):
        if handler.path == path and handler.command == "POST":
            statuses.append(code)
        return send_response(handler, code, *args, **kwargs)

    monkeypatch.setattr(http_server.Handler, "send_response", observe)
    now[0] += 10
    saved = client.post(path, request)
    assert statuses == [200]
    assert saved["success"] is True, saved
    current = client.post(path, {**scope, "action": "get"})["task"]
    assert current["checkpoint_revision"] != initial["checkpoint_revision"]
    stored = app.agent_tasks.get(task_id, repo_root=str(root)).checkpoint.to_dict()
    assert stored["next_action"] == checkpoint["next_action"]

    statuses.clear()
    stale = client.post(path, {
        **request, "attempt_fence": saved["attempt_fence"],
        "expected_binding_revision": current["binding_revision"],
        "checkpoint": {**checkpoint, "next_action": "overwrite from stale writer"},
        "idempotency_key": "http-cas-stale",
    })
    assert statuses == [409], stale
    assert stale["success"] is False
    assert stale["error_code"] == "task_checkpoint_revision_mismatch"
    assert stale["mutation_applied"] is False
    after = client.post(path, {**scope, "action": "get"})["task"]
    assert after["checkpoint_revision"] == current["checkpoint_revision"]
    assert app.agent_tasks.get(task_id, repo_root=str(root)).checkpoint.to_dict() == stored
