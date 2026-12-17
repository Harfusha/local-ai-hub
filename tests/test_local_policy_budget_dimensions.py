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


def test_checkpoint_can_record_progress_after_external_calls_are_used(tmp_path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import AgentScope, ScopeContext
    from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskStatus, TaskStore

    engine = PolicyEngine()
    engine.set_budget("local-task", max_external_calls=1)
    from local_ai_hub.agent_policy import BudgetCost
    engine.consume("local-task", BudgetCost(external_calls=1))
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    contract = GoalContract(goal="Local change", acceptance_criteria=("check",), scope=AgentScope.TASK,
        slo_profile={"verified_execution": {"version": 1, "units": {"check": {"evidence_type": "source_review"}}}})
    task = store.create(contract, ScopeContext(repository_id="repo-1", branch="main", task_id="local-task"),
                        task_id="local-task")
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="start")
    store.policy_engine = engine
    updated = store.checkpoint(task.task_id, TaskCheckpoint(phase="local-review"))
    assert updated.status == TaskStatus.ACTIVE
    assert updated.checkpoint.phase == "local-review"
