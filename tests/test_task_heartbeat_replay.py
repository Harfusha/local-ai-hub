from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest

from local_ai_hub import agent_task_mutation
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStore


def _store_and_task(tmp_path):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite"))
    task = store.create(
        GoalContract(goal="Heartbeat lifecycle", acceptance_criteria=("recorded",)),
        ScopeContext(task_id="heartbeat-task"),
        task_id="heartbeat-task",
    )
    return store, task


@pytest.mark.parametrize("ttl", [float("nan"), float("inf"), float("-inf"), True, False, "30", 10 ** 400])
def test_heartbeat_rejects_invalid_ttl_without_mutating(tmp_path, ttl):
    store, task = _store_and_task(tmp_path)
    with pytest.raises(ValueError, match="heartbeat TTL"):
        store.heartbeat(task.task_id, ttl, actor=task.owner)
    assert store.get(task.task_id) == task
    assert not any(event.kind == "task.heartbeat" for event in
                   store.state_store.events(stream_id=f"task:{task.task_id}", limit=20))


def test_heartbeat_without_key_does_not_collide_within_second(tmp_path, monkeypatch):
    store, task = _store_and_task(tmp_path)
    times = iter((1_800_000_000.1, 1_800_000_000.2))
    monkeypatch.setattr(agent_task_mutation, "time", SimpleNamespace(time=lambda: next(times)))
    first = store.heartbeat(task.task_id, 30, actor=task.owner)
    second = store.heartbeat(task.task_id, 30, actor=task.owner)
    assert second.heartbeat_expires_at > first.heartbeat_expires_at
    events = store.state_store.events(stream_id=f"task:{task.task_id}", limit=20)
    assert len([event for event in events if event.kind == "task.heartbeat"]) == 2


def test_heartbeat_replay_binds_actor_and_ttl_without_extending_expiry(tmp_path):
    store, task = _store_and_task(tmp_path)
    first = store.heartbeat(task.task_id, 30, actor=task.owner, idempotency_key="heartbeat-once")
    replay = store.heartbeat(task.task_id, 30, actor=task.owner, idempotency_key="heartbeat-once")
    assert replay.heartbeat_expires_at == first.heartbeat_expires_at
    assert replay.updated_at == first.updated_at
    with pytest.raises(ValueError, match="idempotency key"):
        store.heartbeat(task.task_id, 60, actor=task.owner, idempotency_key="heartbeat-once")
    with pytest.raises(ValueError, match="idempotency key"):
        store.heartbeat(task.task_id, 30, actor="another", idempotency_key="heartbeat-once")


def test_concurrent_same_key_heartbeat_commits_once(tmp_path, monkeypatch):
    store, task = _store_and_task(tmp_path)
    barrier = Barrier(2)
    commit = store._commit_update

    def synchronized_commit(*args, **kwargs):
        barrier.wait(timeout=10)
        return commit(*args, **kwargs)

    monkeypatch.setattr(store, "_commit_update", synchronized_commit)

    def heartbeat():
        return store.heartbeat(task.task_id, 30, actor=task.owner, idempotency_key="same-request")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: heartbeat(), range(2)))
    assert results[0].heartbeat_expires_at == results[1].heartbeat_expires_at
    events = store.state_store.events(stream_id=f"task:{task.task_id}", limit=20)
    assert len([event for event in events if event.kind == "task.heartbeat"]) == 1
