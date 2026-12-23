from types import SimpleNamespace

import pytest

from local_ai_hub.agent_policy import ActionRequest, CapabilityGrant, PolicyEngine, RiskClass


@pytest.mark.parametrize("risk", [RiskClass.READ, RiskClass.WRITE])
def test_task_bound_grant_cannot_be_used_for_another_task(risk):
    policy = PolicyEngine()
    grant = CapabilityGrant(grant_id="scoped", task_id="task-a", allowed=frozenset({risk.value}))
    request = ActionRequest(action="example", risk_class=risk)
    assert policy.authorize(request, SimpleNamespace(task_id="task-a"), grant).allowed
    for task in (None, SimpleNamespace(task_id="task-b")):
        decision = policy.authorize(request, task, grant)
        assert not decision.allowed
        assert not decision.requires_approval


def test_delegation_keeps_task_scope():
    policy = PolicyEngine()
    parent = CapabilityGrant(grant_id="parent", task_id="task-a", allowed=frozenset({"read"}))
    child = policy.delegate(parent, {"read"})
    request = ActionRequest(action="example", risk_class=RiskClass.READ)
    assert child.task_id == "task-a"
    assert not policy.authorize(request, SimpleNamespace(task_id="task-b"), child).allowed


@pytest.mark.parametrize("action", ["model_inference", "http_probe", "config_update"])
def test_local_development_preference_cannot_grant_external_or_system_actions(tmp_path, action):
    from local_ai_hub.command_broker import CommandBroker

    broker = CommandBroker({
        "server": {"state_dir": str(tmp_path / "state")},
        "commands": {"enabled": True},
        "agent_policy": {"enabled": True, "allow_developer_authorized_mutations": True},
    }, artifacts=None, repo_state=None)
    broker.set_policy_engine(PolicyEngine())
    assert broker.authorize_auxiliary_action("repair_loop")["allowed"]
    decision = broker.authorize_auxiliary_action(action)
    assert not decision["allowed"]
    assert decision["requires_approval"]
