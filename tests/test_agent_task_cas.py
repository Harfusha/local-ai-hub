from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
from threading import Barrier, local
from contextlib import closing

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import (
    ConcurrentTaskUpdateError,
    GoalContract,
    TaskCheckpoint,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.sqlite_support import connect_sqlite
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore


def _task_contract(goal: str, evidence_type: str = "source_review") -> GoalContract:
    return GoalContract(
        goal=goal, acceptance_criteria=("task state is current",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "task state is current": {"evidence_type": evidence_type},
        }}},
    )


def test_competing_generation_advances_do_not_silently_share_a_generation(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(_task_contract("generation CAS"), ScopeContext(task_id="generation-cas"),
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
        _task_contract("CAS transition"),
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
        _task_contract("CAS checkpoint"),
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


def test_competing_complete_calls_use_compare_and_set(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        _task_contract("CAS complete"),
        ScopeContext(task_id="cas-complete"),
        task_id="cas-complete",
    )
    tasks.transition(
        task.task_id, TaskStatus.ACTIVE, reason="start", actor="test", idempotency_key="cas-active",
    )
    task = tasks.transition(
        task.task_id, TaskStatus.VERIFYING, reason="verify", actor="test", idempotency_key="cas-verifying",
    )
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state_store, task_store=tasks, artifact_store=artifact_store)
    criterion = "task state is current"
    evidence_id = artifact_store.put_json({
        "kind": "work_source_review", "passed": True, "task_id": task.task_id,
        "owner": task.owner, "repository_revision": "", "mutation_generation": 0,
        "criteria": [criterion],
    }, kind="source_review")
    verifier.record(VerificationReceipt.create(
        task.task_id, criterion, evidence_type="source_review", evidence_id=evidence_id,
        owner=task.owner,
    ))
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
            _task_contract("atomic create"),
            ScopeContext(task_id="atomic-create"),
            task_id="atomic-create",
        )

    assert tasks.get("atomic-create") is None
    assert state_store.events(stream_id="task:atomic-create") == []


def test_checkpoint_write_budget_survives_brief_sqlite_contention(tmp_path, monkeypatch):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        _task_contract("bounded checkpoint write"),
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


def test_standalone_graph_revision_persists_all_metadata_and_rejects_stale_replay(tmp_path):
    from local_ai_hub.execution_steering import GRAPH_REVISION_KEY

    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    criteria = ("inspect: a.py", "review", "untouched")
    graph = {
        "version": 1,
        "profile": "custom",
        "required_dimensions": ["general"],
        "inventory": {
            "resources": ["a.py"],
            "checks": [{
                "name": "inspect",
                "dimension": "general",
                "evidence_type": "source_review",
                "priority": 50,
            }],
        },
        "units": {
            "inspect: a.py": {"dimension": "general", "evidence_type": "source_review",
                              "depends_on": [], "priority": 50},
            "review": {"dimension": "general", "evidence_type": "source_review",
                       "depends_on": ["inspect: a.py"], "priority": 50},
            "untouched": {"dimension": "general", "evidence_type": "source_review",
                          "depends_on": [], "priority": 50},
        },
    }
    task = tasks.create(
        GoalContract(goal="persist graph revision", acceptance_criteria=criteria,
                     slo_profile={"verified_execution": graph}),
        ScopeContext(task_id="graph-revision"),
        task_id="graph-revision",
        actor="test",
    )
    for criterion in criteria:
        tasks.add_verification_receipt(task.task_id, criterion, f"receipt:{criterion}")

    updated = tasks.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={GRAPH_REVISION_KEY: {
            "expected_revision": 1,
            "reason": "revise graph metadata",
            "patch": {
                "add_criteria": ["new obligation"],
                "checks": {"inspect": {"dimension": "security", "evidence_type": "test", "priority": 80}},
                "units": {
                    "review": {"evidence_type": "test", "priority": 90},
                    "new obligation": {"dimension": "security", "evidence_type": "test",
                                       "depends_on": ["untouched"]},
                },
                "required_dimensions": ["general", "security"],
            },
        }}),
        actor="test",
    )

    execution = updated.contract.slo_profile["verified_execution"]
    assert updated.checkpoint.state_data["contract_revision"] == 2
    assert updated.verification_receipts == {"untouched": "receipt:untouched"}
    assert execution["required_dimensions"] == ["general", "security"]
    assert execution["inventory"]["checks"][0] == {
        "name": "inspect", "dimension": "security", "evidence_type": "test", "priority": 80,
    }
    assert execution["units"]["review"]["evidence_type"] == "test"
    assert execution["units"]["review"]["priority"] == 90
    assert execution["units"]["new obligation"]["depends_on"] == ["untouched"]
    history = updated.checkpoint.state_data["contract_history"]
    assert history[0]["retired_criteria"] == ["inspect: a.py", "new obligation", "review"]

    reloaded = TaskStore(state_store).get(task.task_id)
    assert reloaded is not None
    assert reloaded.contract.to_dict() == updated.contract.to_dict()
    assert reloaded.verification_receipts == updated.verification_receipts
    with pytest.raises(ConcurrentTaskUpdateError, match="contract revision changed"):
        tasks.checkpoint(
            task.task_id,
            TaskCheckpoint(state_data={GRAPH_REVISION_KEY: {
                "expected_revision": 1,
                "reason": "stale replay",
                "patch": {"units": {"untouched": {"priority": 99}}},
            }}),
            actor="test",
        )
