from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import multiprocessing
import os
from pathlib import Path
from threading import Barrier

import pytest

from local_ai_hub import agent_task_rollback
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import ConcurrentTaskUpdateError, GoalContract, TaskCheckpoint
from local_ai_hub.agent_tasks import TaskStore


def test_rollback_guard_preserves_foreign_attempt_with_same_work_id(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.work_fencing import FencingLeaseStore, LeaseUnavailableError

    fencing = FencingLeaseStore(tmp_path / "fencing.sqlite3")
    store = SimpleNamespace(fencing_store=fencing)
    root = str(tmp_path)
    work_id = "task-rollback:shared"
    foreign = fencing.claim_attempt(root, work_id, "another-writer", ttl_seconds=60)
    try:
        with pytest.raises(LeaseUnavailableError):
            with agent_task_rollback._writer_guard(store, root, "shared", ["module.py"]):
                pytest.fail("another owner's attempt must remain active")
        assert fencing.get_active_attempt(root, work_id) == foreign
    finally:
        fencing.release_attempt(foreign)


def _crash_after_rollback_commit(state_path: str, task_id: str) -> None:
    tasks = TaskStore(AgentStateStore(state_path))
    commit = tasks._run_ordered_task_write

    def commit_then_exit(*args: object, **kwargs: object):
        commit(*args, **kwargs)
        os._exit(73)

    tasks._run_ordered_task_write = commit_then_exit
    tasks.rollback(
        task_id, actor="test-agent", idempotency_key="rollback-after-crash",
        reason="recover committed checkpoint",
    )


def _bound_project(tmp_path: Path):
    from local_ai_hub.repo_plan import agent_bridge
    from local_ai_hub.repo_plan.storage import RepoPlanStorage
    from local_ai_hub.verified_execution import normalize_execution
    from tests.agent_fixture_support import bootstrap_project

    root = tmp_path / "temporary-project"
    project_id = bootstrap_project(root)
    state_path = tmp_path / "agent_state.sqlite3"
    tasks = TaskStore(AgentStateStore(state_path))
    criteria = ["checkpoint and plan stay consistent"]
    execution = normalize_execution(criteria, {
        "version": 1,
        "units": {criteria[0]: {"dimension": "verification", "evidence_type": "test"}},
    })
    contract = GoalContract(
        goal="Verify temporary project checkpoint recovery",
        acceptance_criteria=criteria,
        slo_profile={"verified_execution": execution},
    )
    task = tasks.create(
        contract,
        context=ScopeContext(repository_id=project_id, session_id="core15-test"),
        task_id="task-checkpoint",
        actor="test-agent",
        repo_root=str(root),
    )
    plan_path = ".local-ai-hub/plans/plan_checkpoint.plan.json"
    storage = RepoPlanStorage(root)
    storage.save_plan_file(plan_path, {
        "schema_version": 1,
        "id": "plan_checkpoint",
        "title": "Checkpoint recovery",
        "description": "",
        "lifecycle": "active",
        "spec_refs": [],
        "default_target_ref": "refs/heads/master",
        "tasks": {"task_checkpoint": {
            "title": "Checkpoint recovery",
            "description": "",
            "kind": "code",
            "work_status": "planned",
            "depends_on": [],
            "clarifications": [],
            "acceptance_criteria": criteria,
            "next_action": "",
            "blocker": None,
            "verified_execution": execution,
        }},
    })
    binding = agent_bridge.TaskBindingManager(root).bind_task(
        task.task_id, "plan_checkpoint", "task_checkpoint", plan_path,
    )
    agent_bridge.bind_plan_execution(
        tasks,
        root=str(root),
        task_id=task.task_id,
        plan_id="plan_checkpoint",
        plan_task_id="task_checkpoint",
        session_id="core15-test",
    )
    return root, state_path, tasks, storage, binding, task


@pytest.mark.parametrize("failure_point", ["fsync", "replace"])
def test_failed_recovery_intent_publication_preserves_previous_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_point: str,
) -> None:
    root = tmp_path / "temporary-project"
    root.mkdir()
    path = agent_task_rollback._intent_path(str(root), "task-checkpoint")
    previous = {"version": 1, "task_id": "task-checkpoint", "files": {}}
    replacement = {**previous, "event_id": "new-rollback"}
    agent_task_rollback._write_intent(path, previous)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError(f"injected {failure_point} failure")

    with monkeypatch.context() as patch:
        patch.setattr(agent_task_rollback.os, failure_point, fail)
        with pytest.raises(OSError, match=f"injected {failure_point} failure"):
            agent_task_rollback._write_intent(path, replacement)

    assert agent_task_rollback._read_intent(path) == previous
    assert list(path.parent.glob(".*.tmp")) == []


def test_committed_checkpoint_rollback_recovers_task_and_bound_plan(tmp_path: Path) -> None:
    root, state_path, tasks, storage, binding, task = _bound_project(tmp_path)
    target = root / "module.py"
    target.write_bytes(b"first checkpoint\n")
    tasks.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="first", next_action="keep first", affected_paths=("module.py",)),
        capture_files=True,
        actor="test-agent",
    )
    target.write_bytes(b"second checkpoint\n")
    tasks.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="second", next_action="keep second", affected_paths=("module.py",)),
        capture_files=True,
        actor="test-agent",
    )

    process = multiprocessing.get_context("spawn").Process(
        target=_crash_after_rollback_commit,
        args=(str(state_path), task.task_id),
    )
    process.start()
    process.join(20)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("rollback child did not reach the post-commit crash boundary")
    assert process.exitcode == 73

    assert agent_task_rollback._intent_path(str(root), task.task_id).exists()
    restarted = TaskStore(AgentStateStore(state_path))
    recovered = restarted.rollback(
        task.task_id, actor="test-agent", idempotency_key="rollback-after-crash",
        reason="recover committed checkpoint",
    )
    plan, _ = storage.read_plan_file(binding.plan_rel_path)

    assert recovered.checkpoint.phase == "first"
    assert target.read_bytes() == b"first checkpoint\n"
    assert plan["tasks"]["task_checkpoint"]["next_action"] == recovered.checkpoint.next_action
    assert not agent_task_rollback._intent_path(str(root), task.task_id).exists()


def test_concurrent_checkpoints_leave_plan_matching_persisted_task(tmp_path: Path) -> None:
    _root, _state_path, tasks, storage, binding, task = _bound_project(tmp_path)
    barrier = Barrier(2)

    def checkpoint(action: str):
        barrier.wait(timeout=10)
        return tasks.checkpoint(
            task.task_id, TaskCheckpoint(phase="parallel", next_action=action), actor=action,
        )

    successes = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(checkpoint, action) for action in ("writer one", "writer two")]
        for future in futures:
            try:
                successes.append(future.result(timeout=20))
            except ConcurrentTaskUpdateError:
                pass

    assert successes
    persisted = tasks.get(task.task_id)
    plan, _ = storage.read_plan_file(binding.plan_rel_path)
    assert plan["tasks"]["task_checkpoint"]["next_action"] == persisted.checkpoint.next_action
