from types import SimpleNamespace

import pytest

from local_ai_hub.agent_policy import ActionRequest, Budget, CapabilityGrant, PolicyEngine, RiskClass


def _engine(budget):
    engine = object.__new__(PolicyEngine)
    engine.auxiliary_actions_enabled = True
    engine.get_budget = lambda _task_id: budget
    return engine


def _request(action):
    return ActionRequest(action=action, risk_class=RiskClass.READ, details={"auxiliary_action": True})


def test_external_call_limit_does_not_block_authorized_local_repair():
    budget = Budget(task_id="task", max_external_calls=1, used_external_calls=1)
    engine = _engine(budget)
    task = SimpleNamespace(task_id="task")
    grant = CapabilityGrant(grant_id="local", allowed=frozenset({"repair", "run", "model_inference"}))
    assert engine.authorize(_request("repair"), task, grant).allowed
    assert not engine.authorize(_request("run"), task, grant).allowed
    assert not engine.authorize(_request("model_inference"), task, grant).allowed
    assert not engine.authorize(_request("repair"), task, None).allowed


@pytest.mark.parametrize("usage", [{"used_tokens": 10, "max_tokens": 10},
                                  {"used_compute_seconds": 2, "max_compute_seconds": 2}])
def test_local_repair_still_respects_compute_and_token_limits(usage):
    engine = _engine(Budget(task_id="task", **usage))
    grant = CapabilityGrant(grant_id="local", allowed=frozenset({"repair"}))
    assert not engine.authorize(_request("repair"), SimpleNamespace(task_id="task"), grant).allowed
