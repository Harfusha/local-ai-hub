from types import SimpleNamespace

from local_ai_hub import agent_task_mutation
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStatus, TaskStore


def test_distinct_resumes_in_same_second_do_not_replay_old_transition(tmp_path, monkeypatch):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite"))
    task = store.create(
        GoalContract(goal="Resume lifecycle", acceptance_criteria=("recorded",)),
        ScopeContext(task_id="resume-task"), task_id="resume-task",
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, actor=task.owner, reason="start", idempotency_key="start")
    store.transition(task.task_id, TaskStatus.WAITING, actor=task.owner, reason="wait", idempotency_key="wait-1")
    monkeypatch.setattr(agent_task_mutation, "time", SimpleNamespace(time=lambda: 1_800_000_000.1))
    first = store.resume(task.task_id, actor=task.owner)
    assert first.status == TaskStatus.ACTIVE
    store.transition(task.task_id, TaskStatus.WAITING, actor=task.owner, reason="wait again", idempotency_key="wait-2")
    second = store.resume(task.task_id, actor=task.owner)
    assert second.status == TaskStatus.ACTIVE
    events = store.state_store.events(stream_id=f"task:{task.task_id}", limit=30)
    assert sum(event.payload.get("reason") == "resumed from checkpoint" for event in events) == 2
