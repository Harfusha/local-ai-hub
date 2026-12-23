from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.agent_fixture_support import bootstrap_project

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import (
    CompletionGateError,
    GoalContract,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.verification_rules import complete_task_with_project_rules


def _waiver_contract() -> GoalContract:
    return GoalContract(
        goal="Example",
        acceptance_criteria=("tests pass",),
        slo_profile={"verified_execution": {
            "version": 1,
            "units": {"tests pass": {"evidence_type": "test"}},
        }},
    )


def test_routine_completion_without_verified_execution_needs_no_receipts(tmp_path: Path) -> None:
    store = TaskStore(AgentStateStore(str(tmp_path / "agent_state.sqlite")))
    task = store.create(
        GoalContract(goal="Routine task", acceptance_criteria=("work recorded",)),
        ScopeContext(repository_id="example"),
    )

    completed = store.complete(task.task_id, actor=task.owner)

    assert completed.status is TaskStatus.COMPLETED
    assert completed.verification_receipts == {}


def test_completion_requires_explicit_operator_waiver(tmp_path: Path) -> None:
    bootstrap_project(tmp_path)
    store = TaskStore(AgentStateStore(str(tmp_path / "agent_state.sqlite")))
    task = store.create(
        _waiver_contract(),
        ScopeContext(repository_id="example"),
        repo_root=str(tmp_path),
    )
    VerificationStore(
        store.state_store,
        task_store=store,
        artifact_store=ArtifactStore(tmp_path / "artifacts"),
    )
    with pytest.raises(CompletionGateError):
        store.complete(task.task_id)

    completed = store.complete(
        task.task_id,
        actor=task.owner,
        idempotency_key="waiver-1",
        operator_waiver={"consent": True, "reason": "User explicitly requested closure without receipts"},
    )
    assert completed.status is TaskStatus.COMPLETED
    assert completed.verification_receipts == {}
    waiver = completed.checkpoint.state_data["completion_waiver"]
    assert waiver["reason"] == "User explicitly requested closure without receipts"
    assert waiver["unverified_criteria"] == ["tests pass"]
    repeated = store.complete(
        task.task_id, actor=task.owner,
        idempotency_key="waiver-1",
        operator_waiver={"consent": True, "reason": "User explicitly requested closure without receipts"},
    )
    assert repeated.status is TaskStatus.COMPLETED


@pytest.mark.parametrize("waiver", [None, {}, {"consent": False, "reason": "x"}, {"consent": True, "reason": " "}])
def test_completion_rejects_invalid_waiver(tmp_path: Path, waiver: object) -> None:
    bootstrap_project(tmp_path)
    store = TaskStore(AgentStateStore(str(tmp_path / "agent_state.sqlite")))
    task = store.create(
        _waiver_contract(),
        ScopeContext(repository_id="example"),
        repo_root=str(tmp_path),
    )
    with pytest.raises((ValueError, CompletionGateError)):
        store.complete(task.task_id, actor=task.owner, operator_waiver=waiver)
    assert store.get(task.task_id).status is not TaskStatus.COMPLETED


def test_project_completion_preserves_unverified_result(tmp_path: Path) -> None:
    bootstrap_project(tmp_path)
    store = TaskStore(AgentStateStore(str(tmp_path / "agent_state.sqlite")))
    verification = VerificationStore(
        store.state_store,
        task_store=store,
        artifact_store=ArtifactStore(tmp_path / "artifacts"),
    )
    store.set_verification_store(verification)
    task = store.create(
        _waiver_contract(),
        ScopeContext(repository_id="example"),
        repo_root=str(tmp_path),
    )
    completed = complete_task_with_project_rules(
        store, verification, task.task_id, root=tmp_path, state_dir=tmp_path,
        current_revision="revision", actor=task.owner,
        operator_waiver={"consent": True, "reason": "Explicit request"},
    )
    assert completed.status is TaskStatus.COMPLETED
    assert completed.verification_receipts == {}
    assert verification.completion(task.task_id).complete is False


def test_project_completion_rejects_migrated_empty_contract_before_preflight(
    tmp_path: Path,
) -> None:
    task = SimpleNamespace(
        task_id="legacy-task", owner="owner", contract=GoalContract(goal="migrated empty contract"),
        context=ScopeContext(repository_id="example"),
        checkpoint=SimpleNamespace(state_data={}), verification_receipts={}, lease_id="", created_at=1.0,
    )
    preflight_calls = 0

    def track_preflight(*args, **kwargs):
        nonlocal preflight_calls
        preflight_calls += 1

    def reject_complete(*_args, **_kwargs):
        raise CompletionGateError("criteria required")

    created_event = SimpleNamespace(
        kind="task.created",
        payload={"task_id": task.task_id, "checkpoint": {"state_data": {"repo_root": str(tmp_path)}}},
    )
    store = SimpleNamespace(
        state_store=SimpleNamespace(events=lambda **_kwargs: [created_event]),
        get=lambda _task_id: task,
        _validate_memory_audit=lambda _task, **_kwargs: None,
        _completion_content_snapshot=lambda _task: None,
        preflight_completion_response_budget=track_preflight,
        complete=reject_complete,
    )
    verification = SimpleNamespace(task_store=store)
    with pytest.raises(CompletionGateError):
        complete_task_with_project_rules(
            store, verification, task.task_id, root=tmp_path, state_dir=tmp_path,
            current_revision="revision", actor=task.owner,
        )
    assert preflight_calls == 0


def test_mcp_forwards_explicit_waiver(monkeypatch: pytest.MonkeyPatch) -> None:
    from local_ai_hub import mcp_server

    observed = {}

    def coord(**kwargs):
        observed.update(kwargs)
        return {"success": True}

    monkeypatch.setattr(mcp_server.CLIENT, "coord", coord)
    waiver = {"consent": True, "reason": "Explicit user instruction"}
    mcp_server.local_ai_coord(action="task_complete", task_id="t1", operator_waiver=waiver)
    assert observed["operator_waiver"] == waiver


def test_completion_verifier_rejects_pending_fenced_work_even_with_waiver(tmp_path: Path) -> None:
    bootstrap_project(tmp_path)
    store = TaskStore(AgentStateStore(str(tmp_path / "agent_state.sqlite")))
    task = store.create(
        _waiver_contract(),
        ScopeContext(repository_id="example"), repo_root=str(tmp_path),
    )
    # Internal verifier fixture only: public checkpoint rejects this server-managed key.
    pending = replace(task, checkpoint=replace(
        task.checkpoint,
        state_data={**task.checkpoint.state_data, "_pending_fenced_work": {"work_id": "w1"}},
    ))
    with pytest.raises(CompletionGateError, match="fenced work"):
        store._verify_completion(
            pending, _operator_waiver={"consent": True, "reason": "operator review"}
        )
