"""Change invalidation must preserve task state and reject stale snapshots."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import ConcurrentTaskUpdateError, GoalContract
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.agent_verification import ChangeIntent, VerificationStore
from local_ai_hub.verified_execution import MUTATION_FRESHNESS_KEY


def _stores(tmp_path):
    tasks = TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    task = tasks.create(
        GoalContract(goal="Keep operator state during invalidation", acceptance_criteria=("verified",),
                     slo_profile={"verified_execution": {
                         "version": 1, "units": {"verified": {"evidence_type": "test"}},
                     }}),
        ScopeContext(task_id="task-change"), task_id="task-change",
    )
    task = tasks.checkpoint(task.task_id, replace(
        task.checkpoint, phase="implementation", next_action="Await operator clarification",
        affected_paths=("original.py",), evidence_ids=("existing-evidence",),
        blockers=("Operator decision is pending",),
        state_data={**task.checkpoint.state_data, "operator_note": "Keep the compatibility constraint"},
    ))
    return tasks, VerificationStore(tasks.state_store, task_store=tasks), task


def test_record_change_preserves_blockers_and_checkpoint_content(tmp_path):
    tasks, verification, before = _stores(tmp_path)
    change = ChangeIntent.create(before.task_id, affected_paths=("modified.py",))

    verification.record_change(change)
    after = tasks.get(before.task_id)
    assert after is not None
    assert after.checkpoint.blockers == before.checkpoint.blockers
    assert after.checkpoint.phase == before.checkpoint.phase
    assert after.checkpoint.next_action == before.checkpoint.next_action
    assert after.checkpoint.evidence_ids == before.checkpoint.evidence_ids
    assert after.checkpoint.affected_paths == ("original.py", "modified.py")
    assert after.checkpoint.state_data["operator_note"] == before.checkpoint.state_data["operator_note"]
    assert after.checkpoint.state_data["mutation_generation"] == 1
    assert after.checkpoint.state_data[MUTATION_FRESHNESS_KEY] == {
        "generation": 1, "criteria": {"verified": 1},
    }
    verification.record_change(change)
    assert tasks.get(before.task_id) == after


def test_record_change_rejects_concurrent_operator_checkpoint_without_publishing_intent(tmp_path, monkeypatch):
    tasks, verification, before = _stores(tmp_path)
    change = ChangeIntent.create(before.task_id, affected_paths=("modified.py",))
    checkpoint = tasks.checkpoint

    def edit_before_invalidation(task_id, candidate, **kwargs):
        current = tasks.get(task_id)
        checkpoint(task_id, replace(
            current.checkpoint, blockers=("New operator blocker",),
            state_data={**current.checkpoint.state_data, "operator_note": "New operator decision"},
        ), actor="operator")
        return checkpoint(task_id, candidate, **kwargs)

    monkeypatch.setattr(tasks, "checkpoint", edit_before_invalidation)
    with pytest.raises(ConcurrentTaskUpdateError):
        verification.record_change(change)

    after = tasks.get(before.task_id)
    assert after.checkpoint.blockers == ("New operator blocker",)
    assert after.checkpoint.state_data["operator_note"] == "New operator decision"
    assert after.checkpoint.state_data.get("mutation_generation", 0) == 0
    with closing(sqlite3.connect(tasks.state_store.db_path)) as con:
        assert con.execute("SELECT 1 FROM agent_change_intents WHERE change_id=?", (change.change_id,)).fetchone() is None
    assert tasks.state_store.event_by_idempotency_key(
        f"change:{before.task_id}", f"chg_{change.change_id}",
    ) is None
