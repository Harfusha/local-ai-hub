from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract
from test_mcp_explicit_task_fencing import active_mcp, live_task_api


def test_http_heartbeat_rejects_invalid_ttl_without_mutation(live_task_api):
    app, client, root = live_task_api
    task = app.agent_tasks.create(
        GoalContract(goal="Heartbeat validation", acceptance_criteria=("recorded",)),
        ScopeContext(task_id="heartbeat-http"), task_id="heartbeat-http",
        actor="agent", repo_root=str(root),
    )
    baseline = app.agent_tasks.get(task.task_id, repo_root=str(root))
    for ttl in (True, False, "30", "nan", float("nan"), float("inf")):
        result = client.post("/api/agent-state/tasks", {
            "action": "heartbeat", "root": str(root), "task_id": task.task_id,
            "ttl_seconds": ttl, "idempotency_key": "heartbeat-invalid",
        })
        assert result["success"] is False, result
        assert result.get("terminal") is True
        assert app.agent_tasks.get(task.task_id, repo_root=str(root)) == baseline
