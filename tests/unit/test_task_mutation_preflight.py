from __future__ import annotations

import asyncio
import json
<<<<<<< HEAD
import subprocess
=======
import uuid
>>>>>>> codex/pr9-v4-final-publish-20261130
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import agent_tasks as agent_tasks_module
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_tasks import (
    CheckpointResponseBudgetError,
    CompletionGateError,
    GoalContract,
    TaskCheckpoint,
    TaskStatus,
    TaskStore,
    TaskWorktreeError,
)


def _activate_coord(monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    snapshot = OperationalModeSnapshot("active", 1, None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _state_dir: snapshot)


def _contract() -> GoalContract:
    return GoalContract(
<<<<<<< HEAD
<<<<<<< HEAD
        goal="preflight task", acceptance_criteria=("preflight check",), scope=AgentScope.TASK,
        slo_profile={"verified_execution": {
            "version": 1, "units": {"preflight check": {"evidence_type": "source_review"}},
        }},
    )


def _record_completion_receipt(store: TaskStore, task) -> None:
    from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore

    receipt = VerificationReceipt.create(
        task.task_id, "preflight check", owner=task.owner,
        evidence_id="fixture-source-review", evidence_type="source_review",
    )
    VerificationStore(store.state_store, task_store=store).record(receipt)
=======
        goal="preflight task", acceptance_criteria=("complete preflight task",), scope=AgentScope.TASK,
    )
>>>>>>> codex/pr9-v4-completion
=======
        goal="preflight task",
        acceptance_criteria=("Focused preflight check passes",),
        scope=AgentScope.TASK,
    )
>>>>>>> codex/pr9-v4-final-publish-20261130


def _memory(*, task_id: str = "", root: str = "", coordination_id: str = "") -> dict[str, object]:
    return {
        "schema_version": 2,
        "context": {
            "root": root,
            "coordination_id": coordination_id,
            "task_id": task_id,
            "session_id": "",
            "clone_id": "",
            "worktree_id": "",
            "branch": "",
        },
        "instruction": "Use task memory carefully",
        "items": [{"id": "memory-1", "content": "grounded fact", "origin": "memory_store"}],
        "warnings": [],
        "estimated_tokens": 8,
    }


def _store(tmp_path) -> TaskStore:
<<<<<<< HEAD
    control = tmp_path / ".local-ai-hub"
    control.mkdir(exist_ok=True)
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "--quiet"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", ".local-ai-hub"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, capture_output=True)
=======
    project_dir = tmp_path / ".local-ai-hub"
    project_dir.mkdir(exist_ok=True)
    project_manifest = project_dir / "project.json"
    if not project_manifest.is_file():
        project_manifest.write_text(
            json.dumps({
                "schema_version": 1,
                "project_id": str(uuid.uuid5(uuid.NAMESPACE_URL, str(tmp_path.resolve()))),
                "mode": "shared",
            }),
            encoding="utf-8",
        )
>>>>>>> codex/pr9-v4-final-publish-20261130
    return TaskStore(AgentStateStore(tmp_path / "agent-state.sqlite3"))


def _mock_auto_worktree(monkeypatch, tmp_path):
    from local_ai_hub import git_worktrees, process_utils

    def prepare(root, *, branch_name, task_id, owner, created_at, ttl_seconds, expires_at, **kwargs):
        metadata = {
            "success": True,
            "lease_id": "lease_000000000001",
            "worktree_id": "worktree_000000000001",
            "worktree_path": str(tmp_path / "scheduled-worktree"),
            "branch": branch_name,
            "base_commit": "a" * 40,
            "repo_root": str(tmp_path.resolve()),
            "task_id": task_id,
            "owner": owner,
            "created_at": created_at,
            "ttl_seconds": ttl_seconds,
            "expires_at": expires_at,
            "creator_pid": 1,
            "creator_creation_identity": 2,
            "creator_creation_identity_type": "test",
            "creator_executable": "python.exe",
        }
        return SimpleNamespace(
            repo_root=str(tmp_path.resolve()), ttl_seconds=ttl_seconds, expires_at=expires_at,
            response_metadata=lambda: metadata,
        )

    monkeypatch.setattr(git_worktrees, "prepare_git_worktree", prepare)
    monkeypatch.setattr(
        git_worktrees, "create_git_worktree", lambda *args, prepared_plan, **kwargs: prepared_plan.response_metadata(),
    )


def _record_completion_receipt(store: TaskStore, task_id: str) -> None:
    from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore

    task = store.get(task_id)
    assert task is not None
    criterion = task.contract.acceptance_criteria[0]
    receipt = VerificationReceipt.create(
        task_id, criterion, evidence_id="cleanup-test-evidence", owner=task.owner,
        evidence_type="source_review",
    )
    VerificationStore(store.state_store, task_store=store).record(receipt)


def test_create_preflights_memory_before_task_persistence(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 129)
    commits = []
    monkeypatch.setattr(store, "_commit_create", lambda *args, **kwargs: commits.append(args))

    with pytest.raises(CheckpointResponseBudgetError):
        store.create(
            _contract(), ScopeContext(), task_id="create-budget", response_budget_tokens=128,
        )

    assert commits == []
    assert store.state_store.event_page("task:create-budget")["last_seq"] == 0


def test_create_persists_when_full_memory_response_fits(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 64)

    task = store.create(
        _contract(), ScopeContext(), task_id="create-budget-fit", response_budget_tokens=128,
    )

    assert task.checkpoint.state_data["memory_context"] == _memory(task_id=task.task_id)
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == 1


@pytest.mark.parametrize("blockers", [(), ("pending review",)])
def test_checkpoint_store_roundtrip_preserves_fields_at_mcp_wire(tmp_path, monkeypatch, blockers):
    from local_ai_hub import mcp_server

    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **_k: _memory(task_id=task_id))
    task = store.create(_contract(), ScopeContext(), task_id="checkpoint-wire-roundtrip")
    checkpoint = TaskCheckpoint(
        phase="verification", next_action="inspect result", affected_paths=("README.md",),
        evidence_ids=("synthetic-evidence",), blockers=blockers,
        state_data={"memory_audit": {"not_used_reason": "Synthetic fixture"}, "marker": "kept"},
    )
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]
    oversized = replace(checkpoint, state_data={**checkpoint.state_data, "marker": "x" * 4000})
    with pytest.raises(CheckpointResponseBudgetError):
        store.checkpoint(task.task_id, oversized, actor=task.owner, response_budget_tokens=512)
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq
    assert "marker" not in store.get(task.task_id).checkpoint.state_data

    store.checkpoint(task.task_id, checkpoint, actor=task.owner, response_budget_tokens=8192)
    stored = store.get(task.task_id)
    _, wire = mcp_server._mcp_budget_payload(
        "local_ai_coord", {"action": "task_get", "max_response_tokens": 8192},
        {"success": True, "task": stored.to_dict()},
    )
    actual = wire["task"]["checkpoint"]
    assert actual["phase"] == checkpoint.phase
    assert actual["next_action"] == checkpoint.next_action
    assert actual["affected_paths"] == list(checkpoint.affected_paths)
    assert actual["evidence_ids"] == list(checkpoint.evidence_ids)
    assert actual.get("blockers") == list(checkpoint.blockers), actual
    assert actual["state_data"]["marker"] == "kept"
    assert actual["state_data"]["memory_context"]["context"]["task_id"] == task.task_id


@pytest.mark.parametrize("blockers", [[], ["synthetic blocker"]])
def test_registered_mcp_checkpoint_roundtrip_with_real_store(tmp_path, monkeypatch, blockers):
    from local_ai_hub import mcp_server

    _activate_coord(monkeypatch)
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **_k: _memory(task_id=task_id))
    task = store.create(_contract(), ScopeContext(), task_id="registered-wire-roundtrip")

    class StoreTransport:
        def coord(self, **kwargs):
            if kwargs["action"] == "task_checkpoint":
                updated = store.checkpoint(
                    task.task_id, TaskCheckpoint.from_dict(kwargs["checkpoint"]),
                    actor=task.owner, response_budget_tokens=kwargs.get("response_budget_tokens"),
                )
            elif kwargs["action"] == "task_get":
                updated = store.get(task.task_id)
            else:
                raise AssertionError(kwargs["action"])
            return {"success": True, "task": updated.to_dict()}

    monkeypatch.setattr(mcp_server, "CLIENT", StoreTransport())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    checkpoint = {
        "phase": "verification", "next_action": "read back", "affected_paths": ["README.md"],
        "evidence_ids": ["synthetic-evidence"], "blockers": blockers,
        "state_data": {"marker": "case122"},
    }

    def call(action, **fields):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": action, "root": str(tmp_path), "task_id": task.task_id,
            "max_response_tokens": 8192, **fields,
        }))
        contents = result[0] if isinstance(result, tuple) else result
        visible = json.loads(next(item.text for item in contents if item.type == "text"))
        structured = result[1] if isinstance(result, tuple) else visible
        return visible, structured

    accepted, _ = call("task_checkpoint", checkpoint=checkpoint)
    assert accepted["success"] is True
    visible, structured = call("task_get")
    for response in (visible, structured):
        assert response["success"] is True
        actual = response["task"]["checkpoint"]
        for key in ("phase", "next_action", "affected_paths", "evidence_ids", "blockers"):
            assert actual[key] == checkpoint[key]
        assert actual["state_data"]["marker"] == checkpoint["state_data"]["marker"]
        assert actual["state_data"]["memory_audit_pending"] is True


def test_registered_mcp_task_list_sanitizes_private_state_without_memory(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server

    _activate_coord(monkeypatch)

    class StoreTransport:
        def coord(self, **kwargs):
            assert kwargs["action"] == "task_list"
            return {"success": True, "tasks": [{
                "task_id": "synthetic-list-task", "checkpoint": {
                    "blockers": [], "state_data": {
                        "marker": "visible", "_pending_fenced_work": {"attempt_token": "secret-fence"},
                        "memory_audit_history": [{"private": "secret-history"}],
                    },
                },
            }], "has_more": True, "next_offset": 1}

    monkeypatch.setattr(mcp_server, "CLIENT", StoreTransport())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "task_list", "root": str(tmp_path), "limit": 20, "max_response_tokens": 8192,
    }))
    contents = result[0] if isinstance(result, tuple) else result
    visible = json.loads(next(item.text for item in contents if item.type == "text"))
    structured = result[1] if isinstance(result, tuple) else visible
    for response in (visible, structured):
        assert "secret-fence" not in json.dumps(response)
        assert "secret-history" not in json.dumps(response)
        assert response["has_more"] is True and response["next_offset"] == 1
        checkpoint = response["tasks"][0]["checkpoint"]
        assert checkpoint["blockers"] == []
        assert checkpoint["state_data"]["marker"] == "visible"
        assert "state_data_omitted" not in checkpoint


def test_registered_mcp_task_list_rejects_budget_too_small_without_dropping_tasks(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server

    _activate_coord(monkeypatch)

    class StoreTransport:
        def coord(self, **kwargs):
            assert kwargs["action"] == "task_list"
            return {"success": True, "tasks": [{
                "task_id": "large-task", "checkpoint": {
                    "blockers": [], "state_data": {"marker": "x" * 10000},
                },
            }], "has_more": True, "next_offset": 1}

    monkeypatch.setattr(mcp_server, "CLIENT", StoreTransport())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "task_list", "root": str(tmp_path), "limit": 20, "max_response_tokens": 512,
    }))
    contents = result[0] if isinstance(result, tuple) else result
    visible = json.loads(next(item.text for item in contents if item.type == "text"))
    structured = result[1] if isinstance(result, tuple) else visible
    for response in (visible, structured):
        assert response["success"] is True
        assert response["partial"] is True
        assert response["tasks"][0]["task_id"] == "large-task"
        assert response["next_offset"] == 1


def test_task_without_memory_context_still_preflights_full_response_budget(tmp_path, monkeypatch):
    store = _store(tmp_path)
    task = store.create(_contract(), ScopeContext(), task_id="no-memory-budget")
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]
    measured = []

    def over_budget(payload, requested):
        measured.append((payload, requested))
        return requested + 1

    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", over_budget)

    with pytest.raises(CheckpointResponseBudgetError):
        store.transition(
            task.task_id, TaskStatus.ACTIVE, reason="activate", actor=task.owner,
            idempotency_key="no-memory-budget-transition", response_budget_tokens=128,
        )

    assert len(measured) == 1
    assert measured[0][0]["task"]["task_id"] == task.task_id
    assert measured[0][1] == 128
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


def test_malformed_memory_audit_still_rejects_checkpoint_before_persistence(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    task = store.create(_contract(), ScopeContext(), task_id="invalid-memory-audit")
    invalid_checkpoint = TaskCheckpoint(state_data={
        "memory_context": _memory(task_id=task.task_id),
        "memory_audit": {"used_ids": ["missing-memory-id"]},
    })

    with pytest.raises(CompletionGateError, match="references unavailable memory IDs"):
        store.checkpoint(
            task.task_id, invalid_checkpoint, actor=task.owner,
            idempotency_key="invalid-audit", response_budget_tokens=128,
        )

    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == 1
    assert "memory_audit" not in store.get(task.task_id).checkpoint.state_data


def test_auto_worktree_create_preflights_before_git_mutation(tmp_path, monkeypatch):
    from local_ai_hub import git_worktrees, process_utils

    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    plan = SimpleNamespace(
        repo_root=str(tmp_path.resolve()),
        ttl_seconds=3600.0,
        expires_at=9999999999.0,
        response_metadata=lambda: {"success": True, "worktree_id": "worktree_000000000000"},
    )
    monkeypatch.setattr(git_worktrees, "prepare_git_worktree", lambda *args, **kwargs: plan)
    create_calls = []
    monkeypatch.setattr(git_worktrees, "create_git_worktree", lambda *args, **kwargs: create_calls.append(args))
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 129)
    commits = []
    monkeypatch.setattr(store, "_commit_create", lambda *args, **kwargs: commits.append(args))

    with pytest.raises(CheckpointResponseBudgetError):
        store.create(
            _contract(), ScopeContext(repository_id="auto-create-budget-coordination"), task_id="auto-create-budget",
            auto_worktree=True, repo_root=str(tmp_path.resolve()), response_budget_tokens=128,
        )

    assert create_calls == []
    assert commits == []


def test_auto_worktree_create_consumes_preflighted_plan_after_budget_fits(tmp_path, monkeypatch):
    from local_ai_hub import git_worktrees, process_utils

    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **_k: _memory(task_id=task_id, root=str(tmp_path.resolve())))
    plan = SimpleNamespace(
        repo_root=str(tmp_path.resolve()), ttl_seconds=3600.0, expires_at=9999999999.0,
        response_metadata=lambda: {"success": True, "worktree_id": "worktree_000000000000"},
    )
    monkeypatch.setattr(git_worktrees, "prepare_git_worktree", lambda *args, **kwargs: plan)
    create_calls = []

    def create(*args, **kwargs):
        create_calls.append((args, kwargs))
        return plan.response_metadata()

    monkeypatch.setattr(git_worktrees, "create_git_worktree", create)
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 64)

    task = store.create(
        _contract(), ScopeContext(repository_id="auto-create-fit-coordination"), task_id="auto-create-fit",
        auto_worktree=True, repo_root=str(tmp_path.resolve()), response_budget_tokens=128,
    )

    assert task.checkpoint.state_data["worktree"] == plan.response_metadata()
    assert len(create_calls) == 1
    assert create_calls[0][1]["prepared_plan"] is plan


def test_auto_worktree_preparation_failure_fails_closed_before_task_write(tmp_path, monkeypatch):
    from local_ai_hub import git_worktrees, process_utils

    store = _store(tmp_path)
    monkeypatch.setattr(
        git_worktrees,
        "prepare_git_worktree",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("invalid repository")),
    )
    commits = []
    monkeypatch.setattr(store, "_commit_create", lambda *args, **kwargs: commits.append(args))

    with pytest.raises(TaskWorktreeError) as raised:
        store.create(
            _contract(), ScopeContext(), task_id="auto-create-prepare-fail", auto_worktree=True,
            repo_root=str(tmp_path.resolve()),
        )

    assert raised.value.mutation_applied is False
    assert raised.value.operation_not_started is True
    assert raised.value.outcome_unknown is False
    assert commits == []


def test_auto_worktree_git_failure_keeps_started_operation_unknown(tmp_path, monkeypatch):
    from local_ai_hub import git_worktrees, process_utils

    store = _store(tmp_path)
    plan = SimpleNamespace(
        repo_root=str(tmp_path.resolve()), ttl_seconds=3600.0, expires_at=9999999999.0,
        response_metadata=lambda: {"success": True, "worktree_id": "worktree_000000000000"},
    )
    monkeypatch.setattr(git_worktrees, "prepare_git_worktree", lambda *args, **kwargs: plan)
    monkeypatch.setattr(git_worktrees, "create_git_worktree", lambda *args, **kwargs: {
        "success": False, "error": "git invocation timed out", "mutation_applied": None,
        "operation_not_started": False, "outcome_unknown": True,
    })
    commits = []
    monkeypatch.setattr(store, "_commit_create", lambda *args, **kwargs: commits.append(args))

    with pytest.raises(TaskWorktreeError) as raised:
        store.create(
            _contract(), ScopeContext(repository_id="auto-create-git-fail-coordination"), task_id="auto-create-git-fail",
            auto_worktree=True, repo_root=str(tmp_path.resolve()),
        )

    assert raised.value.mutation_applied is None
    assert raised.value.operation_not_started is False
    assert raised.value.outcome_unknown is True
    assert commits == []


def test_completion_returns_scheduled_worktree_cleanup_without_postcommit_write(tmp_path, monkeypatch):
    store = _store(tmp_path)
    _mock_auto_worktree(monkeypatch, tmp_path)
<<<<<<< HEAD
=======
    monkeypatch.setattr(store, "_publish_project_task_update", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(store, "_verify_completion", lambda _task, *, _waive_receipts=False: None)
>>>>>>> codex/pr9-v4-final-publish-20261130
    created = store.create(
        _contract(), ScopeContext(repository_id="complete-cleanup-coordination"),
        task_id="complete-scheduled-cleanup", auto_worktree=True, repo_root=str(tmp_path.resolve()),
    )
<<<<<<< HEAD
    _record_completion_receipt(store, created)
=======
    _record_completion_receipt(store, created.task_id)
>>>>>>> codex/pr9-v4-final-publish-20261130
    cleanup_calls = []
    monkeypatch.setattr(store, "cleanup_worktree", lambda *args, **kwargs: cleanup_calls.append(args))

    completed = store.complete(
        created.task_id,
        actor=created.owner,
        operator_waiver={"consent": True, "reason": "unit test cleanup lifecycle"},
    )

    assert completed.status is TaskStatus.COMPLETED
    assert completed.checkpoint.state_data["worktree"]["cleanup_pending"] is True
    assert completed.checkpoint.state_data["worktree"]["cleanup_scheduled"] is True
    assert cleanup_calls == []


def test_direct_completed_transition_schedules_existing_worktree_cleanup(tmp_path, monkeypatch):
    store = _store(tmp_path)
    _mock_auto_worktree(monkeypatch, tmp_path)
<<<<<<< HEAD
=======
    monkeypatch.setattr(store, "_publish_project_task_update", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(store, "_verify_completion", lambda _task, *, _waive_receipts=False: None)
>>>>>>> codex/pr9-v4-final-publish-20261130
    created = store.create(
        _contract(), ScopeContext(repository_id="transition-cleanup-coordination"),
        task_id="transition-scheduled-cleanup", auto_worktree=True, repo_root=str(tmp_path.resolve()),
    )
<<<<<<< HEAD
<<<<<<< HEAD
    _record_completion_receipt(store, created)
=======
    waiver = {"consent": True, "reason": "unit test cleanup lifecycle"}
>>>>>>> codex/pr9-v4-completion
=======
    _record_completion_receipt(store, created.task_id)
>>>>>>> codex/pr9-v4-final-publish-20261130
    active = store.transition(
        created.task_id, TaskStatus.ACTIVE, reason="activate", actor=created.owner,
        idempotency_key="activate-transition-cleanup",
    )
    verifying = store.transition(
        created.task_id, TaskStatus.VERIFYING, reason="verify", actor=created.owner,
        idempotency_key="verify-transition-cleanup",
    )

    completed = store.transition(
        created.task_id, TaskStatus.COMPLETED, reason="complete", actor=created.owner,
        idempotency_key="complete-transition-cleanup", _operator_waiver=waiver,
    )

    assert active.status is TaskStatus.ACTIVE
    assert verifying.status is TaskStatus.VERIFYING
    assert completed.status is TaskStatus.COMPLETED
    assert completed.checkpoint.state_data["worktree"]["cleanup_pending"] is True
    assert completed.checkpoint.state_data["worktree"]["cleanup_scheduled"] is True


def test_idle_reaper_accepts_scheduled_worktree_before_expiry(tmp_path, monkeypatch):
    from local_ai_hub import git_worktrees, process_utils, worktrees

    store = _store(tmp_path)
    _mock_auto_worktree(monkeypatch, tmp_path)
<<<<<<< HEAD
=======
    monkeypatch.setattr(store, "_publish_project_task_update", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(store, "_verify_completion", lambda _task, *, _waive_receipts=False: None)
>>>>>>> codex/pr9-v4-final-publish-20261130
    created = store.create(
        _contract(), ScopeContext(repository_id="scheduled-reaper-coordination"), task_id="scheduled-reaper",
        auto_worktree=True, repo_root=str(tmp_path.resolve()),
    )
<<<<<<< HEAD
<<<<<<< HEAD
    _record_completion_receipt(store, created)
=======
    _record_completion_receipt(store, created.task_id)
>>>>>>> codex/pr9-v4-final-publish-20261130
    completed = store.complete(created.task_id, actor=created.owner)
=======
    completed = store.complete(
        created.task_id,
        actor=created.owner,
        operator_waiver={"consent": True, "reason": "unit test cleanup lifecycle"},
    )
>>>>>>> codex/pr9-v4-completion
    monkeypatch.setattr(
        process_utils,
        "process_owner_state",
        lambda *args, **kwargs: pytest.fail("scheduled cleanup must not wait for creator exit"),
    )
    monkeypatch.setattr(worktrees, "is_hub_temporary_worktree", lambda path: True)
    monkeypatch.setattr(worktrees, "worktree_is_clean_ancestor", lambda *args, **kwargs: (True, ""))
    cleanup_calls = []
    monkeypatch.setattr(
        store,
        "cleanup_worktree",
        lambda *args, **kwargs: cleanup_calls.append((args, kwargs)) or {"success": True},
    )

    counts = store.cleanup_idle_worktrees()

    assert completed.status is TaskStatus.COMPLETED
    assert counts["cleaned"] == 1
    assert cleanup_calls


@pytest.mark.parametrize(
    "contract_data",
    [
        {"title": "legacy title", "acceptance_criteria": []},
        {"acceptance_criteria": []},
    ],
)
def test_task_projection_rejects_contract_without_canonical_goal(tmp_path, contract_data):
    store = _store(tmp_path)
    row = (
        "task-canonical-contract",
        TaskStatus.PLANNED.value,
        "agent",
        "",
        json.dumps(contract_data),
        json.dumps({}),
        json.dumps({}),
        json.dumps({}),
        0.0,
        1.0,
        1.0,
    )

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    with pytest.raises(ValueError, match="task contract requires a non-empty contract.goal"):
=======
    with pytest.raises(ValueError, match="task contract requires goal"):
>>>>>>> origin/feat/native-desktop-hub
=======
    with pytest.raises(ValueError, match="task contract requires goal"):
>>>>>>> origin/feat/git-change-intelligence
=======
    with pytest.raises(ValueError, match="task contract fields are not canonical"):
>>>>>>> origin/feat/verified-execution-engine
=======
    with pytest.raises(ValueError, match="task contract requires goal"):
>>>>>>> codex/pr9-v4-completion
=======
    with pytest.raises(ValueError, match="task contract requires goal"):
>>>>>>> codex/pr9-v4-final-publish-20261130
        store._row_to_state(row)

    assert "goal" not in contract_data


@pytest.mark.parametrize("goal", [True, 7, {}, []])
def test_goal_contract_rejects_non_string_goal(goal):
    contract = GoalContract(goal="valid goal").to_dict()
    contract["goal"] = goal
    with pytest.raises(ValueError, match="goal to be a string"):
        GoalContract.from_dict(contract)


@pytest.mark.parametrize("alias", ["title", "description", "summary", "intent", "prompt", "query", "task", "criteria"])
def test_http_task_create_requires_canonical_contract(alias):
    from local_ai_hub.http_server import _task_create_contract

    with pytest.raises(ValueError, match="task_create (requires contract.goal|accepts contract fields only inside contract)"):
        _task_create_contract({alias: "legacy task text"})

    object_contract = _task_create_contract({"contract": {"goal": "canonical goal"}})
    assert object_contract.goal == "canonical goal"


@pytest.mark.parametrize("field", [
    "goal", "objective", "task", "title", "description", "scope", "acceptance_criteria",
    "criteria", "non_goals", "constraints", "risk_profile", "slo_profile", "paths", "criterion",
])
def test_http_task_create_rejects_flat_contract_fields(field):
    from local_ai_hub.http_server import _task_create_contract

    with pytest.raises(ValueError, match="contract fields only inside contract"):
        _task_create_contract({field: "Fix agent responses"})


def test_http_task_create_accepts_nested_contract_fields():
    from local_ai_hub.http_server import _task_create_contract

    contract = _task_create_contract({
        "contract": {
            "goal": "Fix agent responses",
            "acceptance_criteria": ["partial pages retain cursors"],
        },
    })
    assert contract.acceptance_criteria == ("partial pages retain cursors",)


def test_http_task_create_rejects_conflicting_goal_sources():
    from local_ai_hub.http_server import _task_create_contract

    with pytest.raises(ValueError, match="contract fields only inside contract"):
        _task_create_contract({"contract": {"goal": "A"}, "objective": "B"})


<<<<<<< HEAD
<<<<<<< HEAD
=======
def test_http_task_contract_revision_uses_authenticated_owner_and_cas(monkeypatch, tmp_path):
    from local_ai_hub import http_server
    from local_ai_hub.http_post_tasks import handle_agent_state_tasks

    current = SimpleNamespace(owner="agent")
    updated = SimpleNamespace(task_id="task-revise", to_dict=lambda: {"task_id": "task-revise"})
    calls = []
    task_store = SimpleNamespace(
        state_store=SimpleNamespace(enabled=True),
        revise_contract=lambda *args, **kwargs: calls.append((args, kwargs)) or updated,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=task_store))
    handler = SimpleNamespace(
        _send=lambda status, body: calls.append((status, body)),
        _agent=lambda: "agent",
        _authorization_root=str(tmp_path),
        _request_task=lambda *_args: current,
    )

    handle_agent_state_tasks(handler, {
        "action": "revise", "task_id": "task-revise", "contract": {
            "goal": "Updated", "description": "", "acceptance_criteria": ["criterion"],
            "scope": "task", "non_goals": [], "constraints": [],
            "risk_profile": "normal", "slo_profile": {},
        }, "context": {"session_id": "session-2"},
        "reason": "requirements clarified", "expected_revision": 3,
    })

    assert calls[0][0] == ("task-revise", GoalContract(goal="Updated", acceptance_criteria=("criterion",)))
    assert calls[0][1] == {
        "actor": "agent", "reason": "requirements clarified", "expected_revision": 3,
        "session_id": "session-2",
    }
    assert calls[1][0] == 200
    assert calls[1][1]["task"]["task_id"] == "task-revise"


def test_http_task_contract_revision_rejects_incomplete_and_extra_fields(monkeypatch, tmp_path):
    from local_ai_hub import http_server
    from local_ai_hub.http_post_tasks import handle_agent_state_tasks

    writes = []
    task_store = SimpleNamespace(
        state_store=SimpleNamespace(enabled=True),
        revise_contract=lambda *args, **kwargs: writes.append((args, kwargs)),
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=task_store))
    responses = []
    handler = SimpleNamespace(
        _send=lambda status, body: responses.append((status, body)),
        _agent=lambda: "agent",
        _authorization_root=str(tmp_path),
        _request_task=lambda *_args: SimpleNamespace(owner="agent"),
    )
    contract = {
        "goal": "goal", "description": "", "acceptance_criteria": [], "scope": "task",
        "non_goals": [], "constraints": [], "risk_profile": "normal", "slo_profile": {},
    }
    for invalid in ({key: value for key, value in contract.items() if key != "description"},
                    {**contract, "title": "legacy alias"}):
        handle_agent_state_tasks(handler, {
            "action": "revise", "task_id": "task-revise", "contract": invalid,
            "reason": "update", "expected_revision": 1,
        })
        assert responses[-1][0] == 400
        assert responses[-1][1]["terminal"] is True
    assert not writes


def test_http_task_contract_revision_preserves_owner_cas_and_receipt_invalidation(monkeypatch, tmp_path):
    from local_ai_hub import http_server
    from local_ai_hub.http_post_tasks import handle_agent_state_tasks

    store = _store(tmp_path)
    task = store.create(
        GoalContract(goal="Revise safely", acceptance_criteria=("old criterion",)),
        ScopeContext(repository_id=str(tmp_path.resolve()), session_id="session-1"),
        actor="owner", task_id="task-revise-real",
    )
    store.add_verification_receipt(task.task_id, "old criterion", "receipt-old")
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=store))
    responses = []
    handler = SimpleNamespace(
        _send=lambda status, body: responses.append((status, body)),
        _agent=lambda: "owner",
        _authorization_root=str(tmp_path),
        _request_task=lambda *_args: store.get(task.task_id),
    )

    handle_agent_state_tasks(handler, {
        "action": "revise", "task_id": task.task_id, "contract": {
            "goal": "Updated safely", "description": "New details",
            "acceptance_criteria": ["new criterion"], "scope": "repository",
            "non_goals": ["unrelated"], "constraints": ["stay local"],
            "risk_profile": "high", "slo_profile": {"max_runtime_seconds": 30},
        }, "context": {"session_id": "session-2"},
        "reason": "requirements clarified", "expected_revision": 1,
    })

    revised = store.get(task.task_id)
    assert responses[-1][0] == 200
    assert revised.contract.to_dict() == {
        "goal": "Updated safely", "description": "New details",
        "acceptance_criteria": ["new criterion"], "scope": "repository",
        "non_goals": ["unrelated"], "constraints": ["stay local"],
        "risk_profile": "high", "slo_profile": {"max_runtime_seconds": 30},
    }
    assert revised.context.session_id == "session-2"
    assert revised.context.repository_id == str(tmp_path.resolve())
    assert revised.checkpoint.state_data["contract_revision"] == 2
    assert revised.verification_receipts == {}

    handle_agent_state_tasks(handler, {
        "action": "revise", "task_id": task.task_id, "contract": revised.contract.to_dict(),
        "context": {"session_id": "session-2"},
        "reason": "stale edit", "expected_revision": 1,
    })
    assert responses[-1][0] == 409
    assert store.get(task.task_id).contract.goal == "Updated safely"

    handler._agent = lambda: "different-owner"
    handle_agent_state_tasks(handler, {
        "action": "revise", "task_id": task.task_id, "contract": {
            "goal": "Unsafe", "description": "", "acceptance_criteria": ["unsafe"],
            "scope": "task", "non_goals": [], "constraints": [],
            "risk_profile": "normal", "slo_profile": {},
        }, "context": {"session_id": "session-3"},
        "reason": "wrong owner", "expected_revision": 2,
    })
    assert responses[-1][0] == 403
    assert store.get(task.task_id).contract.goal == "Updated safely"
    assert store.get(task.task_id).context.session_id == "session-2"


>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
def test_unsupported_completion_evaluator_fails_closed_without_project_rules(
    tmp_path, monkeypatch
):
    from local_ai_hub.agent_verification import VerificationStore
    from local_ai_hub import verification_rules

    store = _store(tmp_path)
    task = store.create(
        GoalContract(
            goal="verified task",
            acceptance_criteria=("syntax",),
            scope=AgentScope.TASK,
            slo_profile={"verified_execution": {
                "version": 1, "units": {"syntax": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(),
        task_id="unsupported-evaluator",
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    monkeypatch.setattr(
        verifier, "completion", lambda _task_id: SimpleNamespace(complete=True)
    )
    store.verification_store = verifier
    monkeypatch.setattr(verification_rules, "_task_created_state_data", lambda *_: {})
    monkeypatch.setattr(verification_rules, "_task_project_root", lambda *_: None)

    with pytest.raises(CompletionGateError, match="verification completion evaluation failed"):
        store._verify_completion(task)


def test_completion_evaluator_receives_full_current_contract_without_project_rules(
    tmp_path, monkeypatch
):
    from local_ai_hub.agent_verification import VerificationStore
    from local_ai_hub import verification_rules

    store = _store(tmp_path)
    task = store.create(
        GoalContract(
            goal="verified task",
            acceptance_criteria=("syntax",),
            scope=AgentScope.TASK,
            slo_profile={"verified_execution": {
                "version": 1, "units": {"syntax": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(),
        task_id="current-evaluator-contract",
    )
    verifier = VerificationStore(store.state_store, task_store=store)
    received = {}

    def current_completion(_task_id, **kwargs):
        received.update(kwargs)
        return SimpleNamespace(complete=True)

    monkeypatch.setattr(verifier, "completion", current_completion)
    store.verification_store = verifier
    monkeypatch.setattr(verification_rules, "_task_created_state_data", lambda *_: {})
    monkeypatch.setattr(verification_rules, "_task_project_root", lambda *_: None)

    store._verify_completion(task, current_revision="revision-current")

    assert received == {
        "current_revision": "revision-current",
        "current_mutation_generation": 0,
        "verification_rules": {},
        "configured_criteria": (),
        "configured_commands": {},
        "project_config_digest": "",
        "configured_environment_sha256": {},
        "project_root": "",
    }


def test_prepared_worktree_plan_is_read_only_and_bound_to_create_request(tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    from local_ai_hub import git_worktrees, process_utils

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    git_reads = []

    def read_git(args, **kwargs):
        git_reads.append((args, kwargs))
        return CompletedProcess(args, 0, "a" * 40 + "\n", "")

    monkeypatch.setattr(process_utils, "run_hidden", read_git)
    monkeypatch.setattr(process_utils.shutil, "which", lambda name: "git" if name == "git" else None)
    creator = {
        "pid": 123, "creation_identity": 456, "creation_identity_type": "test_identity",
        "executable": "C:/test/python.exe",
    }
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: dict(creator))
    plan = git_worktrees.prepare_git_worktree(
        repo, branch_name="hub/task-prepared", task_id="prepared", owner="agent",
        created_at=1000.0, ttl_seconds=3600.0, expires_at=4600.0,
    )

    assert len(git_reads) == 1
    assert "worktree" not in git_reads[0][0]
    rejected = git_worktrees.create_git_worktree(
        repo, branch_name="hub/task-prepared", task_id="prepared", owner="other-agent",
        created_at=1000.0, ttl_seconds=3600.0, expires_at=4600.0, prepared_plan=plan,
    )

    assert rejected["success"] is False
    assert len(git_reads) == 1

    changed_creator = {**creator, "creation_identity": 789}
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: dict(changed_creator))
    identity_rejected = git_worktrees.create_git_worktree(
        repo, branch_name="hub/task-prepared", task_id="prepared", owner="agent",
        created_at=1000.0, ttl_seconds=3600.0, expires_at=4600.0, prepared_plan=plan,
    )

    assert identity_rejected["mutation_applied"] is False
    assert identity_rejected["operation_not_started"] is True
    assert len(git_reads) == 2
    assert all("worktree add" not in " ".join(args) for args, _kwargs in git_reads)


@pytest.mark.parametrize("action", ["create", "checkpoint", "fail", "transition", "complete", "ask", "answer"])
def test_sdk_mutation_coord_only_sends_budget_when_supplied(monkeypatch, action):
    from local_ai_hub.client import HubClient

    client = HubClient(auto_start=False)
    sent = []
    monkeypatch.setattr(client, "post", lambda path, payload, **kwargs: sent.append(dict(payload)) or {"success": True})

    request = {"root": ".", "task_id": "sdk-task"}
    if action == "ask":
        request.update(question_id="sdk-question", question="Question?")
    elif action == "answer":
        request.update(question_id="sdk-question", answer="Answer.")
    client.coord(action=(action if action in {"ask", "answer"} else f"task_{action}"), **request)
    assert "response_budget_tokens" not in sent[-1]
    client.coord(
        action=(action if action in {"ask", "answer"} else f"task_{action}"),
        **request, response_budget_tokens=320,
    )
    assert sent[-1]["response_budget_tokens"] == 320


def test_registered_task_mutation_wire_preflights_full_memory_and_preserves_error_flags(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.task_memory_wire import (
        normalize_task_memory_response,
        mcp_wire_tokens,
        task_memory_projection,
        task_memory_wire_tokens,
    )

    memory_bundle = {
        **_memory(task_id="wire-task", root=str(tmp_path.resolve()), coordination_id="repo-coordination-wire"),
        "instruction": "grounded instruction " * 30,
        "items": [
            {"id": f"memory-{index}", "content": "evidence detail " * 45, "origin": "memory_store"}
            for index in range(2)
        ],
        "warnings": ["advisory " * 20],
        "estimated_tokens": 900,
    }
    _activate_coord(monkeypatch)
    task = {
        "task_id": "wire-task",
        "status": "planned",
        "owner": "agent",
        "lease_id": "",
        "created_at": 1.0,
        "updated_at": 1.0,
        "heartbeat_expires_at": 0.0,
        "context": {"repository_id": "repo-coordination-wire", "task_id": "wire-task"},
        "checkpoint": {
            "phase": "",
            "state_data": {
                "_agent_task_scope": {"version": 2, "repo_root": str(tmp_path.resolve())},
                "memory_context": memory_bundle,
                "memory_audit": {"used_ids": ["memory-1"], "source_checks": {}},
            },
        },
    }
    success = {
        "success": True,
        "context_id": "context-wire",
        "request_id": "request-wire",
        "task": task,
    }
    projected = normalize_task_memory_response(task_memory_projection(success))
    adequate_budget = next(
        budget for budget in range(128, 4097)
        if task_memory_wire_tokens(projected, budget) <= budget
    )

    class RegisteredFakeClient:
        def __init__(self):
            self.requests = []

        def coord(self, **kwargs):
            self.requests.append(kwargs)
            budget = kwargs["response_budget_tokens"]
            required = task_memory_wire_tokens(projected, budget)
            if required > budget:
                return {
                    "success": False,
                    "context_id": "context-wire",
                    "request_id": "request-wire",
                    "error": "full task memory response exceeds the requested budget",
                    "terminal": True,
                    "retryable": False,
                    "mutation_applied": False,
                    "operation_not_started": True,
                }
            return success

    client = RegisteredFakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)

    def invoke(budget):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "task_create",
            "root": str(Path.cwd()),
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            "contract": {"goal": "wire task"},
=======
                "contract": {"goal": "wire task"},
>>>>>>> origin/feat/git-change-intelligence
=======
            "contract": _contract().to_dict(),
>>>>>>> origin/feat/verified-execution-engine
=======
            "contract": {
                "goal": "wire task",
                "acceptance_criteria": ["preflight full memory response"],
            },
>>>>>>> codex/pr9-v4-completion
=======
            "contract": {"goal": "wire task", "acceptance_criteria": ["wire response is valid"]},
>>>>>>> codex/pr9-v4-final-publish-20261130
            "max_response_tokens": budget,
            "response_profile": "minimal",
        }))
        contents = result[0] if isinstance(result, tuple) else result
        visible = json.loads(next(item.text for item in contents if item.type == "text"))
        structured = result[1] if isinstance(result, tuple) else visible
        return visible, structured

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    soft_limited, soft_limited_structured = invoke(128)
=======
    rejected, rejected_structured = invoke(128)
    assert client.requests, rejected
>>>>>>> origin/feat/git-change-intelligence
=======
    soft_limited, soft_limited_structured = invoke(128)
>>>>>>> codex/pr9-v4-completion
    assert client.requests[-1]["response_budget_tokens"] == 128
    assert soft_limited_structured["success"] is False
    assert soft_limited_structured["request_id"] == "request-wire"
    assert soft_limited_structured["mutation_applied"] is False
    assert soft_limited_structured["operation_not_started"] is True
    assert soft_limited_structured["response_budget"]["returned_tokens"] <= 128
<<<<<<< HEAD

    accepted, accepted_structured = invoke(adequate_budget)
    assert client.requests[-1]["response_budget_tokens"] == adequate_budget
    assert accepted_structured.get("context_id") == "context-wire", accepted_structured
    assert accepted_structured["request_id"] == "request-wire"
=======
    rejected, rejected_structured = invoke(512)
    assert client.requests[-1]["response_budget_tokens"] == 512
    assert rejected_structured.get("mutation_applied") is False, {
        key: rejected_structured.get(key)
        for key in ("error", "status_code", "request_id", "mutation_applied", "operation_not_started", "task_id", "context_id")
    }
    assert rejected_structured["operation_not_started"] is True
<<<<<<< HEAD
    assert rejected_structured["request_id"] == "request-wire"
=======
>>>>>>> codex/pr9-v4-completion
=======
    assert rejected_structured["context_id"] == "context-wire"
>>>>>>> codex/pr9-v4-final-publish-20261130

    accepted, accepted_structured = invoke(adequate_budget)
    assert client.requests[-1]["response_budget_tokens"] == adequate_budget
    assert accepted_structured["task_id"] == "wire-task"
<<<<<<< HEAD
>>>>>>> origin/feat/verified-execution-engine
    assert accepted["task"]["checkpoint"]["state_data"]["memory_context"] == memory_bundle
    assert accepted["task"]["checkpoint"]["state_data"]["memory_audit"] == task["checkpoint"]["state_data"]["memory_audit"]
    assert task_memory_wire_tokens(accepted_structured, 2048) <= 2048
=======
    assert accepted["task"]["checkpoint"]["state_data"]["memory_context"] == memory_bundle
    assert accepted["task"]["checkpoint"]["state_data"]["memory_audit"] == task["checkpoint"]["state_data"]["memory_audit"]
    assert mcp_wire_tokens(accepted_structured, text_payload=accepted) <= adequate_budget
>>>>>>> codex/pr9-v4-final-publish-20261130


@pytest.mark.parametrize("action", ["fail", "transition", "complete"])
def test_task_transition_preflights_before_event_or_state_write(tmp_path, monkeypatch, action):
    store = _store(tmp_path)
    created = store.create(_contract(), ScopeContext(), task_id=f"{action}-budget")
    current = replace(
        created,
        status=TaskStatus.ACTIVE,
        checkpoint=TaskCheckpoint(phase="existing", state_data={"memory_context": _memory(task_id=created.task_id)}),
    )
    monkeypatch.setattr(store, "get", lambda task_id: current)
    monkeypatch.setattr(store, "_validate_memory_audit", lambda _task: None)
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 129)
    commits = []
    monkeypatch.setattr(store, "_commit_update", lambda *args, **kwargs: commits.append(args))
    before_seq = store.state_store.event_page(f"task:{current.task_id}")["last_seq"]

    with pytest.raises(CheckpointResponseBudgetError):
        if action == "fail":
            store.fail(current.task_id, actor="agent", response_budget_tokens=128)
        elif action == "transition":
            store.transition(
                current.task_id, TaskStatus.WAITING, reason="pause", actor="agent",
                idempotency_key="transition-budget", response_budget_tokens=128,
            )
        else:
            store.complete(current.task_id, actor="agent", response_budget_tokens=128)

    assert commits == []
    assert store.state_store.event_page(f"task:{current.task_id}")["last_seq"] == before_seq


def test_zombie_reap_preflights_full_wire_response_before_database_access(tmp_path, monkeypatch):
    store = _store(tmp_path)
    from local_ai_hub import trace_context

    projected = {}
    monkeypatch.setattr(trace_context, "current", lambda: {"request_id": "req-zombie"})

    def _wire_tokens(response, **_kwargs):
        projected.update(response)
        return 129

    monkeypatch.setattr(agent_tasks_module, "mcp_wire_tokens", _wire_tokens)
    monkeypatch.setattr(
        store, "_db_path_available",
        lambda: pytest.fail("response budget must be checked before database access"),
    )

    with pytest.raises(CheckpointResponseBudgetError) as exc_info:
        store.reap_expired_heartbeats(
            auto_recover=True,
            repo_root=tmp_path,
            task_id="zombie-budget",
            response_budget_tokens=128,
        )

    assert exc_info.value.requested_tokens == 128
    assert exc_info.value.required_tokens == 129
    assert projected["request_id"] == "req-zombie"


def test_question_mutation_preflight_includes_http_request_id(monkeypatch):
    from local_ai_hub import trace_context

    projected = {}
    monkeypatch.setattr(trace_context, "current", lambda: {"request_id": "req-question"})

    def _wire_tokens(response, **_kwargs):
        projected.update(response)
        return 1

    monkeypatch.setattr(agent_tasks_module, "mcp_wire_tokens", _wire_tokens)
    question = {"question_id": "question-1", "status": "pending"}

    TaskStore._preflight_question_response(question, 128)

    assert projected == {
        "success": True,
        "question": question,
        "request_id": "req-question",
    }


@pytest.mark.parametrize("task_id", [None, "", " zombie-budget"])
def test_zombie_reap_response_budget_requires_canonical_task_id(tmp_path, task_id):
    store = _store(tmp_path)

    with pytest.raises(ValueError, match="canonical"):
        store.reap_expired_heartbeats(
            auto_recover=True,
            repo_root=tmp_path,
            task_id=task_id,
            response_budget_tokens=128,
        )


def test_rollback_preflights_before_restoring_checkpoint_files(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    task = store.create(_contract(), ScopeContext(), task_id="rollback-budget")
    target = tmp_path / "tracked.txt"
    target.write_text("before", encoding="utf-8")
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={
            "memory_context": _memory(task_id=task.task_id), "memory_audit": {"used_ids": ["memory-1"]},
            "file_snapshots": {str(target): "before"},
        }),
        actor=task.owner,
        idempotency_key="rollback-old-checkpoint",
    )
    store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={
            "memory_context": _memory(task_id=task.task_id), "memory_audit": {"used_ids": ["memory-1"]},
            "file_snapshots": {str(target): "after"},
        }),
        actor=task.owner,
        idempotency_key="rollback-current-checkpoint",
    )
    target.write_text("after", encoding="utf-8")
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 129)
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]

    with pytest.raises(CheckpointResponseBudgetError):
        store.rollback(task.task_id, actor=task.owner, idempotency_key="rollback-budget", response_budget_tokens=128)

    assert target.read_text(encoding="utf-8") == "after"
    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


def test_heartbeat_preflights_before_event_or_state_write(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    task = store.create(_contract(), ScopeContext(), task_id="heartbeat-budget")
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 129)
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]

    with pytest.raises(CheckpointResponseBudgetError):
        store.heartbeat(task.task_id, actor=task.owner, response_budget_tokens=128)

    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


def test_resume_same_status_retry_preflights_persisted_task(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_task_memory_context", lambda task_id, *_a, **kwargs: _memory(task_id=task_id, root=str(kwargs.get("root_override") or "")))
    task = store.create(_contract(), ScopeContext(), task_id="resume-budget")
    task = store.transition(
        task.task_id, TaskStatus.ACTIVE, actor=task.owner, reason="start task",
        idempotency_key="activate-resume-budget",
    )
    assert task.status == TaskStatus.ACTIVE
    monkeypatch.setattr(agent_tasks_module, "task_memory_wire_tokens", lambda projected, requested: 129)
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]

    with pytest.raises(CheckpointResponseBudgetError):
        store.resume(
            task.task_id, actor=task.owner, idempotency_key="resume-budget-retry",
            response_budget_tokens=128,
        )

    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq


@pytest.mark.parametrize("action", ["task_rollback", "task_resume", "task_heartbeat"])
def test_mcp_forwards_response_budget_for_remaining_full_task_mutations(monkeypatch, action):
    from local_ai_hub import mcp_server

    _activate_coord(monkeypatch)

    class RegisteredFakeClient:
        def __init__(self):
            self.requests = []

        def coord(self, **kwargs):
            self.requests.append(kwargs)
            return {"success": True, "task": {"task_id": "budget-forwarding"}}

        def post(self, path, payload, **kwargs):
            self.requests.append(payload)
            return {"success": True, "task": {"task_id": "budget-forwarding"}}

    client = RegisteredFakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)

    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": action,
        "root": str(Path.cwd()),
        "task_id": "budget-forwarding",
        "max_response_tokens": 512,
        "response_profile": "minimal",
    }))

    expected_action = "cleanup_worktree" if action == "task_cleanup_worktree" else action
    assert client.requests[-1]["action"] == expected_action
    assert client.requests[-1]["response_budget_tokens"] == 512
    assert result


@pytest.mark.parametrize("action", ["ask", "answer"])
def test_mcp_forwards_response_budget_for_question_mutations(monkeypatch, action):
    from local_ai_hub import mcp_server

    _activate_coord(monkeypatch)

    class RegisteredFakeClient:
        def __init__(self):
            self.requests = []

        def coord(self, **kwargs):
            self.requests.append(kwargs)
            return {"success": True, "question": {"question_id": "budget-forwarding"}}

    client = RegisteredFakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)

    request = {
        "action": action,
        "root": str(Path.cwd()),
        "task_id": "budget-forwarding",
        "max_response_tokens": 512,
        "response_profile": "minimal",
    }
    if action == "ask":
        request.update(
            question_id="question-budget", question="Question?",
        )
    else:
        request.update(question_id="question-budget", answer="Answer.")
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))

    expected_action = "cleanup_worktree" if action == "task_cleanup_worktree" else action
    assert client.requests[-1]["action"] == expected_action
    assert client.requests[-1]["response_budget_tokens"] == 512
    assert result


@pytest.mark.parametrize("action", ["ask", "answer"])
def test_question_mutations_preflight_response_before_persistence(tmp_path, monkeypatch, action):
    store = _store(tmp_path)
    question = None
    write_calls = []
    run_write = store._run_ordered_task_write
    monkeypatch.setattr(
        store, "_run_ordered_task_write",
        lambda operation: write_calls.append(True) or run_write(operation),
    )
    if action == "answer":
        question = store.ask_question(
            root=str(tmp_path), session_id="session-budget",
            question="Need an answer?", actor="agent",
        )
    monkeypatch.setattr(agent_tasks_module, "mcp_wire_tokens", lambda payload, **kwargs: 129)

    with pytest.raises(CheckpointResponseBudgetError):
        if action == "ask":
            store.ask_question(
                root=str(tmp_path), session_id="session-budget",
                question="Need an answer?", actor="agent", response_budget_tokens=128,
            )
        else:
            store.answer_question(
                question_id=question["question_id"], root=str(tmp_path),
                answer="Here is the answer.", actor="operator", response_budget_tokens=128,
            )

    if action == "ask":
        assert write_calls == []
        assert store.ask_question(
            root=str(tmp_path), session_id="session-budget",
            question_id="q_missing_after_preflight",
        ) is None
    else:
        current = store.ask_question(
            root=str(tmp_path), session_id="session-budget",
            question_id=question["question_id"],
        )
        assert current["status"] == "pending"
        assert current["answer"] == ""


@pytest.mark.parametrize("action", ["ask", "answer"])
@pytest.mark.parametrize("budget", [True, 0, 1.5, "128"])
def test_question_mutations_reject_noncanonical_budgets(tmp_path, action, budget):
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="positive integer"):
        if action == "ask":
            store.ask_question(
                root=str(tmp_path), session_id="session-invalid-budget",
                question="Question?", response_budget_tokens=budget,
            )
        else:
            store.answer_question(
                question_id="question-invalid-budget", root=str(tmp_path),
                answer="Answer.", response_budget_tokens=budget,
            )


def test_cleanup_worktree_preflights_response_budget_before_git_mutation(tmp_path, monkeypatch):
    from local_ai_hub import git_worktrees, process_utils

    store = _store(tmp_path)
    _mock_auto_worktree(monkeypatch, tmp_path)
    task = store.create(
        _contract(), ScopeContext(repository_id="cleanup-budget-coordination"),
        task_id="cleanup-budget", auto_worktree=True, repo_root=str(tmp_path.resolve()),
    )
    git_calls = []
    monkeypatch.setattr(
        git_worktrees, "get_git_worktree_ownership",
        lambda *args, **kwargs: pytest.fail("budget rejection must happen before ownership access"),
    )
    monkeypatch.setattr(
        git_worktrees, "remove_git_worktree",
        lambda *args, **kwargs: git_calls.append(args) or {"success": True},
    )
    monkeypatch.setattr(agent_tasks_module, "mcp_wire_tokens", lambda payload, **kwargs: 129)

    with pytest.raises(CheckpointResponseBudgetError):
        store.cleanup_worktree(
            task.task_id, actor=task.owner, response_budget_tokens=128,
        )

    assert git_calls == []
    assert store.get(task.task_id).checkpoint.state_data["worktree"].get("cleanup_success") is None


@pytest.mark.parametrize("action", ["rollback", "resume", "heartbeat"])
@pytest.mark.parametrize("failure,expected_status", [("budget", 413), ("invalid", 400)])
def test_http_mutations_map_preflight_errors(monkeypatch, action, failure, expected_status):
    from local_ai_hub import http_server

    calls = []

    def reject_budget(*args, **kwargs):
        calls.append(kwargs)
        if failure == "budget":
            raise CheckpointResponseBudgetError(128, 129)
        raise ValueError("response_budget_tokens must be a positive integer")

    task_store = SimpleNamespace(
        state_store=SimpleNamespace(enabled=True),
        get=lambda _task_id: SimpleNamespace(context=SimpleNamespace(session_id="")),
        rollback=reject_budget,
        resume=reject_budget,
        heartbeat=reject_budget,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=task_store, recovery=None, debug_traces=None))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *args, **kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/agent-state/tasks"
    handler.headers = {"Content-Type": "application/json"}
    handler._authorization_root = "."
    handler._authorization_actor = "agent"
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_: None
    handler._claim_recovery = lambda *_: True
    handler._agent = lambda: "agent"
    handler._request_task = lambda *_args, **_kwargs: SimpleNamespace(owner="agent")
    handler._bind_task_payload = lambda _payload: True
    handler._validate_payload = lambda *_args, **_kwargs: None
    handler._read_json = lambda: {
        "action": action,
        "task_id": "budget-http",
        "response_budget_tokens": 128,
    }
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    handler.do_POST()

    assert calls[-1]["response_budget_tokens"] == 128
    status, body = responses[-1]
    assert status == expected_status
    if expected_status == 413:
        assert body["mutation_applied"] is False
        assert body["operation_not_started"] is True
        assert body["response_budget"] == {
            "requested_tokens": 128,
            "required_tokens": 129,
            "unit": "estimated_tokens",
        }
    else:
        assert body["terminal"] is True
        assert body["retryable"] is False
        assert body["error"] == "response_budget_tokens must be a positive integer"


def test_http_cleanup_worktree_maps_response_budget_preflight(monkeypatch):
    from local_ai_hub import http_server

    calls = []

    def reject_budget(*args, **kwargs):
        calls.append(kwargs)
        raise CheckpointResponseBudgetError(kwargs["response_budget_tokens"], 129)

    task_store = SimpleNamespace(
        state_store=SimpleNamespace(enabled=True), cleanup_worktree=reject_budget,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=task_store, recovery=None, debug_traces=None))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *args, **kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/agent-state/tasks"
    handler.headers = {"Content-Type": "application/json"}
    handler._authorization_root = "."
    handler._authorization_actor = "agent"
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_: None
    handler._claim_recovery = lambda *_: True
    handler._agent = lambda: "agent"
    handler._request_task = lambda *_args, **_kwargs: SimpleNamespace(owner="agent")
    handler._bind_task_payload = lambda _payload: True
    handler._validate_payload = lambda *_args, **_kwargs: None
    handler._read_json = lambda: {
        "action": "cleanup_worktree", "task_id": "cleanup-budget-http",
        "response_budget_tokens": 128,
    }
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    handler.do_POST()

    assert calls[-1]["response_budget_tokens"] == 128
    status, body = responses[-1]
    assert status == 413
    assert body["mutation_applied"] is False
    assert body["operation_not_started"] is True


@pytest.mark.parametrize("action", ["ask", "answer"])
def test_http_question_mutations_map_response_budget_preflight(tmp_path, monkeypatch, action):
    from local_ai_hub import http_server
    from local_ai_hub.http_post_tasks import handle_agent_state_tasks

    calls = []

    def reject_budget(*args, **kwargs):
        calls.append(kwargs)
        raise CheckpointResponseBudgetError(128, 129)

    task_store = SimpleNamespace(
        state_store=SimpleNamespace(enabled=True),
        ask_question=reject_budget,
        answer_question=reject_budget,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=task_store, recovery=None, debug_traces=None))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(http_server, "select_http_routes", lambda *_args: {"post_agent_state_tasks_1"})
<<<<<<< HEAD
<<<<<<< HEAD
    monkeypatch.setattr(http_server, "select_post_handler", lambda _route_ids: "_handle_post_agent_state_tasks")
=======
>>>>>>> origin/feat/verified-execution-engine
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/agent-state/tasks"
    handler.headers = {"Content-Type": "application/json"}
    handler._authorization_root = str(tmp_path)
    handler._authorization_actor = "agent"
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_: None
    handler._claim_recovery = lambda *_: True
    handler._agent = lambda: "agent"
    handler._request_task = lambda *_args, **_kwargs: SimpleNamespace(owner="agent")
    handler._bind_task_payload = lambda _payload: True
    handler._validate_payload = lambda *_args, **_kwargs: None
    handler._read_json = lambda: {
        "action": action, "root": str(tmp_path), "question_id": "question-budget-http",
        "session_id": "session-budget-http", "question": "Question?", "answer": "Answer.",
        "response_budget_tokens": 128,
    }
    if action == "ask":
        handler._read_json = lambda: {
            "action": action, "root": str(tmp_path), "session_id": "session-budget-http",
            "question_id": "question-budget-http", "question": "Question?",
            "response_budget_tokens": 128,
        }
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    handle_agent_state_tasks(handler, handler._read_json())

    assert calls[-1]["response_budget_tokens"] == 128
    status, body = responses[-1]
    assert status == 413
    assert body["mutation_applied"] is False
    assert body["operation_not_started"] is True


@pytest.mark.parametrize("action", ["rollback", "resume", "heartbeat", "cleanup"])
@pytest.mark.parametrize("budget", [True, 0, 1.5, "128"])
def test_remaining_task_mutations_reject_noncanonical_budgets(tmp_path, action, budget):
    store = _store(tmp_path)
    task = store.create(_contract(), ScopeContext(), task_id=f"invalid-{action}-budget")
    before_seq = store.state_store.event_page(f"task:{task.task_id}")["last_seq"]

    with pytest.raises(ValueError, match="positive integer"):
        if action == "rollback":
            store.rollback(task.task_id, actor=task.owner, response_budget_tokens=budget)
        elif action == "resume":
            store.resume(
                task.task_id, actor=task.owner, idempotency_key="invalid-budget-retry",
                response_budget_tokens=budget,
            )
        elif action == "heartbeat":
            store.heartbeat(task.task_id, actor=task.owner, response_budget_tokens=budget)
        else:
            store.cleanup_worktree(
                task.task_id, actor=task.owner, response_budget_tokens=budget,
            )

    assert store.state_store.event_page(f"task:{task.task_id}")["last_seq"] == before_seq

