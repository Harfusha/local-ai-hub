from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
from threading import Barrier, local
from contextlib import closing

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import (
    ConcurrentTaskUpdateError,
    GoalContract,
    TaskCheckpoint,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.sqlite_support import connect_sqlite


def test_competing_generation_advances_do_not_silently_share_a_generation(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(GoalContract(goal="generation CAS"), ScopeContext(task_id="generation-cas"),
                        task_id="generation-cas")
    barrier = Barrier(2)
    original_get = tasks.get

    def synchronized_get(task_id):
        snapshot = original_get(task_id)
        barrier.wait(timeout=5)
        return snapshot

    def advance(_):
        try:
            return tasks.advance_mutation_generation(task.task_id)
        except ConcurrentTaskUpdateError as exc:
            return exc

    tasks.get = synchronized_get
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(advance, range(2)))
    finally:
        tasks.get = original_get
    assert sum(isinstance(outcome, ConcurrentTaskUpdateError) for outcome in outcomes) == 1
    assert original_get(task.task_id).checkpoint.state_data["mutation_generation"] == 1
    retried = tasks.advance_mutation_generation(task.task_id)
    assert retried.checkpoint.state_data["mutation_generation"] == 2


def test_competing_transitions_use_compare_and_set(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="CAS transition"),
        ScopeContext(task_id="cas-task"),
        task_id="cas-task",
    )
    tasks.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="test",
        idempotency_key="start",
    )
    barrier = Barrier(2)
    original_get = tasks.get

    def transition(target: TaskStatus, key: str):
        try:
            return tasks.transition(
                task.task_id,
                target,
                reason="competing update",
                actor="test",
                idempotency_key=key,
            )
        except ConcurrentTaskUpdateError as exc:
            return exc

    def synchronized_get(task_id: str):
        snapshot = original_get(task_id)
        barrier.wait(timeout=2)
        return snapshot

    tasks.get = synchronized_get
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(
            pool.map(
                lambda pair: transition(*pair),
                ((TaskStatus.WAITING, "wait"), (TaskStatus.BLOCKED, "block")),
            )
        )
    tasks.get = original_get

    successes = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
    conflicts = [outcome for outcome in outcomes if isinstance(outcome, ConcurrentTaskUpdateError)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    current = tasks.get(task.task_id)
    assert current is not None
    assert current.status in {TaskStatus.WAITING, TaskStatus.BLOCKED}
    transition_events = [
        event
        for event in state_store.events(stream_id=f"task:{task.task_id}")
        if event.kind == "task.transitioned"
    ]
    assert len(transition_events) == 2  # start plus one winning update


def test_competing_checkpoint_updates_use_compare_and_set(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="CAS checkpoint"),
        ScopeContext(task_id="cas-checkpoint"),
        task_id="cas-checkpoint",
    )
    barrier = Barrier(2)
    original_get = tasks.get

    def synchronized_get(task_id: str):
        snapshot = original_get(task_id)
        barrier.wait(timeout=2)
        return snapshot

    def checkpoint(phase: str):
        try:
            return tasks.checkpoint(
                task.task_id,
                TaskCheckpoint(phase=phase),
                idempotency_key=f"checkpoint-{phase}",
            )
        except ConcurrentTaskUpdateError as exc:
            return exc

    tasks.get = synchronized_get
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(checkpoint, ("one", "two")))
    tasks.get = original_get

    successes = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
    conflicts = [outcome for outcome in outcomes if isinstance(outcome, ConcurrentTaskUpdateError)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    current = tasks.get(task.task_id)
    assert current is not None
    assert current.checkpoint.phase in {"one", "two"}
    events = state_store.events(stream_id=f"task:{task.task_id}")
    assert [event.kind for event in events].count("task.checkpointed") == 1


def test_checkpoint_revision_cas_is_shared_by_independent_task_stores(tmp_path):
    from local_ai_hub.agent_task_mutation import _checkpoint_revision

    db_path = tmp_path / "agent-state.sqlite3"
    first = TaskStore(AgentStateStore(db_path))
    task = first.create(
        GoalContract(goal="Independent store checkpoint CAS"),
        ScopeContext(repository_id="repo-1", session_id="session-1", task_id="shared-cas"),
        task_id="shared-cas",
    )
    second = TaskStore(AgentStateStore(db_path))
    revision = _checkpoint_revision(task.checkpoint)
    barrier = Barrier(2)

    def synchronize_read(store):
        original_get = store.get

        def get(task_id):
            snapshot = original_get(task_id)
            if task_id == "shared-cas":
                barrier.wait(timeout=3)
            return snapshot

        store.get = get
        return original_get

    first_get = synchronize_read(first)
    second_get = synchronize_read(second)

    def checkpoint(store, phase):
        try:
            return store.checkpoint(
                "shared-cas",
                TaskCheckpoint(phase=phase),
                expected_revision=revision,
                actor="opencode-local",
                idempotency_key=f"checkpoint-{phase}",
            )
        except ConcurrentTaskUpdateError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda item: checkpoint(*item), ((first, "one"), (second, "two"))))

    first.get = first_get
    second.get = second_get
    successes = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
    conflicts = [outcome for outcome in outcomes if isinstance(outcome, ConcurrentTaskUpdateError)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    stored = first.get("shared-cas")
    assert stored is not None and stored.checkpoint.phase in {"one", "two"}
    events = first.state_store.events(stream_id="task:shared-cas")
    assert [event.kind for event in events].count("task.checkpointed") == 1


def test_competing_complete_calls_use_compare_and_set(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="CAS complete"),
        ScopeContext(task_id="cas-complete"),
        task_id="cas-complete",
    )
    barrier = Barrier(2)
    thread_state = local()
    original_get = tasks.get

    def synchronized_get(task_id: str):
        snapshot = original_get(task_id)
        thread_state.get_count = getattr(thread_state, "get_count", 0) + 1
        if thread_state.get_count == 2:
            barrier.wait(timeout=2)
        return snapshot

    def complete(key: str):
        try:
            return tasks.complete(
                task.task_id,
                actor="test",
                idempotency_key=key,
            )
        except ConcurrentTaskUpdateError as exc:
            return exc

    tasks.get = synchronized_get
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(complete, ("complete-one", "complete-two")))
    tasks.get = original_get

    successes = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
    conflicts = [outcome for outcome in outcomes if isinstance(outcome, ConcurrentTaskUpdateError)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    current = tasks.get(task.task_id)
    assert current is not None
    assert current.status == TaskStatus.COMPLETED
    events = state_store.events(stream_id=f"task:{task.task_id}")
    assert [event.kind for event in events].count("task.transitioned") == 3


def test_task_creation_rolls_back_projection_when_event_insert_fails(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    tasks._init_projection_table()
    with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
        con.execute(
            """
            CREATE TRIGGER fail_task_created BEFORE INSERT ON agent_events
            WHEN NEW.kind = 'task.created'
            BEGIN
                SELECT RAISE(ABORT, 'atomic test failure');
            END;
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="atomic test failure"):
        tasks.create(
            GoalContract(goal="atomic create"),
            ScopeContext(task_id="atomic-create"),
            task_id="atomic-create",
        )

    assert tasks.get("atomic-create") is None
    assert state_store.events(stream_id="task:atomic-create") == []


def test_checkpoint_write_budget_survives_brief_sqlite_contention(tmp_path, monkeypatch):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="bounded checkpoint write"),
        ScopeContext(task_id="bounded-checkpoint"),
        task_id="bounded-checkpoint",
    )

    original_refresh = tasks._refresh_task_search_index

    def delayed_refresh(con, task_id):
        time.sleep(0.35)
        return original_refresh(con, task_id)

    monkeypatch.setattr(tasks, "_refresh_task_search_index", delayed_refresh)
    result = tasks.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="test"),
        actor="test",
        idempotency_key="slow-but-valid-checkpoint",
    )

    assert result.checkpoint.phase == "test"
