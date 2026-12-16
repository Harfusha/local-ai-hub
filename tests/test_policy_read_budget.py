from types import SimpleNamespace

from local_ai_hub.agent_policy import (
    ActionRequest,
    BudgetUnavailableError,
    CapabilityGrant,
    PolicyEngine,
    RiskClass,
)


def test_reading_task_does_not_require_execution_budget(monkeypatch):
    policy = PolicyEngine()

    def unavailable(_task_id):
        raise BudgetUnavailableError("unavailable")

    monkeypatch.setattr(policy, "get_budget", unavailable)
    task = SimpleNamespace(task_id="task-example")
    read = ActionRequest(action="stats", risk_class=RiskClass.READ)
    assert policy.authorize(read, task).allowed
    assert not policy.authorize(
        read, task, CapabilityGrant(grant_id="deny", denied=frozenset({"stats"}))
    ).allowed
    assert not policy.authorize(ActionRequest(action="repair", risk_class=RiskClass.WRITE), task).allowed
