from local_ai_hub.agent_policy import ActionRequest, BudgetCost, CapabilityGrant, PolicyEngine
from test_agent_policy import active_task
from test_daemon_lifecycle_hardening import _broker


def test_exhausted_budget_does_not_prevent_owned_cleanup():
    engine = PolicyEngine()
    task = active_task()
    engine.set_budget(task.task_id, max_tokens=1)
    engine.consume(task.task_id, BudgetCost(tokens=1))
    request = ActionRequest(action="stop_daemon", target="owned-process",
                            details={"auxiliary_action": True, "endpoint": "commands.stop_daemon"})
    assert engine.authorize(request, task).allowed is True
    denied = CapabilityGrant(grant_id="deny", denied=frozenset({"stop_daemon"}))
    assert engine.authorize(request, task, grant=denied).allowed is False
    assert engine.authorize(ActionRequest(action="stop_daemon", target="unknown"), task).allowed is False
    assert engine.authorize(ActionRequest(action="spawn_daemon", target="new"), task).allowed is False


def test_broker_routes_stop_without_developer_mutation_grant(tmp_path, monkeypatch):
    broker = _broker(tmp_path)
    broker.config["agent_policy"]["allow_developer_authorized_mutations"] = False
    broker.policy_engine.set_budget("daemon-test", max_tokens=1)
    broker.policy_engine.consume("daemon-test", BudgetCost(tokens=1))
    calls = []
    monkeypatch.setattr(broker, "_stop_daemon", lambda daemon_id, **kwargs: calls.append((daemon_id, kwargs)) or {"success": True})
    assert broker.stop_daemon("owned", task_id="daemon-test")["success"] is True
    assert calls == [("owned", {"expected_task_id": "daemon-test"})]
