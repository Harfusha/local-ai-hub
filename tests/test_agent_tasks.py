from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from typing import Any
import pytest

from local_ai_hub import agent_tasks as agent_tasks_module
from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_tasks import (
    CompletionGateError,
    GoalContract,
    InvalidTransitionError,
    MAX_TASK_QUERY_SCAN_ROWS,
    TaskCheckpoint,
    TaskState,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.agent_verification import CompletionResult, VerificationReceipt, VerificationStore
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.task_memory_wire import task_memory_projection
from local_ai_hub.sqlite_support import connect_sqlite
from local_ai_hub import trace_context


@pytest.mark.parametrize(
    ("payload", "message"),
    [(None, "checkpoint must be a mapping"), ([], "checkpoint must be a mapping"),
     ({"state_data": None}, "state_data must be a mapping")],
)
def test_checkpoint_deserialization_rejects_invalid_shapes(payload, message) -> None:
    with pytest.raises(ValueError, match=message):
        TaskCheckpoint.from_dict(payload)


def test_task_state_deserialization_rejects_noncanonical_checkpoint_shape() -> None:
    payload = TaskState(
        task_id="task-canonical-shape", status=TaskStatus.ACTIVE,
        contract=GoalContract(goal="canonical task"), context=ScopeContext(),
    ).to_dict()
    del payload["checkpoint"]["state_data"]

    with pytest.raises(ValueError, match="checkpoint fields are not canonical"):
        TaskState.from_dict(payload)


def test_task_projection_rejects_partial_contract_fields(tmp_path: Path) -> None:
    store = TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    task = store.create(
        GoalContract(
            goal="canonical task",
            acceptance_criteria=("criterion",),
            slo_profile={"verified_execution": {
                "version": 1, "units": {"criterion": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(task_id="task-canonical-contract"),
        task_id="task-canonical-contract",
    )
    contract = task.contract.to_dict()
    del contract["description"]
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        con.execute(
            "UPDATE agent_tasks_projection SET contract = ? WHERE task_id = ?",
            (json.dumps(contract), task.task_id),
        )
        con.commit()

    with pytest.raises(ValueError, match="task contract fields are not canonical"):
        store.get(task.task_id)


def test_new_tasks_accept_ordinary_contract_without_verified_execution(tmp_path: Path) -> None:
    store = TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    task = store.create(
        GoalContract(goal="ordinary task", acceptance_criteria=("work recorded",)),
        ScopeContext(task_id="ordinary-task"), task_id="ordinary-task",
    )

    completed = store.complete(task.task_id, actor=task.owner, idempotency_key="ordinary-complete")

    assert completed.status is TaskStatus.COMPLETED
    assert completed.contract.slo_profile.get("verified_execution") is None
    assert completed.verification_receipts == {}


def test_checkpoint_clearing_blocker_persists_single_auditable_event(tmp_path: Path) -> None:
    store = TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    task_id = "task-checkpoint-clears-blocker"
    task = store.create(
        GoalContract(goal="Clear a resolved blocker"),
        ScopeContext(task_id=task_id),
        task_id=task_id,
    )
    actor = "checkpoint-author"
    store.transition(
        task_id,
        TaskStatus.ACTIVE,
        reason="Begin checkpointed work",
        actor=actor,
        idempotency_key="activate-checkpoint-task",
    )
    store.checkpoint(
        task_id,
        TaskCheckpoint(
            phase="implementation",
            next_action="Confirm dependency availability",
            blockers=("Dependency unavailable",),
        ),
        actor=actor,
        idempotency_key="checkpoint-set-blocker",
    )
    blocked = store.get(task_id)
    assert blocked is not None
    assert blocked.checkpoint.blockers == ("Dependency unavailable",)
    stream_id = f"task:{task_id}"
    checkpoint_events_before = tuple(
        event for event in store.state_store.events(stream_id)
        if event.kind == "task.checkpointed"
    )
    assert len(checkpoint_events_before) == 1

    resolution_reason = "Dependency became available and owner confirmed the blocker is resolved."
    resolved_checkpoint = TaskCheckpoint(
        phase="verification",
        next_action="Run focused check now that dependency is available",
        blockers=(),
        state_data={"resolution_reason": resolution_reason},
    )
    updated = store.checkpoint(
        task_id,
        resolved_checkpoint,
        actor=actor,
        idempotency_key="checkpoint-clear-blocker",
    )

    checkpoint_events_after = tuple(
        event for event in store.state_store.events(stream_id)
        if event.kind == "task.checkpointed"
    )
    resolved_events = tuple(
        event for event in checkpoint_events_after
        if event.idempotency_key == "checkpoint-clear-blocker"
    )
    assert len(checkpoint_events_after) == len(checkpoint_events_before) + 1
    assert len(resolved_events) == 1
    event = resolved_events[0]
    assert event.actor == actor
    assert tuple(event.payload["blockers"]) == ()
    assert event.payload["next_action"] == resolved_checkpoint.next_action
    assert event.payload["state_data"]["resolution_reason"] == resolution_reason
    assert updated.checkpoint.blockers == ()


@pytest.mark.parametrize(
    ("repository_id", "blockers", "next_action", "expected_action", "expected_reason"),
    [
        ("a" * 64, ("PRIVATE BLOCKER",), "PRIVATE NEXT ACTION", "recommend_pause", "checkpoint_has_blockers"),
        ("a" * 64, (), "PRIVATE NEXT ACTION", "recommend_continue", "checkpoint_has_next_action"),
        ("a" * 64, (), "", None, None),
        ("repo-1", ("PRIVATE BLOCKER",), "PRIVATE NEXT ACTION", None, None),
    ],
)
def test_checkpoint_shadow_proposal_uses_only_safe_metadata(
    store: TaskStore, repository_id, blockers, next_action, expected_action, expected_reason
):
    task_id = "task-shadow-checkpoint"
    task = store.create(
        GoalContract(goal="PRIVATE GOAL"),
        ScopeContext(repository_id=repository_id, branch="main", task_id=task_id),
        task_id=task_id,
    )
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent",
        idempotency_key="activate-shadow-task",
    )
    checkpoint = TaskCheckpoint(
        phase="PRIVATE PHASE",
        next_action=next_action,
        blockers=blockers,
        evidence_ids=("private-evidence-id",),
        state_data={"private": "PRIVATE STATE"},
    )

    updated = store.checkpoint(
        task.task_id,
        checkpoint,
        actor="agent",
        idempotency_key="shadow-checkpoint-event",
    )

    stream_id = f"task:{task_id}"
    events = tuple(
        event for event in store.state_store.events(stream_id)
        if event.kind == "host.shadow.observation.v3"
    )
    assert updated.checkpoint.phase == checkpoint.phase
    assert updated.checkpoint.next_action == checkpoint.next_action
    assert updated.checkpoint.blockers == checkpoint.blockers
    assert updated.checkpoint.evidence_ids == checkpoint.evidence_ids
    assert {key: value for key, value in updated.checkpoint.state_data.items()
            if key != "_verified_execution_progress"} == {
        **checkpoint.state_data,
        "contract_revision": 1,
    }
    assert len(events) == (1 if repository_id == "a" * 64 else 0)
    if repository_id != "a" * 64:
        return

    payload = events[0].payload
    assert events[0].stream_id == stream_id
    assert payload["source_state"] == {
        "task_status": "active",
        "has_blockers": bool(blockers),
        "has_next_action": bool(next_action),
    }
    serialized = json.dumps(payload)
    for private_value in (
        "PRIVATE GOAL",
        "PRIVATE PHASE",
        "PRIVATE NEXT ACTION",
        "PRIVATE BLOCKER",
        "PRIVATE STATE",
        "private-evidence-id",
    ):
        assert private_value not in serialized

    if not expected_action:
        assert payload["proposal"] == {
            "action": "none",
            "reason_code": "no_actionable_signal",
            "status": "not_proposed",
        }
        assert payload["outcome"] == "observed"
        return

    assert payload["proposal"]["action"] == expected_action
    assert payload["proposal"]["reason_code"] == expected_reason
    assert payload["permission_check"] == {
        "status": "not_evaluated",
        "would_be_denied": None,
    }

    reloaded_store = TaskStore(store.state_store)
    replayed = reloaded_store.checkpoint(
        task.task_id,
        checkpoint,
        actor="agent",
        idempotency_key="shadow-checkpoint-event",
    )
    assert replayed == updated
    assert tuple(
        event for event in reloaded_store.state_store.events(stream_id)
        if event.kind == "host.shadow.observation.v3"
    ) == events


def test_checkpoint_replay_does_not_shadow_a_later_projection(store: TaskStore, monkeypatch):
    from local_ai_hub.repo_plan import host_adapters

    task_id = "task-shadow-replay"
    task = store.create(
        GoalContract(goal="PRIVATE GOAL"),
        ScopeContext(repository_id="b" * 64, branch="main", task_id=task_id),
        task_id=task_id,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent",
                     idempotency_key="activate-shadow-replay")
    store.checkpoint(task_id, TaskCheckpoint(phase="initialize"), actor="agent",
                     idempotency_key="initialize-checkpoint")
    first = TaskCheckpoint(phase="first")
    def fail_shadow(*_args, **_kwargs):
        raise RuntimeError("shadow sink failed")
    with monkeypatch.context() as patch:
        patch.setattr(host_adapters, "record_agent_task_checkpoint_shadow", fail_shadow)
        store.checkpoint(task_id, first, actor="agent", idempotency_key="first-checkpoint")
    store.checkpoint(task_id, TaskCheckpoint(phase="second"), actor="agent",
                     idempotency_key="second-checkpoint")
    def shadows():
        return tuple(event for event in store.state_store.events(f"task:{task_id}")
                     if event.kind == "host.shadow.observation.v3")
    before = shadows()
    assert len(before) == 2
    store.checkpoint(task_id, first, actor="agent", idempotency_key="first-checkpoint")
    assert shadows() == before
    assert store.get(task_id).checkpoint.phase == "second"
    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.checkpoint(task_id, TaskCheckpoint(phase="different"), actor="agent",
                         idempotency_key="first-checkpoint")
    assert shadows() == before


def test_checkpoint_shadow_failure_does_not_change_task_result(store: TaskStore, monkeypatch):
    repository_id = "b" * 64
    task_id = "task-shadow-failure"
    task = store.create(
        GoalContract(goal="PRIVATE GOAL"),
        ScopeContext(repository_id=repository_id, branch="main", task_id=task_id),
        task_id=task_id,
    )
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent",
        idempotency_key="activate-shadow-failure-task",
    )

    from local_ai_hub.repo_plan import host_adapters

    def fail_shadow(*_args, **_kwargs):
        raise RuntimeError("shadow sink failed")

    monkeypatch.setattr(host_adapters, "record_agent_task_checkpoint_shadow", fail_shadow)
    checkpoint = TaskCheckpoint(phase="private", blockers=("PRIVATE BLOCKER",))
    updated = store.checkpoint(
        task.task_id,
        checkpoint,
        actor="agent",
        idempotency_key="checkpoint-shadow-failure",
    )

    expected_checkpoint = TaskCheckpoint(
        phase=checkpoint.phase,
        blockers=checkpoint.blockers,
        state_data={**checkpoint.state_data, "contract_revision": 1},
    )
    assert replace(updated.checkpoint, state_data={
        key: value for key, value in updated.checkpoint.state_data.items()
        if key != "_verified_execution_progress"
    }) == expected_checkpoint
    persisted = store.get(task.task_id).checkpoint
    assert replace(persisted, state_data={
        key: value for key, value in persisted.state_data.items()
        if key != "_verified_execution_progress"
    }) == expected_checkpoint


def test_blocked_task_checkpoint_shadow_uses_blocked_status_reason(store: TaskStore):
    repository_id = "c" * 64
    task_id = "task-shadow-blocked"
    task = store.create(
        GoalContract(goal="PRIVATE GOAL"),
        ScopeContext(repository_id=repository_id, branch="main", task_id=task_id),
        task_id=task_id,
    )
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent",
        idempotency_key="activate-shadow-blocked-task",
    )
    store.transition(
        task.task_id,
        TaskStatus.BLOCKED,
        reason="PRIVATE BLOCKER REASON",
        actor="agent",
        idempotency_key="block-shadow-task",
    )

    store.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="PRIVATE PHASE"),
        actor="agent",
        idempotency_key="checkpoint-blocked-shadow-task",
    )

    events = tuple(
        event for event in store.state_store.events(f"task:{task_id}")
        if event.kind == "host.shadow.observation.v3"
    )
    assert len(events) == 1
    assert events[0].payload["proposal"] == {
        "action": "recommend_pause",
        "reason_code": "task_status_blocked",
        "status": "proposed",
    }
    serialized = json.dumps(events[0].payload)
    assert "PRIVATE GOAL" not in serialized
    assert "PRIVATE BLOCKER REASON" not in serialized
    assert "PRIVATE PHASE" not in serialized


@pytest.fixture
def store(tmp_path: Path) -> TaskStore:
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")

    class FixtureTaskStore(TaskStore):
        def create(self, contract: GoalContract, context: ScopeContext, **kwargs: Any) -> TaskState:
            criteria = contract.acceptance_criteria or ("test obligation",)
            units = {criterion: {"evidence_type": "source_review"} for criterion in criteria}
            if contract.acceptance_criteria != criteria or "verified_execution" not in contract.slo_profile:
                contract = replace(contract, acceptance_criteria=criteria, slo_profile={
                    **contract.slo_profile, "verified_execution": {"version": 1, "units": units},
                })
            return super().create(contract, context, **kwargs)

    return FixtureTaskStore(state_store)


def task_context() -> ScopeContext:
    return ScopeContext(repository_id="repo-1", branch="main", task_id="task-1")


@pytest.fixture
def task_repository(tmp_path: Path) -> tuple[Path, str]:
    from tests.agent_fixture_support import bootstrap_project

    root = tmp_path / "repo"
    return root, bootstrap_project(root)


def contract_with_criteria(*criteria: str) -> GoalContract:
    criteria = criteria or ("test obligation",)
    return GoalContract(
        goal="Implement feature",
        acceptance_criteria=tuple(criteria),
        scope=AgentScope.TASK,
        slo_profile={"verified_execution": {"version": 1, "units": {
            criterion: {"evidence_type": "source_review"} for criterion in criteria
        }}},
    )


def test_task_checkpoint_waits_for_short_external_writer_lock(store: TaskStore, monkeypatch):
    task_id = "task-write-lock-budget"
    task = store.create(
        GoalContract(goal="Exercise task write lock budget"),
        ScopeContext(task_id=task_id),
        task_id=task_id,
    )
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent",
        idempotency_key="activate-before-checkpoint-lock",
    )
    checkpoint = TaskCheckpoint(
        phase="lock-window",
        next_action="resume after writer lock release",
        blockers=(),
        evidence_ids=(),
        state_data={},
    )
    write_started = threading.Event()
    results: list[TaskState] = []
    errors: list[BaseException] = []
    original_write_transaction = agent_tasks_module.write_transaction

    @contextmanager
    def observe_task_update(connection, **kwargs):
        if kwargs.get("rollback_label") == "Agent task update":
            write_started.set()
        with original_write_transaction(connection, **kwargs) as active:
            yield active

    monkeypatch.setattr(agent_tasks_module, "write_transaction", observe_task_update)
    blocker = connect_sqlite(
        store.state_store.db_path,
        timeout_seconds=0.1,
        isolation_level=None,
    )
    runner = None
    try:
        blocker.execute("BEGIN IMMEDIATE")

        def transition_task():
            try:
                results.append(
                    store.checkpoint(
                        task.task_id,
                        checkpoint,
                        actor="agent",
                        idempotency_key="checkpoint-after-short-lock",
                    )
                )
            except BaseException as exc:
                errors.append(exc)

        runner = threading.Thread(target=transition_task, daemon=True)
        runner.start()
        assert write_started.wait(2)
        time.sleep(0.9)
        assert runner.is_alive(), "task write abandoned a lock released within its transaction budget"

        blocker.execute("COMMIT")
        runner.join(3)

        assert not runner.is_alive()
        assert errors == []
        assert results[0].checkpoint.phase == checkpoint.phase
    finally:
        if blocker.in_transaction:
            blocker.execute("ROLLBACK")
        blocker.close()
        if runner is not None:
            runner.join(3)


def test_task_checkpoint_allows_a_slow_bounded_sqlite_commit(store: TaskStore, monkeypatch):
    task = store.create(
        GoalContract(goal="Exercise bounded task checkpoint commit"),
        ScopeContext(task_id="task-slow-commit"),
        task_id="task-slow-commit",
    )
    original_refresh = store._refresh_task_search_index

    def slow_refresh(connection, task_id):
        time.sleep(2.1)
        return original_refresh(connection, task_id)

    monkeypatch.setattr(store, "_refresh_task_search_index", slow_refresh)
    checkpoint = TaskCheckpoint(
        phase="slow-commit",
        next_action="continue after bounded write",
        blockers=(),
        evidence_ids=(),
        state_data={},
    )

    updated = store.checkpoint(
        task.task_id,
        checkpoint,
        actor="agent",
        idempotency_key="checkpoint-after-slow-write",
    )

    assert updated.checkpoint.phase == "slow-commit"


def test_completion_gate_reports_typed_laya_outcome_without_changing_result(
    store: TaskStore, tmp_path: Path,
):
    repo_root, revision = make_trusted_repository(tmp_path)
    task_id = "laya-completion-observer"
    task = store.create(
        contract_with_criteria("criterion"),
        ScopeContext(repository_id=str(repo_root), task_id=task_id),
        task_id=task_id,
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.verification_store = VerificationStore(store.state_store, task_store=store)
    store.verification_store.completion = lambda *_args, **_kwargs: {"complete": True}
    observed = []
    store.set_laya_completion_observer(lambda **event: observed.append(event))

    store._verify_completion(task, current_revision=revision)

    assert len(observed) == 1
    event = observed[0]
    assert Path(event["root"]) == repo_root
    assert event["operation"]["task_id"] == task_id
    assert event["operation"]["session_id"] == ""
    outcome = event["operation"]["outcome"]
    assert outcome["status"] == "passed"
    assert outcome["reason_code"] == "completion_gate_passed"
    assert outcome["repository_revision"] == revision
    assert outcome["mutation_generation"] == 0
    assert isinstance(outcome["duration_ms"], float) and outcome["duration_ms"] >= 0


def test_completion_gate_observer_failure_does_not_change_authoritative_result(
    store: TaskStore, tmp_path: Path,
):
    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        contract_with_criteria("criterion"),
        ScopeContext(repository_id=str(repo_root), task_id="laya-completion-observer-failure"),
        task_id="laya-completion-observer-failure",
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.verification_store = VerificationStore(store.state_store, task_store=store)
    store.verification_store.completion = lambda *_args, **_kwargs: {"complete": True}

    def fail_observer(**_event):
        raise RuntimeError("observer unavailable")

    store.set_laya_completion_observer(fail_observer)

    result = store._verify_completion(task, current_revision=revision)
    assert result == {"complete": True}


def test_capture_enrichment_rechecks_selective_wire_budget_before_checkpoint_commit(store, task_repository, monkeypatch):
    root, project_id = task_repository
    task_id = "preflight-capture"
    captured = root / "large-source.txt"
    captured.write_text("source detail " * 5000, encoding="utf-8")
    memory = {
        "schema_version": 2, "context": {"root": str(root), "coordination_id": project_id, "task_id": task_id, "session_id": None, "clone_id": None, "worktree_id": None, "branch": ""}, "instruction": "Use memory carefully",
        "items": [{"id": "mem-1", "content": "fact", "origin": "memory_store"}],
        "warnings": [], "estimated_tokens": 10,
    }
    monkeypatch.setattr(store, "_task_memory_context", lambda *_args, **_kwargs: memory)
    monkeypatch.setattr(store, "_validate_memory_audit", lambda _task, **_kwargs: None)
    task = store.create(
        contract_with_criteria(), ScopeContext(repository_id=project_id), task_id=task_id, repo_root=str(root),
    )
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]

    measured_values = []

    def measure(value, requested):
        measured_values.append(task_memory_projection(value))
        return 64 if len(measured_values) == 1 else 129

    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", measure)
    commits = []
    monkeypatch.setattr(store, "_commit_update", lambda *args, **kwargs: commits.append(args))

    with pytest.raises(agent_tasks_module.CheckpointResponseBudgetError) as error:
        store.checkpoint(
            task.task_id,
            TaskCheckpoint(phase="edit", affected_paths=(str(captured),),
                           state_data={"memory_audit": {"not_used_reason": "not relevant"}}),
            response_budget_tokens=128,
            capture_files=True,
        )

    assert len(measured_values) == 2
    assert error.value.requested_tokens == 128
    assert error.value.required_tokens == 129
    for projected in measured_values:
        assert projected["task"]["checkpoint"]["state_data"]["memory_context"] == memory
        assert "file_snapshots" not in projected["task"]["checkpoint"]["state_data"]
    assert commits == []
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


def test_budget_watchdog_preflights_failed_state_with_preserved_checkpoint(store, monkeypatch):
    memory = {
        "schema_version": 2, "context": {"root": "C:\\repo", "coordination_id": "repo-1", "task_id": "task-1", "session_id": None, "clone_id": None, "worktree_id": None, "branch": "main"}, "instruction": "Use memory carefully",
        "items": [], "warnings": [], "estimated_tokens": 1,
    }
    old_checkpoint = TaskCheckpoint(
        phase="old-phase", next_action="old action " * 100,
        state_data={"memory_context": memory, "old_checkpoint_data": "preserve me"},
    )
    task = store.create(contract_with_criteria(), task_context(), task_id="preflight-watchdog")
    current = replace(task, status=TaskStatus.ACTIVE, checkpoint=old_checkpoint)
    monkeypatch.setattr(store, "get", lambda task_id: current)
    monkeypatch.setattr(store, "_validate_memory_audit", lambda _task, **_kwargs: None)
    store.policy_engine = SimpleNamespace(
        get_budget=lambda _task_id: SimpleNamespace(
            is_exhausted=lambda: True, used_tokens=1, max_tokens=1,
            used_compute_seconds=1.0, max_compute_seconds=1.0,
        )
    )

    measured = []

    def measure(projected, requested):
        measured.append(task_memory_projection(projected))
        return 129 if projected["task"]["status"] == "failed" else 64

    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", measure)
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]
    commits = []
    monkeypatch.setattr(store, "_commit_update", lambda *args, **kwargs: commits.append(args))

    with pytest.raises(agent_tasks_module.CheckpointResponseBudgetError):
        store.checkpoint(
            task.task_id,
            TaskCheckpoint(phase="new-phase", state_data={"memory_audit": {"not_used_reason": "not relevant"}}),
            response_budget_tokens=128,
        )

    assert len(measured) == 2
    assert measured[0]["task"]["checkpoint"]["phase"] == "new-phase"
    assert measured[1]["task"]["status"] == "failed"
    assert measured[1]["task"]["owner"] == "watchdog"
    assert measured[1]["task"]["checkpoint"]["phase"] == "old-phase"
    assert measured[1]["task"]["checkpoint"]["state_data"]["memory_context"] == memory
    assert "next_action" not in measured[1]["task"]["checkpoint"]
    assert commits == []
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


def make_trusted_repository(parent: Path) -> tuple[Path, str]:
    root = parent / "repo"
    root.mkdir()
    (root / "test_smoke.py").write_text(
        "def test_smoke():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    (root / ".local-ai.toml").write_text(
        f"[commands.test]\nargv = {json.dumps([sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider', 'test_smoke.py'])}\n",
        encoding="utf-8",
    )
    project_dir = root / ".local-ai-hub"
    project_dir.mkdir()
    (project_dir / ".gitignore").write_text("local/\n", encoding="utf-8")
    (project_dir / "project.json").write_text(
        '{"schema_version":1,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared"}\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "T08 test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t08-test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "add", ".local-ai.toml", ".local-ai-hub", "test_smoke.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "test project config"], cwd=root, check=True)
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, text=True, capture_output=True
    ).stdout.strip()
    return root, revision


def bootstrap_shared_task_project(root: Path) -> None:
    project = root / ".local-ai-hub"
    project.mkdir(parents=True, exist_ok=True)
    (project / ".gitignore").write_text("local/\n", encoding="utf-8")
    (project / "project.json").write_text(
        '{"schema_version":1,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared"}\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "enroll"],
                   check=True, capture_output=True)


def record_command_test_receipt(
    store: TaskStore,
    task: TaskState,
    *,
    criterion: str = "tests: test_smoke.py",
) -> tuple[ArtifactStore, CommandBroker, str]:
    artifacts = ArtifactStore(store.state_store.db_path.parent / "artifacts")
    verifier = VerificationStore(store.state_store, task_store=store, artifact_store=artifacts)
    broker = CommandBroker(
        {"server": {"state_dir": str(store.state_store.db_path.parent / "command-broker")}, "commands": {"enabled": True}},
        artifacts=artifacts,
    )
    broker.set_task_store(store)
    broker.set_verification_store(verifier)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    root = task.context.repository_id
    from local_ai_hub.project_config import resolve_project_context

    project = resolve_project_context(root, str(store.state_store.db_path.parent / "command-broker"))
    command = subprocess.list2cmdline(list(project.settings.commands["test"].argv))
    result = broker.run(
        command, root, task_id=task.task_id, criterion=criterion, timeout=30,
        force=True, bypass_cache=True,
    )
    assert result.get("success") is True, result
    receipt = result.get("verification_receipt")
    assert isinstance(receipt, dict) and receipt.get("command_id"), {
        key: result.get(key)
        for key in ("error", "exit_code", "success", "verification_error", "verification_receipt", "stderr", "stdout")
    }
    current = store.get(task.task_id)
    assert current is not None
    # The broker verifies the current workspace fingerprint, which is not the
    # Git commit ID used to bootstrap the fixture's initial task revision.
    store.checkpoint(task.task_id, replace(current.checkpoint, state_data={
        **current.checkpoint.state_data,
        "repository_revision": receipt["repository_revision"],
        "mutation_generation": receipt["mutation_generation"],
    }), actor=current.owner, idempotency_key=f"verified-revision-{receipt['command_id']}")
    return artifacts, broker, str(receipt["repository_revision"])


def prepare_project_rule_completion(
    store: TaskStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_revision: bool = True,
    with_receipt: bool = True,
) -> tuple[TaskState, str]:
    repo_root, revision = make_trusted_repository(tmp_path)
    contract = replace(
        contract_with_criteria("tests"),
        acceptance_criteria=("tests: test_smoke.py",),
        slo_profile={"verified_execution": {
            "version": 1,
            "units": {"tests: test_smoke.py": {"evidence_type": "test"}},
            "inventory": {
                "resources": ["test_smoke.py"],
                "checks": [{"name": "tests", "dimension": "test", "evidence_type": "test"}],
            },
        }},
    )
    task = store.create(
        contract,
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-1"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    state_data = {"mutation_generation": 0, "repository_revision": revision}
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data=state_data),
        actor="agent",
        idempotency_key="project-root",
    )
    current_revision = revision
    if with_receipt:
        _, _, current_revision = record_command_test_receipt(store, task)
    if not with_revision:
        store.checkpoint(
            task.task_id, TaskCheckpoint(state_data={"mutation_generation": 0}),
            actor="agent", idempotency_key="missing-trusted-revision",
        )
    from local_ai_hub.project_config import ProjectConfigError, ProjectSettings, resolve_project_context

    actual_config = resolve_project_context(str(repo_root), str(store.state_store.db_path.parent))
    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ProjectConfigError
    project_config.ProjectSettings = ProjectSettings
    project_settings = replace(
        actual_config.settings,
        verification_rules={"tests: test_smoke.py": ("test",)},
    )
    project_config.resolve_project_context = lambda root, state_dir: SimpleNamespace(
        root=actual_config.root,
        resolution=actual_config.resolution,
        config_digest=actual_config.config_digest,
        settings=project_settings,
    )
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)
    return task, current_revision


def test_goal_contract_requires_nonempty_goal():
    with pytest.raises(ValueError, match=r"requires a non-empty contract\.goal"):
        GoalContract(goal=" ")


def test_persisted_empty_goal_is_rejected_without_legacy_fallback(store: TaskStore):
    task = store.create(contract_with_criteria("tests"), task_context(), task_id="legacy-goal")
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        row = con.execute(
            "SELECT contract FROM agent_tasks_projection WHERE task_id=?",
            (task.task_id,),
        ).fetchone()
        data = json.loads(row[0])
        data["goal"] = ""
        con.execute(
            "UPDATE agent_tasks_projection SET contract=? WHERE task_id=?",
            (json.dumps(data), task.task_id),
        )
    finally:
        con.close()

    with pytest.raises(ValueError, match=r"requires a non-empty contract\.goal"):
        store.get(task.task_id)


def test_task_creation_and_retrieval(store: TaskStore):
    contract = contract_with_criteria("unit_tests")
    task = store.create(contract, task_context(), task_id="t-1")
    assert task.task_id == "t-1"
    assert task.status == TaskStatus.PLANNED
    fetched = store.get("t-1")
    assert fetched is not None
    assert fetched.task_id == "t-1"
    assert fetched.contract.goal == "Implement feature"


def test_same_task_session_create_is_idempotent_across_task_stores(store: TaskStore):
    task_id = "opencode-task-session"
    context = replace(task_context(), task_id=task_id, session_id="ses_open_code_1")
    contract = contract_with_criteria("same goal", "same criterion")
    idempotency_key = f"create-{task_id}"
    db_path = store.state_store.db_path
    writers = (
        TaskStore(AgentStateStore(db_path)),
        TaskStore(AgentStateStore(db_path)),
    )
    barrier = threading.Barrier(2)

    def create_one(writer: TaskStore):
        barrier.wait(timeout=5)
        return writer.create(
            contract,
            context,
            task_id=task_id,
            idempotency_key=idempotency_key,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(create_one, writers))

    assert [result.task_id for result in results] == [task_id, task_id]
    assert results[0] == results[1]
    events = store.state_store.events(f"task:{task_id}")
    assert [event.kind for event in events] == ["task.created"]




def test_task_create_idempotency_conflict_raises_typed_error(store: TaskStore):
    from local_ai_hub.agent_tasks import TaskIdempotencyConflictError
    c1 = contract_with_criteria("criterion 1")
    t1 = store.create(c1, task_context(), task_id="t-idemp-1", idempotency_key="key-idemp-1")
    assert t1.task_id == "t-idemp-1"

    c2 = contract_with_criteria("criterion 2")
    with pytest.raises(TaskIdempotencyConflictError, match="task create idempotency key conflicts"):
        store.create(c2, task_context(), task_id="t-idemp-1", idempotency_key="key-idemp-1")


def test_transition_idempotency_reuse_by_different_actor_is_rejected(store: TaskStore):
    task = store.create(contract_with_criteria(), task_context())
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="R",
        actor="agent-one",
        idempotency_key="shared-transition-key",
    )

    with pytest.raises(ValueError, match="^idempotency key was already used$"):
        store.transition(
            task.task_id,
            TaskStatus.VERIFYING,
            reason="start",
            actor="agent-two",
            idempotency_key="shared-transition-key",
        )
    persisted = store.get(task.task_id)
    assert persisted is not None and persisted.status is TaskStatus.ACTIVE
    assert len(store.state_store.events(f"task:{task.task_id}")) == 2


def test_checkpoint_file_capture_propagates_unexpected_path_errors(
    store: TaskStore, task_repository: tuple[Path, str], monkeypatch: pytest.MonkeyPatch,
):
    root, project_id = task_repository
    task = store.create(contract_with_criteria(), ScopeContext(repository_id=project_id), repo_root=str(root))
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]
    target_path = root / "changed.py"
    real_exists = type(target_path).exists

    def exists(path):
        if path == target_path:
            raise RuntimeError("unexpected path inspection failure")
        return real_exists(path)

    monkeypatch.setattr(type(target_path), "exists", exists)
    checkpoint = TaskCheckpoint(
        phase="verification",
        next_action="run checks",
        affected_paths=(target_path.name,),
    )

    with pytest.raises(RuntimeError, match="unexpected path inspection failure"):
        store.checkpoint(task.task_id, checkpoint, capture_files=True)
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


def test_same_status_transition_rejects_idempotency_key_owned_by_another_actor(store: TaskStore):
    task = store.create(contract_with_criteria(), task_context())
    active = store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="R",
        actor="agent-one",
        idempotency_key="shared-transition-key",
    )
    with pytest.raises(ValueError, match="^idempotency key was already used$"):
        store.transition(
            task.task_id,
            TaskStatus.ACTIVE,
            reason="R",
            actor="agent-two",
            idempotency_key="shared-transition-key",
        )

    same_actor_retry = store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="R",
        actor="agent-one",
        idempotency_key="shared-transition-key",
    )
    assert same_actor_retry == active

    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.transition(
            task.task_id,
            TaskStatus.ACTIVE,
            reason="changed reason",
            actor="agent-one",
            idempotency_key="shared-transition-key",
        )


def test_task_query_bounds_rows_scanned(store: TaskStore):
    store.create(contract_with_criteria("tests"), task_context(), task_id="scan-seed")
    con = connect_sqlite(store.state_store.db_path)
    try:
        rows = [
            (
                f"scan-{index:05d}",
                TaskStatus.PLANNED.value,
                "",
                "",
                "{" if index == 10_000 else "{}",
                "{}",
                "{}",
                "{}",
                0.0,
                0.0,
                0.0 if index == 10_000 else float(index + 1),
            )
            for index in range(10_001)
        ]
        con.executemany(
            """
            INSERT INTO agent_tasks_projection (
                task_id, status, owner, lease_id, contract, context, checkpoint, receipts,
                heartbeat_expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        con.commit()
    finally:
        con.close()

    assert store.list_tasks(query="absent-query", limit=1).tasks == ()


def test_task_query_scan_window_is_bounded_before_stale_filter(store: TaskStore):
    store.create(contract_with_criteria("tests"), task_context(), task_id="stale-scan-seed")
    con = connect_sqlite(store.state_store.db_path)
    try:
        rows = [
            (
                f"stale-scan-{index:05d}",
                TaskStatus.PLANNED.value,
                "",
                "",
                "{}",
                "{}",
                "{}",
                "{}",
                1.0,
                0.0,
                float(MAX_TASK_QUERY_SCAN_ROWS - index),
            )
            for index in range(MAX_TASK_QUERY_SCAN_ROWS)
        ]
        rows.append((
            "fresh-scan-match",
            TaskStatus.PLANNED.value,
            "",
            "",
            '{"goal":"needle after bounded stale window"}',
            "{}",
            "{}",
            "{}",
            0.0,
            0.0,
            0.0,
        ))
        con.executemany(
            """
            INSERT INTO agent_tasks_projection (
                task_id, status, owner, lease_id, contract, context, checkpoint, receipts,
                heartbeat_expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        con.commit()
    finally:
        con.close()

    tasks = store.list_tasks(query="needle", limit=1)

    assert tasks.tasks == ()
    assert tasks.query_truncated is True


def test_task_query_skips_stale_candidate_before_page_limit(store: TaskStore):
    stale = store.create(GoalContract(goal="page-needle stale"), task_context(), task_id="stale-page-match")
    fresh = store.create(GoalContract(goal="page-needle fresh"), task_context(), task_id="fresh-page-match")
    con = connect_sqlite(store.state_store.db_path)
    try:
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at=?, updated_at=? WHERE task_id=?",
            (1.0, 2.0, stale.task_id),
        )
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at=?, updated_at=? WHERE task_id=?",
            (0.0, 1.0, fresh.task_id),
        )
        con.commit()
    finally:
        con.close()

    tasks = store.list_tasks(query="page-needle", limit=1)

    assert [task.task_id for task in tasks.tasks] == ["fresh-page-match"]
    assert tasks.query_truncated is False


def test_vee_requires_trusted_revision_and_fresh_receipts(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-revision-gate"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="checkpoint-revision-is-not-authority",
    )
    store.set_verification_store(VerificationStore(store.state_store, task_store=store))

    with pytest.raises(CompletionGateError, match="trusted repository_revision"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="missing trusted revision", actor="agent",
            idempotency_key="missing-trusted-revision",
        )
    with pytest.raises(CompletionGateError, match="receipt"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="missing receipt", actor="agent",
            idempotency_key="missing-receipt", _trusted_current_revision=revision,
        )
    with pytest.raises(CompletionGateError, match="trusted repository_revision"):
        store.validate_completion(task.task_id)
    current = store.get(task.task_id)
    assert current is not None and current.status is TaskStatus.VERIFYING
    pending = replace(
        current,
        checkpoint=replace(
            current.checkpoint,
            state_data={**current.checkpoint.state_data, "_pending_fenced_work": {"work_id": "w1"}},
        ),
    )
    monkeypatch.setattr(store, "_task_for_mutation", lambda _task_id: pending)
    with pytest.raises(CompletionGateError, match="fenced work"):
        store.transition(
            task.task_id,
            TaskStatus.COMPLETED,
            reason="explicitly waive receipts",
            actor="agent",
            idempotency_key="waiver-still-fenced",
            _operator_waiver={"consent": True, "reason": "operator requested closure"},
            _trusted_current_revision=revision,
        )


def test_invalid_waiver_capability_and_missing_revision_stay_blocked(
    store: TaskStore, tmp_path: Path,
):
    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-invalid-waiver-capability"),
        repo_root=str(repo_root),
    )
    verifier = VerificationStore(store.state_store, task_store=store)

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=object(),
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert "completion_waiver_capability_invalid" in result.hard_blockers
    assert "trusted_repository_revision_unavailable" in result.hard_blockers
    assert result.receipts == ()
    assert verifier.receipt_history_page(task.task_id, offset=0, limit=1)["total"] == 0


def test_waiver_capability_snapshot_rejects_live_owner_change(
    store: TaskStore, tmp_path: Path,
):
    from local_ai_hub.agent_verification import _issue_completion_waiver_capability

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-owner-change-waiver"),
        repo_root=str(repo_root),
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=task.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )

    claimed = store.claim(task.task_id, "replacement-owner", actor=task.owner)
    assert claimed.owner == "replacement-owner"

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert "completion_waiver_capability_invalid" in result.hard_blockers
    assert "trusted_repository_revision_unavailable" in result.hard_blockers
    assert result.receipts == ()
    assert verifier.receipt_history_page(task.task_id, offset=0, limit=1)["total"] == 0


def test_revisionless_waiver_cannot_bypass_checkpoint_blockers(
    store: TaskStore, tmp_path: Path,
):
    from local_ai_hub.agent_verification import _issue_completion_waiver_capability

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-blocker-waiver"),
        repo_root=str(repo_root),
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="blocker-a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="blocker-v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(blockers=("unresolved checkpoint blocker",)),
        actor=task.owner,
        idempotency_key="set-waiver-blocker",
    )
    current = store.get(task.task_id)
    assert current is not None and current.checkpoint.blockers == ("unresolved checkpoint blocker",)
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=current.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )
    verifier = VerificationStore(store.state_store, task_store=store)

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert "checkpoint_blockers" in result.hard_blockers
    assert result.receipts == ()
    assert verifier.receipt_history_page(task.task_id, offset=0, limit=1)["total"] == 0


def test_revisionless_waiver_preserves_receipt_without_satisfying_criterion(
    store: TaskStore, tmp_path: Path,
):
    from local_ai_hub.agent_verification import _issue_completion_waiver_capability

    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-revisionless-receipt-waiver"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor=task.owner, idempotency_key="receipt-a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor=task.owner, idempotency_key="receipt-v")
    artifact_store, broker, _receipt_revision = record_command_test_receipt(
        store, task, criterion="tests",
    )
    verifier = VerificationStore(store.state_store, task_store=store, artifact_store=artifact_store)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    receipt_page_before = verifier.receipt_history_page(task.task_id, offset=0, limit=10)
    assert receipt_page_before["total"] == 1
    current = store.get(task.task_id)
    assert current is not None
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=current.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )
    receipt_page_after = verifier.receipt_history_page(task.task_id, offset=0, limit=10)

    assert result.complete is False
    assert result.waiver_state == "waived"
    assert "tests" in result.unverified_criteria
    assert "tests" not in result.satisfied_criteria
    assert result.hard_blockers == ()
    assert receipt_page_after == receipt_page_before


def test_revisionless_waiver_keeps_wrong_owner_receipt_blocked(
    store: TaskStore, tmp_path: Path,
):
    from local_ai_hub.agent_verification import (
        VerificationReceipt,
        _issue_completion_waiver_capability,
    )

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-wrong-owner-waiver"),
        repo_root=str(repo_root),
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    verifier.record(VerificationReceipt(
        receipt_id="receipt-from-other-owner",
        task_id=task.task_id,
        criterion="tests",
        owner="different-owner",
        evidence_id="forged-evidence",
        evidence_type="test",
        observed_at=time.time(),
    ))
    current = store.get(task.task_id)
    assert current is not None
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=current.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert "tests:receipt_owner_mismatch" in result.hard_blockers
    assert "tests" not in result.satisfied_criteria
    assert "tests" not in result.unverified_criteria


def test_revisionless_waiver_keeps_failed_receipt_blocked(
    store: TaskStore, tmp_path: Path,
):
    from local_ai_hub.agent_verification import (
        VerificationReceipt,
        _issue_completion_waiver_capability,
    )

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-failed-receipt-waiver"),
        repo_root=str(repo_root),
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    verifier.record(VerificationReceipt(
        receipt_id="failed-receipt-from-current-owner",
        task_id=task.task_id,
        criterion="tests",
        owner=task.owner,
        evidence_type="test",
        observed_at=time.time(),
        passed=False,
    ))
    current = store.get(task.task_id)
    assert current is not None
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=current.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert "tests:receipt_failed" in result.hard_blockers
    assert "tests" not in result.satisfied_criteria
    assert "tests" not in result.unverified_criteria


@pytest.mark.parametrize(
    ("guard", "blocker"),
    [
        ("knowledge_guard", "knowledge_guard_revision_unavailable"),
        ("require_independent_critic", "critic_review_blocked"),
    ],
)
def test_revisionless_waiver_keeps_revision_bound_execution_gates(
    store: TaskStore, tmp_path: Path, guard: str, blocker: str,
):
    from local_ai_hub.agent_verification import _issue_completion_waiver_capability

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests": {"evidence_type": "test"}},
                guard: True,
            }},
        ),
        ScopeContext(repository_id=str(repo_root), task_id=f"vee-revisionless-{guard}"),
        repo_root=str(repo_root),
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=task.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert blocker in result.hard_blockers


def test_revisionless_waiver_rejects_mutated_generation(
    store: TaskStore, tmp_path: Path,
):
    from local_ai_hub.agent_verification import _issue_completion_waiver_capability

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-waiver-generation-change"),
        repo_root=str(repo_root),
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    capability = _issue_completion_waiver_capability(
        store,
        task.task_id,
        owner=task.owner,
        repository_root=repo_root,
        repository_revision="",
        reason="explicitly waive unverified receipts",
    )
    store.advance_mutation_generation(task.task_id, actor=task.owner)

    result = verifier.completion(
        task.task_id, current_revision="", _waiver_capability=capability,
    )

    assert result.complete is False
    assert result.waiver_state == "blocked"
    assert "completion_waiver_capability_invalid" in result.hard_blockers


def test_project_wrapper_completes_ordinary_task_without_receipts(tmp_path: Path):
    from local_ai_hub.verification_rules import complete_task_with_project_rules

    store = TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite3"))
    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        GoalContract(goal="ordinary project task", acceptance_criteria=("work recorded",)),
        ScopeContext(repository_id=str(repo_root), task_id="ordinary-project-task"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    verifier = VerificationStore(store.state_store, task_store=store)

    completed = complete_task_with_project_rules(
        store,
        verifier,
        task.task_id,
        root=repo_root,
        state_dir=store.state_store.db_path.parent,
        current_revision=revision,
        actor=task.owner,
        idempotency_key="ordinary-project-complete",
    )

    assert completed.status is TaskStatus.COMPLETED
    assert completed.verification_receipts == {}


def test_completed_succeeds_when_verified(
    store: TaskStore, tmp_path: Path,
):
    repo_root, revision = make_trusted_repository(tmp_path)
    contract = replace(
        contract_with_criteria("tests"),
        slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
    )
    task = store.create(
        contract,
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-1"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    # Completion requires durable verification evidence, not projection-only receipt IDs.
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    artifact_store, broker, trusted_revision = record_command_test_receipt(store, task, criterion="tests")

    class CurrentVerifierAdapter(VerificationStore):
        def __init__(self):
            super().__init__(store.state_store, task_store=store, artifact_store=artifact_store)
            self.set_command_execution_record_lookup(broker.get_command_execution_record)

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            **kwargs,
        ):
            assert verification_rules == {}
            assert configured_criteria == ("test",)
            return super().completion(
                task_id, current_revision=current_revision,
                current_mutation_generation=current_mutation_generation,
                verification_rules=verification_rules, configured_criteria=configured_criteria,
                configured_commands=configured_commands, project_config_digest=project_config_digest,
                configured_environment_sha256=configured_environment_sha256, project_root=project_root,
                **kwargs,
            )

    store.set_verification_store(CurrentVerifierAdapter())
    completed = store.transition(
        task.task_id, TaskStatus.COMPLETED, reason="all passed", actor="agent",
        idempotency_key="c", _trusted_current_revision=trusted_revision,
    )
    assert completed.status == TaskStatus.COMPLETED


def test_vee_completion_rejects_verification_store_on_different_database(
    store: TaskStore, tmp_path: Path,
):
    import sqlite3

    repo_root, _revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {
                "version": 1, "units": {"tests": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="vee-db-binding"),
        repo_root=str(repo_root),
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": _revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    artifact_store, broker, trusted_revision = record_command_test_receipt(store, task, criterion="tests")

    verification_db = tmp_path / "separate-verification.sqlite3"
    with closing(sqlite3.connect(store.state_store.db_path)) as source_db:
        with closing(sqlite3.connect(verification_db)) as copied_db:
            source_db.backup(copied_db)
    verification_state_store = AgentStateStore(verification_db)
    with closing(connect_sqlite(verification_db)) as con:
        receipt_count = con.execute(
            "SELECT COUNT(*) FROM agent_verification_receipts WHERE task_id = ?",
            (task.task_id,),
        ).fetchone()[0]
    assert receipt_count > 0

    verifier = VerificationStore(
        verification_state_store, task_store=store, artifact_store=artifact_store,
    )
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    assert verifier.state_store.db_path.resolve() != store.state_store.db_path.resolve()
    store.set_verification_store(verifier)

    with pytest.raises(CompletionGateError, match="verification database does not match task database"):
        store.transition(
            task.task_id,
            TaskStatus.COMPLETED,
            reason="reject mismatched verification database",
            actor="agent",
            idempotency_key="mismatched-verification-database",
            _trusted_current_revision=trusted_revision,
        )

    current = store.get(task.task_id)
    assert current is not None and current.status is TaskStatus.VERIFYING


@pytest.mark.parametrize("update_task", (False, True))
def test_completion_rejects_receipt_inserted_after_evaluation_before_cas(
    store: TaskStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    update_task: bool,
) -> None:
    from local_ai_hub.agent_tasks import ConcurrentTaskUpdateError

    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="receipt-race-task"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    artifact_store, broker, trusted_revision = record_command_test_receipt(
        store, task, criterion="tests",
    )

    class CurrentVerifierAdapter(VerificationStore):
        def __init__(self) -> None:
            super().__init__(store.state_store, task_store=store, artifact_store=artifact_store)
            self.set_command_execution_record_lookup(broker.get_command_execution_record)

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            **kwargs,
        ):
            assert verification_rules == {}
            assert configured_criteria == ("test",)
            return super().completion(
                task_id, current_revision=current_revision,
                current_mutation_generation=current_mutation_generation,
                verification_rules=verification_rules, configured_criteria=configured_criteria,
                configured_commands=configured_commands, project_config_digest=project_config_digest,
                configured_environment_sha256=configured_environment_sha256, project_root=project_root,
                **kwargs,
            )

    store.set_verification_store(CurrentVerifierAdapter())
    verifier = store.verification_store
    assert isinstance(verifier, VerificationStore)

    original_verify_completion = store._verify_completion

    def evaluate_then_insert_failed_receipt(
        candidate: TaskState,
        *,
        current_revision: str = "",
        _operator_waiver: dict[str, Any] | None = None,
    ) -> Any:
        result = original_verify_completion(
            candidate,
            current_revision=current_revision,
            _operator_waiver=_operator_waiver,
        )
        verifier.record(
            VerificationReceipt(
                receipt_id=f"late-failure-{update_task}",
                task_id=task.task_id,
                criterion=task.contract.acceptance_criteria[0],
                owner=task.owner,
                repository_revision=trusted_revision,
                mutation_generation=0,
                evidence_type="test",
                observed_at=time.time(),
                passed=False,
            ),
            update_task=update_task,
        )
        return result

    monkeypatch.setattr(store, "_verify_completion", evaluate_then_insert_failed_receipt)

    with pytest.raises(
        ConcurrentTaskUpdateError,
        match="verification receipts changed during transition; reload and retry",
    ):
        store.transition(
            task.task_id,
            TaskStatus.COMPLETED,
            reason="receipt changed after completion evaluation",
            actor=task.owner,
            idempotency_key=f"late-receipt-completion-{update_task}",
            _trusted_current_revision=trusted_revision,
        )

    current = store.get(task.task_id)
    assert current is not None
    assert current.status is TaskStatus.VERIFYING


def test_completion_rejects_repository_scope_change_after_evaluation_before_commit(
    store: TaskStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from local_ai_hub.agent_tasks import ConcurrentTaskUpdateError

    repo_root, _initial_revision = make_trusted_repository(tmp_path)
    project_ignore = repo_root / ".local-ai-hub" / ".gitignore"
    project_ignore.write_text("local/\nagent-os/\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo_root), "add", "--", ".local-ai-hub/.gitignore"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "git", "-C", str(repo_root), "-c", "user.name=T08 test", "-c",
            "user.email=t08-test@example.invalid", "commit", "--quiet", "-m",
            "ignore local Agent OS projection",
        ],
        check=True,
        capture_output=True,
    )
    revision = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()
    smoke_test = repo_root / "test_smoke.py"
    smoke_test.write_text(
        smoke_test.read_text(encoding="utf-8") + "\n# scoped baseline change\n",
        encoding="utf-8",
    )
    criterion = "tests: test_smoke.py"
    contract = replace(
        contract_with_criteria(criterion),
        slo_profile={"verified_execution": {
            "version": 1,
            "units": {criterion: {"evidence_type": "test"}},
            "inventory": {
                "scope": "changes",
                "base_revision": revision,
                "resources": ["test_smoke.py"],
                "checks": [{"name": "tests", "dimension": "test", "evidence_type": "test"}],
            },
        }},
    )
    task = store.create(
        contract,
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="scope-race-task"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(
        task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a",
    )
    store.transition(
        task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v",
    )
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    artifact_store, broker, trusted_revision = record_command_test_receipt(
        store, task, criterion=criterion,
    )

    class CurrentVerifierAdapter(VerificationStore):
        def __init__(self) -> None:
            super().__init__(store.state_store, task_store=store, artifact_store=artifact_store)
            self.set_command_execution_record_lookup(broker.get_command_execution_record)

        def completion(
            self,
            task_id,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            **kwargs,
        ):
            assert verification_rules == {}
            assert configured_criteria == ("test",)
            return super().completion(
                task_id, current_revision=current_revision,
                current_mutation_generation=current_mutation_generation,
                verification_rules=verification_rules, configured_criteria=configured_criteria,
                configured_commands=configured_commands, project_config_digest=project_config_digest,
                configured_environment_sha256=configured_environment_sha256, project_root=project_root,
                **kwargs,
            )

    store.set_verification_store(CurrentVerifierAdapter())
    original_verify_completion = store._verify_completion
    scope_change_injected = False

    def evaluate_then_add_source(candidate: TaskState, **kwargs: Any) -> Any:
        nonlocal scope_change_injected
        result = original_verify_completion(candidate, **kwargs)
        assert result.complete is True
        assert result.execution["scope_check"]["complete"] is True
        (repo_root / "new_scope_source.py").write_text("SCOPE_MARKER = True\n", encoding="utf-8")
        scope_change_injected = True
        return result

    monkeypatch.setattr(store, "_verify_completion", evaluate_then_add_source)

    with pytest.raises(
        (ConcurrentTaskUpdateError, CompletionGateError),
        match="repository inventory scope changed or is unavailable",
    ):
        store.transition(
            task.task_id,
            TaskStatus.COMPLETED,
            reason="repository scope changed after completion evaluation",
            actor=task.owner,
            idempotency_key="scope-change-after-evaluation",
            _trusted_current_revision=trusted_revision,
        )

    assert scope_change_injected, "completion failed before scope drift was injected"
    current = store.get(task.task_id)
    assert current is not None
    assert current.status is TaskStatus.VERIFYING


def test_vee_receipt_is_stale_after_revision_and_project_command_change(
    store: TaskStore, tmp_path: Path
):
    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=str(repo_root), task_id="vee-stale-command"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    artifact_store, broker, trusted_revision = record_command_test_receipt(store, task, criterion="tests")
    verifier = VerificationStore(store.state_store, task_store=store, artifact_store=artifact_store)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    store.set_verification_store(verifier)

    config_path = repo_root / ".local-ai.toml"
    original_config = config_path.read_text(encoding="utf-8")
    changed_config = original_config.replace('"-q"', '"-vv"')
    assert changed_config != original_config
    config_path.write_text(changed_config, encoding="utf-8")

    with pytest.raises(CompletionGateError, match="receipt"):
        store.transition(
            task.task_id,
            TaskStatus.COMPLETED,
            reason="stale after project command change",
            actor="agent",
            idempotency_key="stale-command-revision",
            _trusted_current_revision=f"{trusted_revision}-after-input-change",
        )
    assert store.get(task.task_id).status is TaskStatus.VERIFYING


def test_project_rule_completion_rejects_inventory_receipt_without_alias_proof(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            acceptance_criteria=("tests: test_smoke.py",),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests: test_smoke.py": {"evidence_type": "test"}},
                "inventory": {
                    "resources": ["test_smoke.py"],
                    "checks": [{"name": "tests", "dimension": "test", "evidence_type": "test"}],
                },
            }},
        ),
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="revalidate-complete"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    artifacts, broker, trusted_revision = record_command_test_receipt(store, task)
    from local_ai_hub.project_config import ProjectConfigError, ProjectSettings, resolve_project_context

    actual_config = resolve_project_context(str(repo_root), str(store.state_store.db_path.parent))
    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ProjectConfigError
    project_config.ProjectSettings = ProjectSettings
    project_settings = replace(
        actual_config.settings,
        verification_rules={"tests: test_smoke.py": ("test",)},
    )
    project_config.resolve_project_context = lambda root, state_dir: SimpleNamespace(
        root=actual_config.root,
        resolution=actual_config.resolution,
        config_digest=actual_config.config_digest,
        settings=project_settings,
    )
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)

    verifier = VerificationStore(store.state_store, task_store=store, artifact_store=artifacts)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    store.set_verification_store(verifier)
    with pytest.raises(CompletionGateError, match="criterion 'test' receipt"):
        store.complete(
            task.task_id, actor="release-agent", idempotency_key="complete",
            _trusted_current_revision=trusted_revision,
        )

    current = store.get(task.task_id)
    assert current is not None and current.status is TaskStatus.VERIFYING




def test_repeated_complete_revalidates_completed_task_with_trusted_project_evaluator(
    store: TaskStore, tmp_path: Path,
):
    repo_root, revision = make_trusted_repository(tmp_path)
    task = store.create(
        replace(contract_with_criteria("tests"), slo_profile={"verified_execution": {
            "version": 1, "units": {"tests": {"evidence_type": "test"}},
        }}),
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="revalidate-complete"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    artifact_store, broker, trusted_revision = record_command_test_receipt(store, task, criterion="tests")

    class ChangingVerifier(VerificationStore):
        def __init__(self):
            super().__init__(store.state_store, task_store=store, artifact_store=artifact_store)
            self.set_command_execution_record_lookup(broker.get_command_execution_record)
            self.calls = 0

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            obligation_offset=0,
            obligation_limit=12,
            _waiver_capability=None,
        ):
            self.calls += 1
            assert task_id == task.task_id
            assert current_revision
            assert verification_rules == {}
            assert configured_criteria == ("test",)
            assert "test" in configured_commands
            assert project_root == repo_root
            if self.calls <= 3:
                result = super().completion(
                    task_id,
                    now=now,
                    current_revision=current_revision,
                    current_mutation_generation=current_mutation_generation,
                    verification_rules=verification_rules,
                    configured_criteria=configured_criteria,
                    configured_commands=configured_commands,
                    project_config_digest=project_config_digest,
                    configured_environment_sha256=configured_environment_sha256,
                    project_root=project_root,
                    obligation_offset=obligation_offset,
                    obligation_limit=obligation_limit,
                    _waiver_capability=_waiver_capability,
                )
                assert result.complete is True, result
                return result
            return CompletionResult(task_id, False, (), ("tests",), (), ())

    verifier = ChangingVerifier()
    store.set_verification_store(verifier)
    completed = store.complete(
        task.task_id, actor="release-agent", idempotency_key="complete",
        _trusted_current_revision=trusted_revision,
    )
    assert completed.status is TaskStatus.COMPLETED
    events_before_retry = store.state_store.events(f"task:{task.task_id}")

    with pytest.raises(CompletionGateError, match="tests"):
        store.complete(
            task.task_id, actor="release-agent", idempotency_key="complete",
            _trusted_current_revision=trusted_revision,
        )

    current = store.get(task.task_id)
    assert current is not None and current.status is TaskStatus.COMPLETED
    assert verifier.calls == 4
    assert store.state_store.events(f"task:{task.task_id}") == events_before_retry


def test_historical_transition_idempotency_reuse_by_different_actor_is_rejected(store: TaskStore):
    task = store.create(contract_with_criteria(), task_context())
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent-one",
        idempotency_key="shared-transition-key",
    )

    with pytest.raises(ValueError, match="^idempotency key was already used$"):
        store.transition(
            task.task_id,
            TaskStatus.VERIFYING,
            reason="start",
            actor="agent-two",
            idempotency_key="shared-transition-key",
        )

    persisted = store.get(task.task_id)
    assert persisted is not None and persisted.status is TaskStatus.ACTIVE
    assert len(store.state_store.events(f"task:{task.task_id}")) == 2


def test_historical_same_status_transition_rejects_idempotency_key_owned_by_another_actor(
    store: TaskStore,
):
    task = store.create(contract_with_criteria(), task_context())
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent-one",
        idempotency_key="shared-transition-key",
    )

    with pytest.raises(ValueError, match="^idempotency key was already used$"):
        store.transition(
            task.task_id,
            TaskStatus.ACTIVE,
            reason="retry start",
            actor="agent-two",
            idempotency_key="shared-transition-key",
        )

    persisted = store.get(task.task_id)
    assert persisted is not None and persisted.status is TaskStatus.ACTIVE
    assert persisted.owner == "agent-one"
    assert len(store.state_store.events(f"task:{task.task_id}")) == 2


def test_same_status_transition_rejects_reused_key_with_different_payload(
    store: TaskStore,
):
    task = store.create(contract_with_criteria(), task_context())
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent-one",
        idempotency_key="shared-transition-key",
    )

    with pytest.raises(ValueError, match="^idempotency key was already used$"):
        store.transition(
            task.task_id,
            TaskStatus.ACTIVE,
            reason="different reason",
            actor="agent-one",
            idempotency_key="shared-transition-key",
        )

    persisted = store.get(task.task_id)
    assert persisted is not None and persisted.status is TaskStatus.ACTIVE
    assert len(store.state_store.events(f"task:{task.task_id}")) == 2


def test_resume_replay_with_same_idempotency_key_does_not_append_event(
    store: TaskStore,
):
    task = store.create(contract_with_criteria(), task_context())

    first = store.resume(task.task_id, actor="agent-one", idempotency_key="resume-key")
    replay = store.resume(task.task_id, actor="agent-one", idempotency_key="resume-key")

    assert replay == first
    assert len(store.state_store.events(f"task:{task.task_id}")) == 2


def test_completed_forwards_project_rules_to_verification_completion(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo_root, revision = make_trusted_repository(tmp_path)
    contract = replace(
        contract_with_criteria("tests"),
        slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
    )
    task = store.create(
        contract,
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-1"),
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={
            "repository_revision": revision,
            "mutation_generation": 4,
        }),
        actor="agent",
        idempotency_key="project-root",
    )
    receipt = VerificationReceipt.create(
        task.task_id, "tests", evidence_id="ev-tests", command_id="cmd-tests", evidence_type="test"
    )
    VerificationStore(store.state_store, task_store=store).record(receipt)

    resolved = {}

    def resolve_project_context(root, state_dir):
        resolved.update(root=root, state_dir=state_dir)
        return SimpleNamespace(
            root=Path(root),
            resolution=SimpleNamespace(error_codes=()),
            config_digest="test-config-digest",
            settings=SimpleNamespace(
                verification_rules={"tests": ("test",)},
                commands={"test": "pytest"},
            )
        )

    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ValueError
    project_config.ProjectSettings = SimpleNamespace
    project_config.resolve_project_context = resolve_project_context
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)

    class RecordingVerifier(VerificationStore):
        def __init__(self):
            super().__init__(
                store.state_store,
                task_store=store,
                artifact_store=ArtifactStore(store.state_store.db_path.parent / "artifacts"),
            )
            self.calls = []

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            obligation_offset=0,
            obligation_limit=12,
        ):
            self.calls.append((
                task_id,
                current_revision,
                current_mutation_generation,
                verification_rules,
                configured_criteria,
                configured_commands,
                project_config_digest,
                configured_environment_sha256,
                project_root,
            ))
            return CompletionResult(task_id, True, ("tests",), (), (), (receipt,))

    verifier = RecordingVerifier()
    store.set_verification_store(verifier)

    completed = store.transition(
        task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
        _trusted_current_revision=revision,
    )
    assert completed.status is TaskStatus.COMPLETED
    assert Path(resolved["root"]) == repo_root
    assert Path(resolved["state_dir"]) == store.state_store.db_path.parent
    call = verifier.calls[0]
    assert call[:5] == (task.task_id, revision, 4, {"tests": ("test",)}, ("test",))
    assert call[5] == {"test": "pytest"}
    assert call[6] == "test-config-digest"
    assert len(call[7]["test"]) == 64
    assert Path(call[8]) == repo_root


def test_nonapplicable_project_rule_does_not_bypass_missing_receipt(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo_root, revision = make_trusted_repository(tmp_path)
    context = ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-1")
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            acceptance_criteria=("tests: test_smoke.py",),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests: test_smoke.py": {"evidence_type": "test"}},
                "inventory": {
                    "resources": ["test_smoke.py"],
                    "checks": [{"name": "tests", "dimension": "test", "evidence_type": "test"}],
                },
            }},
        ),
        context,
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 4}),
        actor="agent",
        idempotency_key="project-rules-without-revision",
    )
    from local_ai_hub.project_config import ProjectConfigError, ProjectSettings, resolve_project_context

    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ProjectConfigError
    project_config.ProjectSettings = ProjectSettings

    actual_config = resolve_project_context(str(repo_root), str(store.state_store.db_path.parent))
    project_settings = replace(
        actual_config.settings,
        verification_rules={"lint": ("lint",)},
        commands={"lint": "ruff"},
    )
    project_config.resolve_project_context = lambda root, state_dir: SimpleNamespace(
        root=actual_config.root,
        resolution=actual_config.resolution,
        config_digest=actual_config.config_digest,
        settings=project_settings,
    )
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)

    store.set_verification_store(VerificationStore(store.state_store, task_store=store))
    with pytest.raises(CompletionGateError, match="criterion 'tests: test_smoke.py' receipt 'missing'"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
            _trusted_current_revision=revision,
        )
    current = store.get(task.task_id)
    assert current is not None and current.status is TaskStatus.VERIFYING


def test_completed_requires_repository_revision_for_active_project_rule(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    task, _trusted_revision = prepare_project_rule_completion(
        store, tmp_path, monkeypatch, with_revision=False
    )
    calls = []
    verifier = VerificationStore(store.state_store, task_store=store)
    evaluate = verifier.completion

    def record_completion(*args, **kwargs):
        calls.append((args, kwargs))
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(verifier, "completion", record_completion)
    store.set_verification_store(verifier)

    with pytest.raises(CompletionGateError, match="trusted repository_revision is unavailable"):
        store.transition(
            task.task_id,
            TaskStatus.COMPLETED,
            reason="verified",
            actor="agent",
            idempotency_key="c",
        )

    persisted = store.get(task.task_id)
    assert persisted is not None
    assert persisted.status is TaskStatus.VERIFYING
    assert calls == []


def test_completed_rejects_generic_kwargs_evaluator_for_project_rules(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    task, trusted_revision = prepare_project_rule_completion(store, tmp_path, monkeypatch)

    class GenericKwargsVerifier:
        def completion(self, task_id, **kwargs):
            return SimpleNamespace(complete=True, unsatisfied_criteria=(), stale_criteria=())

    store.set_verification_store(GenericKwargsVerifier())

    with pytest.raises(CompletionGateError, match="evaluator is unsupported"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
            _trusted_current_revision=trusted_revision,
        )


@pytest.mark.parametrize("complete", ["false", 1])
def test_completed_rejects_non_boolean_verifier_result(
    store: TaskStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    complete: object,
):
    task, trusted_revision = prepare_project_rule_completion(store, tmp_path, monkeypatch)

    class MalformedResultVerifier(VerificationStore):
        def __init__(self):
            super().__init__(store.state_store, task_store=store)

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            obligation_offset=0,
            obligation_limit=12,
            _waiver_capability=None,
        ):
            return {"complete": complete}

    store.set_verification_store(MalformedResultVerifier())

    with pytest.raises(CompletionGateError, match="rejected completion"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
            _trusted_current_revision=trusted_revision,
        )


@pytest.mark.parametrize("failure_mode", ["rejected", "raises"])
def test_completion_verifier_failure_does_not_complete_task_or_add_receipt(
    store: TaskStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_mode: str,
):
    task, trusted_revision = prepare_project_rule_completion(store, tmp_path, monkeypatch)
    before = store.get(task.task_id)

    class FailingVerifier(VerificationStore):
        def __init__(self):
            super().__init__(store.state_store, task_store=store)

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            obligation_offset=0,
            obligation_limit=12,
            _waiver_capability=None,
        ):
            if failure_mode == "raises":
                raise RuntimeError("verification command failed")
            return {"complete": False, "unsatisfied_criteria": ("tests",)}

    store.set_verification_store(FailingVerifier())
    expected_message = (
        "verification completion evaluation failed"
        if failure_mode == "raises"
        else "criterion 'tests' receipt"
    )

    with pytest.raises(CompletionGateError, match=expected_message):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
            _trusted_current_revision=trusted_revision,
        )

    after = store.get(task.task_id)
    assert after.status == TaskStatus.VERIFYING
    assert after.verification_receipts == before.verification_receipts
    assert all(
        event.payload.get("to_status") != TaskStatus.COMPLETED.value
        for event in store.state_store.events(f"task:{task.task_id}")
    )


def test_completed_fails_closed_when_project_config_cannot_resolve(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo_root, revision = make_trusted_repository(tmp_path)
    contract = replace(
        contract_with_criteria("tests"),
        slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
    )
    task = store.create(
        contract,
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-1"),
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"mutation_generation": 0}),
        actor="agent",
        idempotency_key="verify-revision",
    )
    VerificationStore(store.state_store, task_store=store).record(
        VerificationReceipt.create(
            task.task_id, "tests", evidence_id="ev-tests", command_id="cmd-tests", evidence_type="test"
        )
    )

    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ValueError
    project_config.ProjectSettings = SimpleNamespace

    def fail_resolution(root, state_dir):
        raise RuntimeError("project config missing")

    project_config.resolve_project_context = fail_resolution
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)

    with pytest.raises(CompletionGateError, match="project verification config"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
            _trusted_current_revision=revision,
        )


def test_completed_uses_receipts_when_no_project_root_is_available(store: TaskStore):
    task = store.create(
        replace(
            contract_with_criteria("tests"),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(task_id="no-project-root"),
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    with pytest.raises(CompletionGateError, match="trusted task project root"):
        store.transition(
            task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
            _trusted_current_revision="rev-without-project-root",
        )


def test_completed_uses_task_context_repo_root_without_worktree_checkpoint(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo_root = tmp_path / "repository"
    repo_root.mkdir()
    bootstrap_shared_task_project(repo_root)
    context = ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-context-root")
    contract = replace(
        contract_with_criteria("tests"),
        slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
    )
    task = store.create(
        contract, context, repo_root=str(repo_root)
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"mutation_generation": 1}),
        actor="agent",
        idempotency_key="context-root-checkpoint",
    )
    artifact_store = ArtifactStore(store.state_store.db_path.parent / "artifacts")
    command_id = "cmd-context-tests"
    proof = {
        "kind": "work_command_verification", "passed": True,
        "task_id": task.task_id, "owner": task.owner, "criterion": "tests",
        "command_id": command_id, "exit_code": 0, "repository_revision": "rev-ctx",
        "mutation_generation": 1, "result": {"success": True, "exit_code": 0},
    }
    evidence_id = artifact_store.put_json(proof, kind="command_verification")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": "rev-ctx", "mutation_generation": 1}),
        actor="agent", idempotency_key="context-root-revision",
    )
    VerificationStore(store.state_store, task_store=store, artifact_store=artifact_store).record(
        VerificationReceipt.create(
            task.task_id, "tests", evidence_id=evidence_id, command_id=command_id,
            owner=task.owner, repository_revision="rev-ctx", mutation_generation=1,
            evidence_type="test",
        )
    )

    resolved = {}
    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ValueError
    project_config.ProjectSettings = SimpleNamespace

    def resolve_project_context(root, state_dir):
        resolved["root"] = Path(root)
        return SimpleNamespace(
            root=Path(root),
            resolution=SimpleNamespace(error_codes=()),
            config_digest="test-config-digest",
            settings=SimpleNamespace(verification_rules={}, commands={}),
        )

    project_config.resolve_project_context = resolve_project_context
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)

    completed = store.transition(
        task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
        _trusted_current_revision="rev-ctx",
    )

    assert completed.status is TaskStatus.COMPLETED
    assert resolved["root"] == repo_root


def test_checkpoint_rejects_client_change_to_nested_worktree_repo_root(
    store: TaskStore, tmp_path: Path
):
    repo_root = tmp_path / "repository"
    foreign_root = tmp_path / "foreign"
    repo_root.mkdir()
    foreign_root.mkdir()
    bootstrap_shared_task_project(repo_root)
    task = store.create(
        contract_with_criteria("tests"),
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="task-root-guard"),
        repo_root=str(repo_root),
    )

    with pytest.raises(ValueError, match="worktree repo_root is server-managed"):
        store.checkpoint(
            task.task_id,
            TaskCheckpoint(state_data={"worktree": {"repo_root": str(foreign_root)}}),
            actor=task.owner,
            idempotency_key="spoof-worktree-root",
        )


def test_completed_forwards_project_rules_to_supported_verification_store(
    store: TaskStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo_root = tmp_path / "repository"
    repo_root.mkdir()
    task = store.create(
        contract_with_criteria("tests"),
        ScopeContext(repository_id=str(repo_root), branch="main", task_id="project-rules"),
    )
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.transition(task.task_id, TaskStatus.VERIFYING, reason="ready", actor="agent", idempotency_key="v")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"repository_revision": "rev-1", "mutation_generation": 4}),
        actor="agent",
        idempotency_key="project-rules",
    )
    receipt = VerificationReceipt.create(
        task.task_id, "tests", evidence_id="ev-tests", evidence_type="source_review"
    )
    VerificationStore(store.state_store, task_store=store).record(receipt)
    project_config = ModuleType("local_ai_hub.project_config")
    project_config.ProjectConfigError = ValueError
    project_config.ProjectSettings = SimpleNamespace
    project_config.resolve_project_context = lambda root, state_dir: SimpleNamespace(
        root=Path(root),
        resolution=SimpleNamespace(error_codes=()),
        config_digest="test-config-digest",
        settings=SimpleNamespace(
            verification_rules={"tests": ("test",)}, commands={"test": "pytest"}
        )
    )
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)

    class RecordingVerifier(VerificationStore):
        def __init__(self):
            super().__init__(
                store.state_store,
                task_store=store,
                artifact_store=ArtifactStore(store.state_store.db_path.parent / "artifacts"),
            )
            self.calls = []

        def completion(
            self,
            task_id,
            now=None,
            *,
            current_revision,
            current_mutation_generation,
            verification_rules,
            configured_criteria,
            configured_commands,
            project_config_digest,
            configured_environment_sha256,
            project_root,
            obligation_offset=0,
            obligation_limit=12,
        ):
            self.calls.append(
                (task_id, current_revision, current_mutation_generation, verification_rules, configured_criteria)
            )
            return CompletionResult(task_id, True, ("tests",), (), (), (receipt,))

    verifier = RecordingVerifier()
    store.verification_store = verifier
    completed = store.transition(
        task.task_id, TaskStatus.COMPLETED, reason="verified", actor="agent", idempotency_key="c",
        _trusted_current_revision="rev-1",
    )

    assert completed.status is TaskStatus.COMPLETED
    expected_call = (task.task_id, "rev-1", 4, {"tests": ("test",)}, ("test",))
    assert verifier.calls == [expected_call, expected_call]


def test_expired_active_task_becomes_abandoned_with_checkpoint(store: TaskStore, tmp_path: Path):
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    bootstrap_shared_task_project(repo_root)
    trace_token = trace_context.set_context(agent="agent-a", request_id="reap-heartbeat", trace_id="reap-heartbeat")
    try:
        task = store.create(contract_with_criteria("tests"), task_context(), task_id="t-heartbeat", repo_root=str(repo_root))
    finally:
        trace_context.reset_context(trace_token)
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    store.checkpoint(task.task_id, TaskCheckpoint(phase="coding", next_action="run tests"), actor="agent", idempotency_key="chk-1")
    active_task = store.get(task.task_id)
    assert active_task is not None
    assert active_task.status == TaskStatus.ACTIVE
    assert active_task.heartbeat_expires_at > 0

    reaped = store.reap_expired_heartbeats(now=active_task.heartbeat_expires_at + 10, repo_root=repo_root)
    assert reaped == [task.task_id]
    abandoned = store.get(task.task_id)
    assert abandoned is not None
    assert abandoned.status == TaskStatus.ABANDONED
    assert abandoned.checkpoint.phase == "coding"
    assert abandoned.checkpoint.next_action == "run tests"


def test_resume_abandoned_task(store: TaskStore, tmp_path: Path):
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    bootstrap_shared_task_project(repo_root)
    trace_token = trace_context.set_context(agent="agent-a", request_id="resume-heartbeat", trace_id="resume-heartbeat")
    try:
        task = store.create(contract_with_criteria("tests"), task_context(), task_id="t-resume", repo_root=str(repo_root))
    finally:
        trace_context.reset_context(trace_token)
    store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="a")
    memory_context = {
        "records": [{
            "record_id": "memory-api-shape",
            "scope": "repository",
            "content": "Keep the public API shape stable during this work.",
            "evidence_ids": ["artifact:api-contract"],
        }],
        "revision": "memory-revision-7",
    }
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(
            phase="planning",
            next_action="replan with repository memory",
            state_data={"agent_os_memory_context": memory_context},
        ),
        actor="agent",
        idempotency_key="memory-checkpoint",
    )
    store.reap_expired_heartbeats(now=store.get(task.task_id).heartbeat_expires_at + 10, repo_root=repo_root)

    resumed = store.resume(task.task_id, actor="agent", idempotency_key="res-1")
    assert resumed.status == TaskStatus.ACTIVE
    assert resumed.checkpoint.state_data["agent_os_memory_context"] == memory_context

    stream_id = f"task:{task.task_id}"
    events_after_resume = len(store.state_store.events(stream_id))
    replayed = store.resume(task.task_id, actor="agent", idempotency_key="res-1")
    assert replayed == resumed
    assert len(store.state_store.events(stream_id)) == events_after_resume
    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.resume(task.task_id, actor="different-actor", idempotency_key="res-1")
    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.transition(task.task_id, TaskStatus.ACTIVE, reason="different", actor="agent", idempotency_key="res-1")
    assert len(store.state_store.events(stream_id)) == events_after_resume

    stream_id = f"task:{task.task_id}"
    events_after_resume = len(store.state_store.events(stream_id))
    replayed = store.resume(task.task_id, actor="agent", idempotency_key="res-1")
    assert replayed == resumed
    assert len(store.state_store.events(stream_id)) == events_after_resume
    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.resume(task.task_id, actor="different-actor", idempotency_key="res-1")
    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.transition(
            task.task_id,
            TaskStatus.ACTIVE,
            reason="different",
            actor="agent",
            idempotency_key="res-1",
        )
    assert len(store.state_store.events(stream_id)) == events_after_resume


def test_illegal_transition_raises_error(store: TaskStore):
    task = store.create(contract_with_criteria("tests"), task_context())
    with pytest.raises(InvalidTransitionError):
        store.transition(task.task_id, TaskStatus.COMPLETED, reason="skip to end", actor="agent", idempotency_key="bad")


def test_add_verification_receipt_emits_event(tmp_path: Path):
    from local_ai_hub.agent_events import AgentStateStore

    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    task = task_store.create(contract_with_criteria("tests"), task_context(), task_id="t-evt")

    events_before = state_store.events(stream_id=f"task:{task.task_id}")
    assert len(events_before) == 1  # task.created

    task_store.add_verification_receipt(task.task_id, "tests", "rcpt-123")

    events_after = state_store.events(stream_id=f"task:{task.task_id}")
    assert len(events_after) == 2
    assert events_after[-1].kind == "task.verified"
    assert events_after[-1].payload == {"criterion": "tests", "receipt_id": "rcpt-123"}


def test_stores_schema_initialized_flag(tmp_path: Path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_verification import VerificationStore
    from local_ai_hub.agent_memory import MemoryStore
    from local_ai_hub.agent_incidents import IncidentStore
    from local_ai_hub.agent_learning import LearningStore

    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    ts = TaskStore(state_store)
    vs = VerificationStore(state_store)
    ms = MemoryStore(state_store)
    inc = IncidentStore(state_store)
    ls = LearningStore(state_store)

    assert ts._initialized is True
    assert vs._initialized is True
    assert ms._initialized is True
    assert inc._initialized is True
    assert ls._initialized is True


def test_goal_contract_accepts_only_canonical_scope_values():
    # Constructing with string scope directly
    c1 = GoalContract(goal="test 1", scope="task")
    assert isinstance(c1.scope, AgentScope)
    assert c1.scope == AgentScope.TASK
    assert c1.to_dict()["scope"] == "task"

    assert GoalContract.from_dict(GoalContract(goal="default scope").to_dict()).scope is AgentScope.TASK
    for scope in ("code", "TASK", " task ", None, "", False, [], 23):
        with pytest.raises(ValueError):
            GoalContract(goal="invalid direct scope", scope=scope)
    for scope in (None, ""):
        with pytest.raises(ValueError):
            contract = GoalContract(goal="test 3").to_dict()
            contract["scope"] = scope
            GoalContract.from_dict(contract)


def test_structured_description_survives_contract_and_task_round_trip(store: TaskStore):
    contract = GoalContract.from_dict(
        {
            "goal": "Harden receipt freshness",
            "description": "Reject a pass when a newer receipt failed.",
            "acceptance_criteria": ["tests"],
            "scope": "task",
            "non_goals": [],
            "constraints": [],
            "risk_profile": "normal",
            "slo_profile": {},
        }
    )

    assert contract.goal == "Harden receipt freshness"
    assert contract.description == "Reject a pass when a newer receipt failed."
    assert contract.to_dict()["description"] == "Reject a pass when a newer receipt failed."

    stored = store.create(contract, task_context(), task_id="t-description")
    fetched = store.get(stored.task_id)

    assert fetched is not None
    assert fetched.contract.goal == "Harden receipt freshness"
    assert fetched.contract.description == "Reject a pass when a newer receipt failed."


def test_goal_contract_description_defaults_when_not_supplied():
    contract = GoalContract.from_dict(
        {"goal": "Current task", "acceptance_criteria": ["tests"]}
    )
    assert contract.description == ""


def test_description_only_terms_are_searchable_without_replacing_goal(store: TaskStore):
    task = store.create(
        GoalContract(
            goal="Receipt review",
            description="quasar evidence provenance",
            acceptance_criteria=("tests",),
        ),
        task_context(),
        task_id="description-search",
    )

    matches = store.list_tasks(query="quasar provenance")

    assert [match.task_id for match in matches.tasks] == [task.task_id]
    assert matches.tasks[0].contract.goal == "Receipt review"
    assert matches.tasks[0].contract.description == "quasar evidence provenance"


def test_task_keyword_query_matches_each_term_across_indexed_fields(store: TaskStore):
    target = store.create(
        GoalContract(
            goal="Receipt freshness gate",
            description="Evidence from closed runs",
            acceptance_criteria=("reject stale generation",),
        ),
        task_context(),
        task_id="task-search-target",
    )
    other = store.create(
        GoalContract(goal="Unrelated task", description="No matching evidence"),
        task_context(),
        task_id="task-search-other",
    )
    for task in (target, other):
        store.transition(
            task.task_id,
            TaskStatus.ACTIVE,
            reason="start search fixture",
            actor="agent",
            idempotency_key=f"search-active-{task.task_id}",
        )
    store.checkpoint(
        target.task_id,
        TaskCheckpoint(next_action="Review oldmarker"),
        actor="agent",
        idempotency_key="search-checkpoint-old",
    )
    store.checkpoint(
        target.task_id,
        TaskCheckpoint(next_action="Review signed handoff"),
        actor="agent",
        idempotency_key="search-checkpoint",
    )

    assert [task.task_id for task in store.list_tasks(TaskStatus.ACTIVE, limit=1, query="CEIPT generation signed").tasks] == [target.task_id]
    assert [task.task_id for task in store.list_tasks(query="closed runs").tasks] == [target.task_id]
    assert [task.task_id for task in store.list_tasks(query="search-target").tasks] == [target.task_id]
    assert store.list_tasks(query="oldmarker").tasks == ()
    assert store.list_tasks(query="fresh missing").tasks == ()
    assert len(store.list_tasks(query="   ").tasks) == 2

    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute("UPDATE agent_tasks_projection SET heartbeat_expires_at=1 WHERE task_id=?", (target.task_id,))
    finally:
        con.close()
    assert store.list_tasks(query="CEIPT").tasks == ()
    assert [task.task_id for task in store.list_tasks(query="CEIPT", include_stale=True).tasks] == [target.task_id]


def test_task_keyword_index_updates_checkpoint_grams_incrementally(store: TaskStore):
    task = store.create(
        GoalContract(goal="Checkpoint search"),
        task_context(),
        task_id="task-search-incremental-checkpoint",
    )
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="edit", next_action="oldmarker"),
        idempotency_key="search-old-marker",
    )

    store.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="edit", next_action="newmarker"),
        idempotency_key="search-new-marker",
    )

    assert store.list_tasks(query="oldmarker").tasks == ()
    assert [item.task_id for item in store.list_tasks(query="newmarker").tasks] == [task.task_id]


def test_task_keyword_index_rebuilds_if_checkpoint_finds_partial_grams(store: TaskStore):
    task = store.create(
        GoalContract(goal="Rare zxq marker"),
        task_context(),
        task_id="task-search-partial-checkpoint",
    )
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute(
            "DELETE FROM agent_task_search_grams WHERE task_id=? AND gram=?",
            (task.task_id, "zxq"),
        )
    finally:
        con.close()

    store.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="edit", next_action="newmarker"),
        idempotency_key="repair-partial-search-index",
    )

    con = connect_sqlite(store.state_store.db_path)
    try:
        assert con.execute(
            "SELECT 1 FROM agent_task_search_grams WHERE task_id=? AND gram=?",
            (task.task_id, "zxq"),
        ).fetchone() is not None
    finally:
        con.close()


def test_task_keyword_query_does_not_join_grams_across_fields(store: TaskStore):
    task = store.create(
        GoalContract(goal="abcd prefix", description="cde suffix"),
        task_context(),
        task_id="task-search-cross-field-grams",
    )

    assert "abcde" not in {
        field
        for field in TaskStore._searchable_task_fields(
            task.task_id,
            {
                "goal": task.contract.goal,
                "description": task.contract.description,
                "acceptance_criteria": task.contract.acceptance_criteria,
            },
            {"next_action": task.checkpoint.next_action},
        )
    }
    con = connect_sqlite(store.state_store.db_path)
    try:
        indexed_grams = {
            str(row[0])
            for row in con.execute(
                "SELECT gram FROM agent_task_search_grams WHERE task_id=?",
                (task.task_id,),
            ).fetchall()
        }
    finally:
        con.close()
    assert {"abc", "bcd", "cde"} <= indexed_grams
    assert store.list_tasks(query="abcde").tasks == ()


def test_task_keyword_index_backfills_existing_projection_on_startup(store: TaskStore):
    task = store.create(
        GoalContract(goal="Legacy task", description="Backfill searchable marker"),
        task_context(),
        task_id="task-search-backfill",
    )
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute("DELETE FROM agent_task_search_grams WHERE task_id=?", (task.task_id,))
        con.execute("DELETE FROM agent_task_search_documents WHERE task_id=?", (task.task_id,))
    finally:
        con.close()

    reloaded_store = TaskStore(store.state_store)

    assert [item.task_id for item in reloaded_store.list_tasks(query="searchable marker").tasks] == [task.task_id]


def test_task_keyword_index_skips_unchanged_projection_parsing_on_startup(
    store: TaskStore, monkeypatch: pytest.MonkeyPatch
):
    store.create(
        GoalContract(goal="Stable task", description="Skip startup parsing"),
        task_context(),
        task_id="task-search-stable-projection",
    )

    def unexpected_parse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("unchanged task projection should not be parsed")

    monkeypatch.setattr(TaskStore, "_searchable_task_fields", classmethod(unexpected_parse))
    monkeypatch.setattr(TaskStore, "_search_grams", classmethod(unexpected_parse))

    TaskStore(store.state_store)


def test_task_keyword_index_does_not_recover_goal_from_legacy_title(store: TaskStore):
    task = store.create(
        GoalContract(goal="Legacy task"),
        task_context(),
        task_id="task-search-legacy-title",
    )
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute(
            "UPDATE agent_tasks_projection SET contract=? WHERE task_id=?",
            (json.dumps({"title": "Legacy title quasar marker"}), task.task_id),
        )
        TaskStore._backfill_task_search_index(con)
    finally:
        con.close()

    with pytest.raises(ValueError, match="task contract fields are not canonical"):
        store.list_tasks(query="quasar")


def test_task_keyword_index_scoped_rebuild_repairs_and_prunes_only_selected_rows(store: TaskStore):
    for key in ("selected", "other", "removed"):
        store.create(GoalContract(goal="Find zxq"), task_context(), task_id=key)
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute("DELETE FROM agent_task_search_grams WHERE gram='zxq'")
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id='removed'")
        TaskStore._backfill_task_search_index(con, task_ids={"selected", "removed"})
        assert con.execute("SELECT task_id FROM agent_task_search_grams WHERE gram='zxq'").fetchall() == [
            ("selected",)
        ]
        for table in ("agent_task_search_documents", "agent_task_search_grams", "agent_task_search_index_state"):
            assert not con.execute(f"SELECT 1 FROM {table} WHERE task_id='removed'").fetchone()
        con.execute("DROP TABLE agent_task_search_index_state")
        TaskStore._backfill_task_search_index(con, task_ids=set())
        assert con.execute("SELECT count(*) FROM agent_task_search_grams WHERE gram='zxq'").fetchone()[0] == 2
    finally:
        con.close()


def test_task_keyword_index_repairs_partial_grams_on_startup(store: TaskStore):
    task = store.create(
        GoalContract(goal="Index integrity", description="Rare zxq marker"),
        task_context(),
        task_id="task-search-partial-index",
    )
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute(
            "DELETE FROM agent_task_search_grams WHERE task_id=? AND gram=?",
            (task.task_id, "zxq"),
        )
        assert con.execute(
            "SELECT 1 FROM agent_task_search_documents WHERE task_id=?",
            (task.task_id,),
        ).fetchone() is not None
        assert con.execute(
            "SELECT COUNT(*) FROM agent_task_search_grams WHERE task_id=?",
            (task.task_id,),
        ).fetchone()[0] > 0
    finally:
        con.close()

    reloaded_store = TaskStore(store.state_store)

    assert [item.task_id for item in reloaded_store.list_tasks(query="zxq").tasks] == [task.task_id]


def test_task_keyword_query_uses_nfkc_normalization(store: TaskStore):
    task = store.create(
        GoalContract(goal="Unicode search", description="Ｒｅｌｅａｓｅ　Ｃａｎｄｉｄａｔｅ"),
        task_context(),
        task_id="task-search-unicode",
    )

    assert [item.task_id for item in store.list_tasks(query="RELEASE CANDIDATE").tasks] == [task.task_id]


def test_task_keyword_query_filters_before_recency_limit(store: TaskStore):
    older = store.create(GoalContract(goal="Shared marker older"), task_context(), task_id="task-search-older")
    newer = store.create(GoalContract(goal="Shared marker newer"), task_context(), task_id="task-search-newer")
    store.create(GoalContract(goal="Unrelated newest task"), task_context(), task_id="task-search-unrelated")
    con = connect_sqlite(store.state_store.db_path, isolation_level=None)
    try:
        con.execute("UPDATE agent_tasks_projection SET updated_at=10 WHERE task_id=?", (older.task_id,))
        con.execute("UPDATE agent_tasks_projection SET updated_at=20 WHERE task_id=?", (newer.task_id,))
        con.execute(
            "UPDATE agent_tasks_projection SET updated_at=30 WHERE task_id=?",
            ("task-search-unrelated",),
        )
    finally:
        con.close()

    assert [item.task_id for item in store.list_tasks(query="shared", limit=2).tasks] == [newer.task_id, older.task_id]
    assert [item.task_id for item in store.list_tasks(query="shared", limit=1).tasks] == [newer.task_id]

def test_checkpoint_idempotency_replay_requires_same_actor(store: TaskStore):
    task = store.create(contract_with_criteria(), task_context())
    checkpoint = TaskCheckpoint(phase="coding", next_action="review changes")
    store.checkpoint(
        task.task_id,
        checkpoint,
        actor="agent-one",
        idempotency_key="checkpoint-same-payload",
    )
    original = store.get(task.task_id)
    events_before_replay = store.state_store.events(f"task:{task.task_id}")
    replayed = store.checkpoint(
        task.task_id,
        checkpoint,
        actor="agent-one",
        idempotency_key="checkpoint-same-payload",
    )
    assert replayed == original
    assert store.state_store.events(f"task:{task.task_id}") == events_before_replay

    with pytest.raises(ValueError, match="idempotency key was already used"):
        store.checkpoint(
            task.task_id,
            checkpoint,
            actor="agent-two",
            idempotency_key="checkpoint-same-payload",
        )

    persisted = store.get(task.task_id)
    assert persisted == original
    assert persisted is not None
    assert persisted.checkpoint == TaskCheckpoint(
        phase=checkpoint.phase,
        next_action=checkpoint.next_action,
        state_data={**checkpoint.state_data, "contract_revision": 1},
    )
    assert store.state_store.events(f"task:{task.task_id}") == events_before_replay
    matching_events = [
        event
        for event in store.state_store.events(f"task:{task.task_id}")
        if event.idempotency_key == "checkpoint-same-payload"
    ]
    assert len(matching_events) == 1
    assert matching_events[0].actor == "agent-one"

def test_same_status_retry_serializes_with_concurrent_transition_event(
    store: TaskStore, monkeypatch: pytest.MonkeyPatch
):
    task = store.create(contract_with_criteria(), task_context())
    active = store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent-one",
        idempotency_key="start-key",
    )
    key = "concurrent-transition-key"
    concurrent_event = AgentEvent.create(
        stream_id=f"task:{task.task_id}",
        kind="task.transitioned",
        payload={"from_status": TaskStatus.PLANNED.value, "to_status": TaskStatus.ACTIVE.value, "reason": "R"},
        idempotency_key=key,
        actor="agent-one",
    )
    writer = connect_sqlite(store.state_store.db_path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    appended = store.state_store.append_in_transaction(writer, concurrent_event, strict_idempotency=True)
    assert appended.error is None and appended.event is not None

    lock_attempted = threading.Event()
    outcome: list[object] = []
    worker_name = "t08-same-status-replay"
    original_connect = agent_tasks_module.connect_sqlite

    class ConnectionProbe:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, *args):
            if threading.current_thread().name == worker_name and sql.strip().upper() == "BEGIN IMMEDIATE":
                lock_attempted.set()
            return self.inner.execute(sql, *args)

        def close(self):
            self.inner.close()

        @property
        def in_transaction(self):
            return self.inner.in_transaction

    def connect_with_probe(path, *args, **kwargs):
        connection = original_connect(path, *args, **kwargs)
        if threading.current_thread().name == worker_name:
            return ConnectionProbe(connection)
        return connection

    monkeypatch.setattr(agent_tasks_module, "connect_sqlite", connect_with_probe)

    def replay_from_other_actor():
        try:
            outcome.append(store.transition(
                task.task_id,
                TaskStatus.ACTIVE,
                reason="R",
                actor="agent-two",
                idempotency_key=key,
            ))
        except Exception as exc:
            outcome.append(exc)

    worker = threading.Thread(target=replay_from_other_actor, name=worker_name)
    try:
        worker.start()
        assert lock_attempted.wait(timeout=2), "replay did not enter its write-serialized check"
    finally:
        writer.execute("COMMIT")
        writer.close()
        worker.join(timeout=2)

    assert not worker.is_alive()
    assert len(outcome) == 1 and isinstance(outcome[0], ValueError)
    assert str(outcome[0]) == "idempotency key was already used"
    assert active.status is TaskStatus.ACTIVE


def test_resume_refreshes_server_memory_and_starts_a_fresh_audit(store: TaskStore, monkeypatch):
    task_id = "resume-memory-refresh"
    task = store.create(
        GoalContract(goal="resume memory refresh"),
        ScopeContext(task_id=task_id),
        task_id=task_id,
    )
    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent",
        idempotency_key="activate-resume-memory-refresh",
    )
    memory_context = {
        "schema_version": 2,
        "context": {
            "root": "",
            "coordination_id": "",
            "task_id": task_id,
            "session_id": "",
            "clone_id": "",
            "worktree_id": "",
            "branch": "",
        },
        "items": [{"id": "memory-1", "volatile": False}],
        "warnings": [],
    }
    monkeypatch.setattr(
        store,
        "_task_memory_context",
        lambda *_args, **_kwargs: memory_context,
    )

    resumed = store.resume(task.task_id)

    assert resumed.checkpoint.state_data["memory_context"] == memory_context
    assert "memory_audit" not in resumed.checkpoint.state_data
    assert resumed.checkpoint.state_data["memory_audit_pending"] is True
    with pytest.raises(CompletionGateError, match="requires checkpoint memory_audit"):
        store.validate_completion(task.task_id)


def test_commit_update_only_refreshes_search_index_when_indexed_fields_change(
    store: TaskStore, monkeypatch
):
    task_id = "search-index-refresh-guard"
    task = store.create(
        GoalContract(goal="search index refresh guard"),
        ScopeContext(task_id=task_id),
        task_id=task_id,
    )
    refreshed = []
    monkeypatch.setattr(
        store,
        "_refresh_task_search_index",
        lambda _connection, changed_task_id: refreshed.append(changed_task_id),
    )

    store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="agent",
        idempotency_key="activate-search-index-refresh-guard",
    )
    assert refreshed == []

    store.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="verification", next_action="review changed fields"),
        actor="agent",
        idempotency_key="checkpoint-search-index-refresh-guard",
    )
    assert refreshed == [task.task_id]


def test_projection_restore_recovers_exact_creation_state_without_appending_event(store: TaskStore, tmp_path: Path):
    root = tmp_path / "recoverable"
    root.mkdir()
    bootstrap_shared_task_project(root)
    task = store.create(
        GoalContract(goal="Publish the quarterly forecast", acceptance_criteria=("forecast reviewed",)),
        ScopeContext(repository_id="recovery-project", task_id="task-recovery-created-only"),
        task_id="task-recovery-created-only",
        repo_root=str(root),
    )
    original_events = store.state_store.events(f"task:{task.task_id}")
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id = ?", (task.task_id,))
        con.commit()

    preview = store.preview_task_projection_restore(task.task_id, str(root))
    assert preview["success"] is True
    assert preview["eligible"] is True, preview
    restored = store.restore_task_projection(task.task_id, str(root), preview["event_digest"])

    assert restored["success"] is True
    assert restored["restored"] is True
    assert store.get(task.task_id).to_dict() == task.to_dict()
    assert store.state_store.events(f"task:{task.task_id}") == original_events
    assert store.restore_task_projection(task.task_id, str(root), preview["event_digest"])["reason"] == "projection_exists"


def test_projection_restore_skips_stream_with_mutation_after_creation(store: TaskStore, tmp_path: Path):
    root = tmp_path / "mutated"
    root.mkdir()
    bootstrap_shared_task_project(root)
    task = store.create(
        GoalContract(goal="Ship the approved onboarding flow", acceptance_criteria=("review passes",)),
        ScopeContext(repository_id="recovery-project", task_id="task-recovery-mutated"),
        task_id="task-recovery-mutated",
        repo_root=str(root),
    )
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(phase="implementation", next_action="review acceptance"),
        actor="agent",
        idempotency_key="checkpoint-recovery-mutated",
    )
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id = ?", (task.task_id,))
        con.commit()

    preview = store.preview_task_projection_restore(task.task_id, str(root))
    assert preview["success"] is True
    assert preview["eligible"] is False
    assert preview["reason"] == "history_not_creation_only"


def test_projection_restore_rejects_wrong_root_and_stale_preview(store: TaskStore, tmp_path: Path):
    root = tmp_path / "owner"
    other_root = tmp_path / "other"
    root.mkdir()
    other_root.mkdir()
    bootstrap_shared_task_project(root)
    bootstrap_shared_task_project(other_root)
    task = store.create(
        GoalContract(goal="Reconcile customer billing records", acceptance_criteria=("records reconcile",)),
        ScopeContext(repository_id="recovery-project", task_id="task-recovery-owner"),
        task_id="task-recovery-owner",
        repo_root=str(root),
    )
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id = ?", (task.task_id,))
        con.commit()

    wrong_root = store.preview_task_projection_restore(task.task_id, str(other_root))
    assert wrong_root["eligible"] is False
    assert wrong_root["reason"] == "repository_scope_mismatch"
    preview = store.preview_task_projection_restore(task.task_id, str(root))
    store.state_store.append(AgentEvent.create(
        stream_id=f"task:{task.task_id}", kind="task.checkpointed",
        payload=TaskCheckpoint(phase="changed").to_dict(), actor="agent",
    ))
    stale = store.restore_task_projection(task.task_id, str(root), preview["event_digest"])
    assert stale["success"] is False
    assert stale["reason"] == "history_not_creation_only"
    assert store.get(task.task_id) is None


def test_batched_projection_recovery_is_root_scoped_and_per_record(store: TaskStore, tmp_path: Path):
    root = tmp_path / "batch-owner"
    foreign_root = tmp_path / "batch-foreign"
    root.mkdir()
    foreign_root.mkdir()
    bootstrap_shared_task_project(root)
    bootstrap_shared_task_project(foreign_root)
    owned = store.create(
        GoalContract(goal="Prepare the customer renewal plan", acceptance_criteria=("plan reviewed",)),
        ScopeContext(repository_id="batch-owner", task_id="task-batch-owned"),
        task_id="task-batch-owned", repo_root=str(root),
    )
    foreign = store.create(
        GoalContract(goal="Prepare another customer's renewal plan", acceptance_criteria=("plan reviewed",)),
        ScopeContext(repository_id="batch-foreign", task_id="task-batch-foreign"),
        task_id="task-batch-foreign", repo_root=str(foreign_root),
    )
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id IN (?, ?)", (owned.task_id, foreign.task_id))
        con.commit()

    preview = store.preview_missing_task_projection_recovery(str(root), limit=100, offset=0)
    assert preview["success"] is True
    assert [entry["task_id"] for entry in preview["entries"]] == [owned.task_id]
    restored = store.restore_task_projections(str(root), preview["entries"])

    assert restored["restored"] == [owned.task_id]
    assert store.get(owned.task_id) is not None
    assert store.get(foreign.task_id) is None
