import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStatus, TaskStore


def test_completion_preflights_response_budget_once(tmp_path, monkeypatch):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(
        GoalContract(goal="Routine local task"),
        ScopeContext(repository_id=str(tmp_path), task_id="routine"),
    )
    original = store.preflight_completion_response_budget
    calls = []

    def preflight(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "preflight_completion_response_budget", preflight)
    completed = store.complete(task.task_id, actor=task.owner, response_budget_tokens=8192)
    assert completed.status is TaskStatus.COMPLETED
    assert len(calls) == 1


def test_invalid_completion_budget_leaves_task_unchanged(tmp_path):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(
        GoalContract(goal="Routine local task"),
        ScopeContext(repository_id=str(tmp_path), task_id="routine"),
    )
    with pytest.raises(ValueError, match="response_budget_tokens"):
        store.complete(task.task_id, actor=task.owner, response_budget_tokens=0)
    assert store.get(task.task_id).status == task.status
