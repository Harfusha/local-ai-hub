from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import multiprocessing
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
import json
from pathlib import Path
>>>>>>> codex/pr9-v4-snapshot
=======
import json
from pathlib import Path
>>>>>>> codex/pr9-v4-clean-publish
=======
import json
from pathlib import Path
>>>>>>> codex/pr9-v4-completion
=======
import json
from pathlib import Path
>>>>>>> codex/pr9-v4-final-publish-20261130
import sqlite3
import subprocess
import time
from types import SimpleNamespace
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
from threading import Barrier, Event, local
=======
from threading import Barrier, Event
>>>>>>> codex/pr9-v4-snapshot
=======
from threading import Barrier, Event, local
>>>>>>> codex/pr9-v4-clean-publish
=======
from threading import Barrier, Event
>>>>>>> codex/pr9-v4-completion
=======
from threading import Barrier, Event
>>>>>>> codex/pr9-v4-final-publish-20261130
from contextlib import closing
import uuid

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub import http_server
from local_ai_hub.http_post_tasks import handle_agent_state_tasks
from local_ai_hub.agent_tasks import (
    CompletionGateError,
    ConcurrentTaskUpdateError,
    GoalContract,
    TaskCheckpoint,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.sqlite_support import connect_sqlite
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
from local_ai_hub.work_fencing import FencingLeaseStore, LeaseUnavailableError


=======
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
from local_ai_hub.work_fencing import FencingLeaseStore, LeaseUnavailableError


def _init_shared_project(root: str) -> None:
    project_root = Path(root)
    control = project_root / ".local-ai-hub"
    control.mkdir(exist_ok=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": str(uuid.uuid4()), "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (project_root / "README.md").write_text("task CAS fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", root, "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", root, "add", ".local-ai-hub/project.json",
                    ".local-ai-hub/.gitignore", "README.md"], check=True, timeout=15)
    subprocess.run(["git", "-C", root, "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def _complete_with_paused_fencing_acquire(state_path, task_id, acquired, resume):
    original_acquire = FencingLeaseStore.acquire

    def pause_after_acquire(store, *args, **kwargs):
        lease = original_acquire(store, *args, **kwargs)
        acquired.set()
        if not resume.wait(timeout=10):
            raise TimeoutError("parent did not release the test fence")
        return lease

    FencingLeaseStore.acquire = pause_after_acquire
    TaskStore(AgentStateStore(state_path)).complete(task_id, actor="test")


def _race_session_bound_checkpoint_or_cancel(state_path, task_id, action, root, goal, session_id, criteria, barrier, results):
    tasks = TaskStore(AgentStateStore(state_path))
    original_commit = tasks._commit_update

    def wait_then_commit(*args, **kwargs):
        barrier.wait(timeout=10)
        return original_commit(*args, **kwargs)

    tasks._commit_update = wait_then_commit
    binding = {"goal": goal, "session_id": session_id}
    try:
        if action == "checkpoint":
            tasks.checkpoint(
                task_id,
                TaskCheckpoint(phase="concurrent checkpoint"),
                actor="opencode-local",
                expected_binding=binding,
                expected_root=root,
                expected_criteria=criteria,
            )
        else:
            tasks.transition(
                task_id,
                TaskStatus.CANCELLED,
                reason="concurrent session cancel",
                actor="opencode-local",
                idempotency_key="cross-process-session-cancel",
                expected_binding=binding,
                expected_root=root,
                expected_criteria=criteria,
            )
    except ConcurrentTaskUpdateError:
        results.put("conflict")
    except Exception as exc:
        results.put(f"error:{type(exc).__name__}:{exc}")
    else:
        results.put("accepted")
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore


def _task_contract(goal: str, evidence_type: str = "source_review") -> GoalContract:
    return GoalContract(
        goal=goal, acceptance_criteria=("task state is current",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "task state is current": {"evidence_type": evidence_type},
        }}},
    )
>>>>>>> origin/feat/verified-execution-engine
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130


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


def test_stale_checkpoint_client_cannot_overwrite_newer_checkpoint(tmp_path):
    state_path = tmp_path / "agent-state.sqlite3"
    first_store = TaskStore(AgentStateStore(state_path))
    second_store = TaskStore(AgentStateStore(state_path))
    task = first_store.create(
        GoalContract(goal="stale checkpoint"),
        ScopeContext(task_id="stale-checkpoint"),
        task_id="stale-checkpoint",
    )
    stale_checkpoint = TaskCheckpoint(phase="stale-client")

    second_store.checkpoint(task.task_id, TaskCheckpoint(phase="newer-client"))
<<<<<<< HEAD
=======
    for invalid_revision in (True, "stale", float("nan")):
        with pytest.raises(ValueError, match="expected_revision"):
            first_store.checkpoint(
                task.task_id, stale_checkpoint, expected_revision=invalid_revision,
                idempotency_key="invalid-checkpoint-revision",
            )
>>>>>>> codex/pr9-v4-final-publish-20261130
    with pytest.raises(ConcurrentTaskUpdateError, match="revision"):
        first_store.checkpoint(
            task.task_id, stale_checkpoint, expected_revision=task.updated_at,
        )

    assert first_store.get(task.task_id).checkpoint.phase == "newer-client"


def test_independent_task_stores_fence_completion_by_task_scope(tmp_path, monkeypatch):
    state_path = tmp_path / "agent-state.sqlite3"
    state_store = AgentStateStore(state_path)
    first_store = TaskStore(state_store)
    second_store = TaskStore(AgentStateStore(state_path))
    task = first_store.create(
        GoalContract(goal="fenced complete"),
        ScopeContext(task_id="fenced-complete"),
        task_id="fenced-complete",
    )
    independent = first_store.create(
        GoalContract(goal="independent completion"),
        ScopeContext(task_id="independent-completion"),
        task_id="independent-completion",
    )

    original_acquire = FencingLeaseStore.acquire
    lease_acquired = Event()
    allow_first_to_continue = Event()
    acquisition_count = 0

    def pause_first_acquisition(store, *args, **kwargs):
        nonlocal acquisition_count
        lease = original_acquire(store, *args, **kwargs)
        acquisition_count += 1
        if acquisition_count == 1:
            lease_acquired.set()
            assert allow_first_to_continue.wait(timeout=5)
        return lease

    monkeypatch.setattr(FencingLeaseStore, "acquire", pause_first_acquisition)

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(first_store.complete, task.task_id, actor="test")
        assert lease_acquired.wait(timeout=5)
        with pytest.raises(LeaseUnavailableError):
            second_store.complete(task.task_id, actor="test")
        other = second_store.complete(independent.task_id, actor="test")
        assert other.status == TaskStatus.COMPLETED
        allow_first_to_continue.set()
        completed = first.result(timeout=5)

    assert completed.status == TaskStatus.COMPLETED
    assert first_store.get(task.task_id).status == TaskStatus.COMPLETED


def test_completion_fence_blocks_an_independent_process(tmp_path):
    state_path = tmp_path / "agent-state.sqlite3"
    first_store = TaskStore(AgentStateStore(state_path))
    second_store = TaskStore(AgentStateStore(state_path))
    task = first_store.create(
        GoalContract(goal="cross-process fenced completion"),
        ScopeContext(task_id="cross-process-completion"),
        task_id="cross-process-completion",
    )
    context = multiprocessing.get_context("spawn")
    acquired = context.Event()
    resume = context.Event()
    process = context.Process(
        target=_complete_with_paused_fencing_acquire,
        args=(str(state_path), task.task_id, acquired, resume),
    )
    process.start()
    try:
        assert acquired.wait(timeout=10)
        with pytest.raises(LeaseUnavailableError):
            second_store.complete(task.task_id, actor="test")
    finally:
        resume.set()
        process.join(timeout=10)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    assert process.exitcode == 0
    assert second_store.get(task.task_id).status == TaskStatus.COMPLETED


def test_cross_process_session_bound_checkpoint_and_cancel_have_one_cas_winner(tmp_path):
    root = str(tmp_path.resolve())
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-snapshot
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-clean-publish
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-completion
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-final-publish-20261130
    state_path = tmp_path / "agent-state.sqlite3"
    tasks = TaskStore(AgentStateStore(state_path))
    goal = "fence cross-process session lifecycle writes"
    session_id = "opencode-session-cross-process"
    criteria = ("criterion one",)
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="cross-process-lifecycle", session_id=session_id),
        task_id="cross-process-lifecycle",
        actor="opencode-local",
        root=root,
    )
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    processes = [
        context.Process(
            target=_race_session_bound_checkpoint_or_cancel,
            args=(str(state_path), task.task_id, action, root, goal, session_id, criteria, barrier, results),
        )
        for action in ("checkpoint", "cancel")
    ]
    for process in processes:
        process.start()
    try:
        for process in processes:
            process.join(timeout=15)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        assert [process.exitcode for process in processes] == [0, 0]
        outcomes = sorted(results.get(timeout=3) for _ in processes)
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        results.close()

    assert outcomes == ["accepted", "conflict"]
    stored = tasks.get(task.task_id)
    assert stored is not None
    assert (stored.status is TaskStatus.CANCELLED) == (stored.checkpoint.phase != "concurrent checkpoint")
    events = tasks.state_store.events(stream_id=f"task:{task.task_id}")
    assert sum(event.kind in {"task.checkpointed", "task.transitioned"} for event in events) == 1


def test_fenced_completion_keeps_receipt_gate_and_releases_after_rejection(tmp_path, monkeypatch):
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="receipt-gated completion", acceptance_criteria=("verified",)),
        ScopeContext(task_id="receipt-gated-completion"),
        task_id="receipt-gated-completion",
<<<<<<< HEAD
<<<<<<< HEAD
    )
    original_claim = FencingLeaseStore.claim_attempt
    attempts = []

    def record_attempt(store, *args, **kwargs):
        attempt = original_claim(store, *args, **kwargs)
        attempts.append(attempt)
        return attempt

    monkeypatch.setattr(FencingLeaseStore, "claim_attempt", record_attempt)

    with pytest.raises(CompletionGateError):
        tasks.complete(task.task_id, actor="test")

    assert tasks.get(task.task_id).status != TaskStatus.COMPLETED
    with pytest.raises(CompletionGateError):
        tasks.complete(task.task_id, actor="test")
    assert tasks.get(task.task_id).status != TaskStatus.COMPLETED
    assert len(attempts) == 2
    assert attempts[1].fencing_token > attempts[0].fencing_token
    assert attempts[1].owner_id != attempts[0].owner_id


def test_fenced_completion_retry_rereads_after_unknown_response(tmp_path, monkeypatch):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="unknown completion response"),
        ScopeContext(task_id="unknown-completion-response"),
        task_id="unknown-completion-response",
    )
    original_transition = tasks.transition
    raise_after_commit = True

    def commit_then_lose_response(*args, **kwargs):
        nonlocal raise_after_commit
        result = original_transition(*args, **kwargs)
        if args[1] == TaskStatus.COMPLETED and raise_after_commit:
            raise_after_commit = False
            raise RuntimeError("completion committed but response was lost")
        return result

    monkeypatch.setattr(tasks, "transition", commit_then_lose_response)
    with pytest.raises(RuntimeError, match="response was lost"):
        tasks.complete(task.task_id, actor="test")

    assert tasks.get(task.task_id).status == TaskStatus.COMPLETED
    retried = tasks.complete(task.task_id, actor="test")
    assert retried.status == TaskStatus.COMPLETED
    assert tasks.get(task.task_id).status == TaskStatus.COMPLETED


def test_session_bound_cancel_transition_rejects_wrong_binding_atomically(tmp_path):
    root = str(tmp_path.resolve())
    _init_shared_project(root)
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    goal = "cancel only the bound OpenCode task"
    session_id = "opencode-session-cancel"
    criteria = ("criterion one", "criterion two")
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="cancel-bound", session_id=session_id),
        task_id="cancel-bound",
        actor="opencode-local",
        root=root,
    )

    with pytest.raises(ConcurrentTaskUpdateError, match="binding"):
        tasks.transition(
            task.task_id,
            TaskStatus.CANCELLED,
            reason="cancelled by OpenCode",
            actor="opencode-local",
            idempotency_key="cancel-wrong-session",
            expected_binding={"goal": goal, "session_id": "another-session"},
            expected_root=root,
            expected_criteria=criteria,
        )
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED

    cancelled = tasks.transition(
        task.task_id,
        TaskStatus.CANCELLED,
        reason="cancelled by OpenCode",
        actor="opencode-local",
        idempotency_key="cancel-bound-session",
        expected_binding={"goal": goal, "session_id": session_id},
        expected_root=root,
        expected_criteria=criteria,
    )
    assert cancelled.status is TaskStatus.CANCELLED
    retried = tasks.transition(
        task.task_id,
        TaskStatus.CANCELLED,
        reason="cancelled by OpenCode",
        actor="opencode-local",
        idempotency_key="cancel-bound-session",
        expected_binding={"goal": goal, "session_id": session_id},
        expected_root=root,
        expected_criteria=criteria,
    )
    assert retried.status is TaskStatus.CANCELLED


def test_session_bound_checkpoint_and_resume_require_exact_binding_and_root(tmp_path, monkeypatch):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = str(tmp_path.resolve())
    _init_shared_project(root)
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    goal = "keep checkpoint and resume on the bound OpenCode task"
    session_id = "opencode-session-lifecycle"
    criteria = ("criterion",)
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="bound-lifecycle", session_id=session_id),
        task_id="bound-lifecycle",
        actor="opencode-local",
        root=root,
    )
    checkpoint = TaskCheckpoint(phase="work", next_action="continue")

    with pytest.raises(ConcurrentTaskUpdateError, match="binding"):
        tasks.checkpoint(
            task.task_id, checkpoint, actor="opencode-local",
            expected_binding={"goal": goal, "session_id": "other-session"},
            expected_root=root, expected_criteria=criteria,
        )
    with pytest.raises(ConcurrentTaskUpdateError, match="root"):
        tasks.checkpoint(
            task.task_id, checkpoint, actor="opencode-local",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(tmp_path.parent), expected_criteria=criteria,
        )
    with pytest.raises(ConcurrentTaskUpdateError, match="owner"):
        tasks.checkpoint(
            task.task_id, checkpoint, actor="other-agent",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=root, expected_criteria=criteria,
        )

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=tasks))

    class Handler:
        def __init__(self):
            self.response = None

        def _agent(self):
            return "opencode-local"

        def _request_task(self, task_id, request_root):
            return tasks.get(task_id) if request_root == root else None

        def _send(self, status, body):
            self.response = (status, body)

    handler = Handler()
    checkpoint_payload = {
        "action": "checkpoint", "root": root, "task_id": task.task_id,
        "checkpoint": checkpoint.to_dict(), "expected_root": root,
        "expected_binding": {"goal": goal, "session_id": session_id},
        "expected_criteria": list(criteria), "expected_revision": task.updated_at,
        "idempotency_key": "bound-checkpoint-write",
    }
    handle_agent_state_tasks(handler, checkpoint_payload)
    assert handler.response[0] == 200
    handle_agent_state_tasks(handler, checkpoint_payload)
    assert handler.response[0] == 200
    tasks.checkpoint(task.task_id, TaskCheckpoint(phase="intervening-write"), actor="opencode-local")
    handle_agent_state_tasks(handler, {**checkpoint_payload, "idempotency_key": "stale-checkpoint-write"})
    assert handler.response[0] == 409
    assert tasks.get(task.task_id).checkpoint.phase == "intervening-write"
    assert RepoKnowledgeStore(root).get("task", task.task_id)["record"]["payload"]["checkpoint"]["phase"] == (
        "intervening-write"
    )

    active = tasks.transition(
        task.task_id, TaskStatus.ACTIVE, reason="start", actor="opencode-local",
        idempotency_key="start-bound-lifecycle",
    )
    waiting = tasks.transition(
        task.task_id, TaskStatus.WAITING, reason="wait", actor="opencode-local",
        idempotency_key="wait-bound-lifecycle",
    )
    assert active.status is TaskStatus.ACTIVE
    assert waiting.status is TaskStatus.WAITING
    with pytest.raises(ConcurrentTaskUpdateError, match="owner"):
        tasks.resume(
            task.task_id, actor="other-agent", idempotency_key="resume-wrong-owner",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=root, expected_criteria=criteria,
        )

    resume_payload = {
        "action": "resume", "root": root, "task_id": task.task_id,
        "expected_root": root,
        "expected_binding": {"goal": goal, "session_id": session_id},
        "expected_criteria": list(criteria),
        "idempotency_key": "http-resume-bound-session",
    }
    handler.response = None
    handle_agent_state_tasks(handler, {**resume_payload, "expected_root": str(tmp_path.parent)})
    assert handler.response[0] == 409
    handle_agent_state_tasks(handler, resume_payload)
    assert handler.response[0] == 200
    assert handler.response[1]["task"]["status"] == "active"
    with pytest.raises(ConcurrentTaskUpdateError, match="binding"):
        tasks.resume(
            task.task_id, actor="opencode-local", idempotency_key="resume-wrong-session",
            expected_binding={"goal": goal, "session_id": "other-session"},
            expected_root=root, expected_criteria=criteria,
        )
    with pytest.raises(ConcurrentTaskUpdateError, match="root"):
        tasks.resume(
            task.task_id, actor="opencode-local", idempotency_key="resume-wrong-root",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(tmp_path.parent), expected_criteria=criteria,
        )
    resumed = tasks.resume(
        task.task_id, actor="opencode-local", idempotency_key="resume-bound-session",
        expected_binding={"goal": goal, "session_id": session_id},
        expected_root=root, expected_criteria=criteria,
    )
    assert resumed.status is TaskStatus.ACTIVE


def test_http_task_cancel_passes_exact_binding_and_returns_conflict_for_mismatch(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    _init_shared_project(root)
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    goal = "cancel a session-bound task through HTTP"
    session_id = "opencode-http-session"
    criteria = ("one",)
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="http-cancel", session_id=session_id),
        task_id="http-cancel",
        actor="opencode-local",
        root=root,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=tasks))

    class Handler:
        def __init__(self):
            self.response = None

        def _agent(self):
            return "opencode-local"

        def _request_task(self, task_id, request_root):
            return tasks.get(task_id) if request_root == root else None

        def _send(self, status, body):
            self.response = (status, body)

    handler = Handler()
    payload = {
        "action": "transition",
        "root": root,
        "task_id": task.task_id,
        "status": "cancelled",
        "reason": "cancelled by OpenCode goal command",
        "idempotency_key": "goal-cancel-http-test",
        "expected_binding": {"goal": goal, "session_id": "wrong-session"},
        "expected_criteria": list(criteria),
    }
    handle_agent_state_tasks(handler, payload)
    assert handler.response[0] == 409
    assert handler.response[1]["error_code"] == "task_binding_conflict"
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED

    payload["expected_binding"] = {"goal": goal, "session_id": session_id}
    payload["expected_root"] = str(tmp_path.parent)
    handle_agent_state_tasks(handler, payload)
    assert handler.response[0] == 409
    assert handler.response[1]["error_code"] == "task_binding_conflict"
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED

    payload["expected_root"] = root
    handle_agent_state_tasks(handler, payload)
    assert handler.response[0] == 200
    assert handler.response[1]["task"]["status"] == "cancelled"


def test_competing_complete_calls_use_compare_and_set(tmp_path):
>>>>>>> codex/pr9-v4-clean-publish
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
        GoalContract(goal="receipt-gated completion", acceptance_criteria=("verified",)),
        ScopeContext(task_id="receipt-gated-completion"),
        task_id="receipt-gated-completion",
    )
    original_claim = FencingLeaseStore.claim_attempt
    attempts = []
=======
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
>>>>>>> origin/feat/verified-execution-engine
=======
        GoalContract(goal="receipt-gated completion", acceptance_criteria=("verified",)),
        ScopeContext(task_id="receipt-gated-completion"),
        task_id="receipt-gated-completion",
    )
    original_claim = FencingLeaseStore.claim_attempt
    attempts = []
>>>>>>> codex/pr9-v4-snapshot
=======
    )
    original_claim = FencingLeaseStore.claim_attempt
    attempts = []
>>>>>>> codex/pr9-v4-completion
=======
    )
    original_claim = FencingLeaseStore.claim_attempt
    attempts = []
>>>>>>> codex/pr9-v4-final-publish-20261130

    def record_attempt(store, *args, **kwargs):
        attempt = original_claim(store, *args, **kwargs)
        attempts.append(attempt)
        return attempt

    monkeypatch.setattr(FencingLeaseStore, "claim_attempt", record_attempt)

    with pytest.raises(CompletionGateError):
        tasks.complete(task.task_id, actor="test")

    assert tasks.get(task.task_id).status != TaskStatus.COMPLETED
    with pytest.raises(CompletionGateError):
        tasks.complete(task.task_id, actor="test")
    assert tasks.get(task.task_id).status != TaskStatus.COMPLETED
    assert len(attempts) == 2
    assert attempts[1].fencing_token > attempts[0].fencing_token
    assert attempts[1].owner_id != attempts[0].owner_id


def test_fenced_completion_retry_rereads_after_unknown_response(tmp_path, monkeypatch):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task = tasks.create(
        GoalContract(goal="unknown completion response"),
        ScopeContext(task_id="unknown-completion-response"),
        task_id="unknown-completion-response",
    )
    original_transition = tasks.transition
    raise_after_commit = True

    def commit_then_lose_response(*args, **kwargs):
        nonlocal raise_after_commit
        result = original_transition(*args, **kwargs)
        if args[1] == TaskStatus.COMPLETED and raise_after_commit:
            raise_after_commit = False
            raise RuntimeError("completion committed but response was lost")
        return result

    monkeypatch.setattr(tasks, "transition", commit_then_lose_response)
    with pytest.raises(RuntimeError, match="response was lost"):
        tasks.complete(task.task_id, actor="test")

    assert tasks.get(task.task_id).status == TaskStatus.COMPLETED
    retried = tasks.complete(task.task_id, actor="test")
    assert retried.status == TaskStatus.COMPLETED
    assert tasks.get(task.task_id).status == TaskStatus.COMPLETED


def test_session_bound_cancel_transition_rejects_wrong_binding_atomically(tmp_path):
    root = str(tmp_path.resolve())
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-snapshot
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-completion
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-final-publish-20261130
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    goal = "cancel only the bound OpenCode task"
    session_id = "opencode-session-cancel"
    criteria = ("criterion one", "criterion two")
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="cancel-bound", session_id=session_id),
        task_id="cancel-bound",
        actor="opencode-local",
        root=root,
    )

    with pytest.raises(ConcurrentTaskUpdateError, match="binding"):
        tasks.transition(
            task.task_id,
            TaskStatus.CANCELLED,
            reason="cancelled by OpenCode",
            actor="opencode-local",
            idempotency_key="cancel-wrong-session",
            expected_binding={"goal": goal, "session_id": "another-session"},
            expected_root=root,
            expected_criteria=criteria,
        )
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED

    cancelled = tasks.transition(
        task.task_id,
        TaskStatus.CANCELLED,
        reason="cancelled by OpenCode",
        actor="opencode-local",
        idempotency_key="cancel-bound-session",
        expected_binding={"goal": goal, "session_id": session_id},
        expected_root=root,
        expected_criteria=criteria,
    )
    assert cancelled.status is TaskStatus.CANCELLED
    retried = tasks.transition(
        task.task_id,
        TaskStatus.CANCELLED,
        reason="cancelled by OpenCode",
        actor="opencode-local",
        idempotency_key="cancel-bound-session",
        expected_binding={"goal": goal, "session_id": session_id},
        expected_root=root,
        expected_criteria=criteria,
    )
    assert retried.status is TaskStatus.CANCELLED


def test_session_bound_checkpoint_and_resume_require_exact_binding_and_root(tmp_path, monkeypatch):
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    root = str(tmp_path.resolve())
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = str(tmp_path.resolve())
    _init_shared_project(root)
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    goal = "keep checkpoint and resume on the bound OpenCode task"
    session_id = "opencode-session-lifecycle"
    criteria = ("criterion",)
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="bound-lifecycle", session_id=session_id),
        task_id="bound-lifecycle",
        actor="opencode-local",
        root=root,
    )
    checkpoint = TaskCheckpoint(phase="work", next_action="continue")

    with pytest.raises(ConcurrentTaskUpdateError, match="binding"):
        tasks.checkpoint(
            task.task_id, checkpoint, actor="opencode-local",
            expected_binding={"goal": goal, "session_id": "other-session"},
            expected_root=root, expected_criteria=criteria,
        )
    with pytest.raises(ConcurrentTaskUpdateError, match="root"):
        tasks.checkpoint(
            task.task_id, checkpoint, actor="opencode-local",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(tmp_path.parent), expected_criteria=criteria,
        )
    with pytest.raises(ConcurrentTaskUpdateError, match="owner"):
        tasks.checkpoint(
            task.task_id, checkpoint, actor="other-agent",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=root, expected_criteria=criteria,
        )

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=tasks))

    class Handler:
        def __init__(self):
            self.response = None

        def _agent(self):
            return "opencode-local"

        def _request_task(self, task_id, request_root):
            return tasks.get(task_id) if request_root == root else None

        def _send(self, status, body):
            self.response = (status, body)

    handler = Handler()
    checkpoint_payload = {
        "action": "checkpoint", "root": root, "task_id": task.task_id,
        "checkpoint": checkpoint.to_dict(), "expected_root": root,
        "expected_binding": {"goal": goal, "session_id": session_id},
        "expected_criteria": list(criteria), "expected_revision": task.updated_at,
        "idempotency_key": "bound-checkpoint-write",
    }
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    handle_agent_state_tasks(handler, {
        "action": "checkpoint", "root": root, "task_id": task.task_id,
        "checkpoint": checkpoint.to_dict(), "expected_revision": task.updated_at,
        "idempotency_key": "unbound-checkpoint-write",
    })
    assert handler.response[0] == 409
    assert tasks.get(task.task_id).checkpoint == task.checkpoint
    missing_revision = {**checkpoint_payload, "idempotency_key": "missing-revision-checkpoint"}
    missing_revision.pop("expected_revision")
    handle_agent_state_tasks(handler, missing_revision)
    assert handler.response[0] == 409
    missing_checkpoint_key = {**checkpoint_payload, "idempotency_key": ""}
    handle_agent_state_tasks(handler, missing_checkpoint_key)
    assert handler.response[0] == 409
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    handle_agent_state_tasks(handler, checkpoint_payload)
    assert handler.response[0] == 200
    handle_agent_state_tasks(handler, checkpoint_payload)
    assert handler.response[0] == 200
    tasks.checkpoint(task.task_id, TaskCheckpoint(phase="intervening-write"), actor="opencode-local")
    handle_agent_state_tasks(handler, {**checkpoint_payload, "idempotency_key": "stale-checkpoint-write"})
    assert handler.response[0] == 409
    assert tasks.get(task.task_id).checkpoint.phase == "intervening-write"
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    assert RepoKnowledgeStore(root).get("task", task.task_id)["record"]["payload"]["checkpoint"]["phase"] == (
        "intervening-write"
    )
>>>>>>> codex/pr9-v4-snapshot
=======
    assert RepoKnowledgeStore(root).get("task", task.task_id)["record"]["payload"]["checkpoint"]["phase"] == (
        "intervening-write"
    )
>>>>>>> codex/pr9-v4-completion
=======
    assert RepoKnowledgeStore(root).get("task", task.task_id)["record"]["payload"]["checkpoint"]["phase"] == (
        "intervening-write"
    )
>>>>>>> codex/pr9-v4-final-publish-20261130

    active = tasks.transition(
        task.task_id, TaskStatus.ACTIVE, reason="start", actor="opencode-local",
        idempotency_key="start-bound-lifecycle",
    )
    waiting = tasks.transition(
        task.task_id, TaskStatus.WAITING, reason="wait", actor="opencode-local",
        idempotency_key="wait-bound-lifecycle",
    )
    assert active.status is TaskStatus.ACTIVE
    assert waiting.status is TaskStatus.WAITING
    with pytest.raises(ConcurrentTaskUpdateError, match="owner"):
        tasks.resume(
            task.task_id, actor="other-agent", idempotency_key="resume-wrong-owner",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=root, expected_criteria=criteria,
        )

    resume_payload = {
        "action": "resume", "root": root, "task_id": task.task_id,
        "expected_root": root,
        "expected_binding": {"goal": goal, "session_id": session_id},
        "expected_criteria": list(criteria),
        "idempotency_key": "http-resume-bound-session",
    }
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    handle_agent_state_tasks(handler, {
        "action": "resume", "root": root, "task_id": task.task_id,
        "idempotency_key": "http-resume-missing-binding",
    })
    assert handler.response[0] == 409
    assert tasks.get(task.task_id).status is TaskStatus.WAITING
    handle_agent_state_tasks(handler, {**resume_payload, "idempotency_key": ""})
    assert handler.response[0] == 409
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    handler.response = None
    handle_agent_state_tasks(handler, {**resume_payload, "expected_root": str(tmp_path.parent)})
    assert handler.response[0] == 409
    handle_agent_state_tasks(handler, resume_payload)
    assert handler.response[0] == 200
    assert handler.response[1]["task"]["status"] == "active"
    with pytest.raises(ConcurrentTaskUpdateError, match="binding"):
        tasks.resume(
            task.task_id, actor="opencode-local", idempotency_key="resume-wrong-session",
            expected_binding={"goal": goal, "session_id": "other-session"},
            expected_root=root, expected_criteria=criteria,
        )
    with pytest.raises(ConcurrentTaskUpdateError, match="root"):
        tasks.resume(
            task.task_id, actor="opencode-local", idempotency_key="resume-wrong-root",
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(tmp_path.parent), expected_criteria=criteria,
        )
    resumed = tasks.resume(
        task.task_id, actor="opencode-local", idempotency_key="resume-bound-session",
        expected_binding={"goal": goal, "session_id": session_id},
        expected_root=root, expected_criteria=criteria,
    )
    assert resumed.status is TaskStatus.ACTIVE


def test_http_task_cancel_passes_exact_binding_and_returns_conflict_for_mismatch(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-snapshot
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-completion
=======
    _init_shared_project(root)
>>>>>>> codex/pr9-v4-final-publish-20261130
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    goal = "cancel a session-bound task through HTTP"
    session_id = "opencode-http-session"
    criteria = ("one",)
    task = tasks.create(
        GoalContract(goal=goal, acceptance_criteria=criteria),
        ScopeContext(repository_id=root, task_id="http-cancel", session_id=session_id),
        task_id="http-cancel",
        actor="opencode-local",
        root=root,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=tasks))

    class Handler:
        def __init__(self):
            self.response = None

        def _agent(self):
            return "opencode-local"

        def _request_task(self, task_id, request_root):
            return tasks.get(task_id) if request_root == root else None

        def _send(self, status, body):
            self.response = (status, body)

    handler = Handler()
    payload = {
        "action": "transition",
        "root": root,
        "task_id": task.task_id,
        "status": "cancelled",
        "reason": "cancelled by OpenCode goal command",
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        "expected_root": root,
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        "idempotency_key": "goal-cancel-http-test",
        "expected_binding": {"goal": goal, "session_id": "wrong-session"},
        "expected_criteria": list(criteria),
    }
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    unbound_payload = {
        key: value for key, value in payload.items()
        if key not in {"expected_binding", "expected_criteria"}
    }
    handle_agent_state_tasks(handler, unbound_payload)
    assert handler.response[0] == 409
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED
    unkeyed_payload = {
        **payload,
        "expected_binding": {"goal": goal, "session_id": session_id},
        "idempotency_key": "",
    }
    handle_agent_state_tasks(handler, unkeyed_payload)
    assert handler.response[0] == 409
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    handle_agent_state_tasks(handler, payload)
    assert handler.response[0] == 409
    assert handler.response[1]["error_code"] == "task_binding_conflict"
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED

    payload["expected_binding"] = {"goal": goal, "session_id": session_id}
    payload["expected_root"] = str(tmp_path.parent)
    handle_agent_state_tasks(handler, payload)
    assert handler.response[0] == 409
    assert handler.response[1]["error_code"] == "task_binding_conflict"
    assert tasks.get(task.task_id).status is TaskStatus.PLANNED

    payload["expected_root"] = root
    handle_agent_state_tasks(handler, payload)
    assert handler.response[0] == 200
    assert handler.response[1]["task"]["status"] == "cancelled"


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
