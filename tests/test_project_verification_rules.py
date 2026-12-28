from __future__ import annotations

import json
import hashlib
from pathlib import Path
import threading
from typing import Any
import urllib.error
import urllib.request

import pytest

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskStore
from local_ai_hub.agent_verification import (
    CompletionResult,
    VerificationReceipt,
    VerificationStore,
)
from local_ai_hub.project_config import CommandDefinition, ProjectSettings
from local_ai_hub.project_config import resolve_project_context
from local_ai_hub.verification_rules import evaluate_project_completion, project_command_environment_sha256
from tests.agent_fixture_support import bootstrap_project, task_contract


class _T09CompletionStore:
    """T09 completion API stand-in around the current persisted receipt store."""

    def __init__(self, task_store: TaskStore, persisted_store: VerificationStore):
        self.task_store = task_store
        self.persisted_store = persisted_store
        self.arguments: dict[str, Any] = {}
        self.completion_calls = 0

    def completion(
        self,
        task_id: str,
        now: float | None = None,
        *,
        current_revision: str = "",
        current_mutation_generation: int | None = None,
        verification_rules=None,
        configured_criteria=None,
        configured_commands=None,
        project_config_digest="",
        configured_environment_sha256=None,
        project_root="",
        obligation_offset=0,
        obligation_limit=12,
    ) -> CompletionResult:
        self.completion_calls += 1
        task = self.task_store.get(task_id)
        assert task is not None
        persisted = self.persisted_store.completion(
            task_id, now=now, current_revision=current_revision
        )
        self.arguments = {
            "task_id": task_id,
            "required_criteria": task.contract.acceptance_criteria,
            "owner": task.owner,
            "repository_revision": current_revision,
            "mutation_generation": current_mutation_generation,
            "mapped_receipt_ids": dict(task.verification_receipts),
            "receipts": persisted.receipts,
            "verification_rules": verification_rules,
            "configured_criteria": configured_criteria,
            "configured_commands": configured_commands,
            "project_config_digest": project_config_digest,
            "configured_environment_sha256": configured_environment_sha256,
            "project_root": project_root,
            "obligation_offset": obligation_offset,
            "obligation_limit": obligation_limit,
        }
        return CompletionResult(
            task_id=task_id,
            complete=False,
            satisfied_criteria=(),
            unsatisfied_criteria=("acceptance",),
            stale_criteria=(),
            receipts=persisted.receipts,
        )


def test_project_completion_forwards_config_and_task_generation_to_t09_store(
    tmp_path: Path,
) -> None:
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    task_store = TaskStore(state_store)
    persisted_store = VerificationStore(state_store, task_store=task_store)
    task = task_store.create(
        GoalContract(
            goal="project task",
            acceptance_criteria=("acceptance",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "acceptance": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(task_id="task-21"),
        task_id="task-21",
        actor="owner-21",
    )
    task_store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"mutation_generation": 7}),
        actor="owner-21",
    )
    receipt = persisted_store.record(
        VerificationReceipt.create(
            task_id=task.task_id,
            criterion="acceptance",
            evidence_id="evidence-21",
            command_id="command-21",
            repository_revision="revision-21",
            evidence_type="test",
        )
    )
    task_store.add_verification_receipt(
        task.task_id, "acceptance", receipt.receipt_id
    )
    completion_store = _T09CompletionStore(task_store, persisted_store)
    settings = ProjectSettings(
        commands={"check": CommandDefinition(("pytest",))},
        verification_rules={"acceptance": ("check",)},
    )

    result = evaluate_project_completion(
        completion_store,
        settings,
        task_id=task.task_id,
        repository_revision="revision-21",
    )

    assert result.task_id == "task-21"
    assert completion_store.arguments == {
        "task_id": "task-21",
        "required_criteria": ("acceptance",),
        "owner": "owner-21",
        "repository_revision": "revision-21",
        "mutation_generation": 7,
        "mapped_receipt_ids": {"acceptance": receipt.receipt_id},
        "receipts": result.receipts,
        "verification_rules": {"acceptance": ("check",)},
        "configured_criteria": ("check",),
        "configured_commands": settings.commands,
        "project_config_digest": "",
        "configured_environment_sha256": None,
        "project_root": "",
        "obligation_offset": 0,
        "obligation_limit": 12,
    }
    assert result.receipts[0].receipt_id == receipt.receipt_id
    assert result.receipts[0].repository_revision == "revision-21"


def test_project_completion_without_trusted_root_skips_project_and_receipt_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    task_store = TaskStore(state_store)
    persisted_store = VerificationStore(state_store, task_store=task_store)
    task_id = "task-without-project-root"
    task_store.create(
        GoalContract(goal="project task", acceptance_criteria=("acceptance",)),
        ScopeContext(task_id=task_id),
        task_id=task_id,
        actor="owner-no-root",
    )
    completion_store = _T09CompletionStore(task_store, persisted_store)

    def unexpected_project_resolution(*args: Any, **kwargs: Any) -> None:
        pytest.fail("project resolution must not run without a trusted task root")

    monkeypatch.setattr(
        "local_ai_hub.project_config.resolve_project_context",
        unexpected_project_resolution,
    )

    result = evaluate_project_completion(
        completion_store,
        task_id,
        state_dir=tmp_path / "state",
    )

    assert result.task_id == task_id
    assert result.complete is False
    assert result.unsatisfied_criteria == ("trusted_project_root",)
    assert completion_store.completion_calls == 0


def test_project_completion_missing_resolver_returns_configuration_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path / "trusted-project"
    project_root.mkdir()
    bootstrap_project(project_root)
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    task_store = TaskStore(state_store)
    persisted_store = VerificationStore(state_store, task_store=task_store)
    task_id = "task-without-project-resolver"
    task_store.create(
        GoalContract(goal="project task", acceptance_criteria=("acceptance",)),
        ScopeContext(task_id=task_id, repository_id=str(project_root)),
        task_id=task_id,
        actor="owner-no-resolver",
        repo_root=str(project_root),
    )
    completion_store = _T09CompletionStore(task_store, persisted_store)
    monkeypatch.delattr("local_ai_hub.project_config.resolve_project_context")

    result = evaluate_project_completion(
        completion_store,
        task_id,
        state_dir=tmp_path / "state",
    )

    assert result.task_id == task_id
    assert result.complete is False
    assert result.unsatisfied_criteria == ("project_configuration",)
    assert completion_store.completion_calls == 0


@pytest.mark.parametrize("generation", [True, -1, "7", None])
def test_project_completion_rejects_invalid_mutation_generation_before_t09_call(
    tmp_path: Path, generation: Any
) -> None:
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    task_store = TaskStore(state_store)
    persisted_store = VerificationStore(state_store, task_store=task_store)
    task = task_store.create(
        GoalContract(
            goal="project task",
            acceptance_criteria=("acceptance",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "acceptance": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(task_id="task-21"),
        task_id="task-21",
        actor="owner-21",
    )
    task_store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"mutation_generation": generation}),
        actor="owner-21",
    )
    completion_store = _T09CompletionStore(task_store, persisted_store)

    with pytest.raises(ValueError, match="mutation_generation is invalid"):
        evaluate_project_completion(
            completion_store,
            ProjectSettings(),
            task_id=task.task_id,
            repository_revision="revision-21",
        )

    assert completion_store.completion_calls == 0


def test_http_task_completion_uses_persisted_project_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    project_root = tmp_path / "repo"
    project_root.mkdir()
    bootstrap_project(project_root)
    required_command = f'{Path(sys.executable).as_posix()} -m pyflakes review'
    (project_root / ".local-ai.toml").write_text(
        f'[commands]\ntest = "python -m pytest -q"\nrequired_commands = "{required_command}"\n'
        '[verification_rules]\nrequired_commands = ["test"]\n',
        encoding="utf-8",
    )
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        '[security]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    coordination_id = resolve_project_context(project_root, state_dir).coordination_id
    assert isinstance(coordination_id, str) and coordination_id
    task_id = "task-http-completion"
    test_dir = project_root / "tests"
    test_dir.mkdir()
    (test_dir / "test_project_rules.py").write_text(
        "def test_project_rule():\n    assert 2 + 2 == 4\n",
        encoding="utf-8",
    )
    review_dir = project_root / "review"
    review_dir.mkdir()
    (review_dir / "reviewed.py").write_text("value = 1\n", encoding="utf-8")
    app.agent_tasks.create(
        GoalContract(
            goal="verify configured project rules",
            acceptance_criteria=("test", "required_commands"),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "test": {"evidence_type": "test"},
                "required_commands": {"evidence_type": "source_review"},
            }}},
        ),
        ScopeContext(task_id=task_id, repository_id=coordination_id, session_id="session-http-completion"),
        task_id=task_id,
        actor="agent",
        repo_root=str(project_root),
    )
    command_result = app.commands.run_project_command(
        "test",
        str(project_root),

        task_id=task_id,
        criterion="test",
        timeout=60,
        force=True,
    )
    assert command_result.get("success") is True, command_result
    command_receipt = command_result.get("verification_receipt")
    assert isinstance(command_receipt, dict)
    repository_revision = str(command_receipt.get("repository_revision") or "")
    assert repository_revision
    acceptance_result = app.commands.run_project_command(
        "required_commands", str(project_root), task_id=task_id,
        criterion="required_commands", timeout=60, force=True,
    )
    assert acceptance_result.get("success") is True, acceptance_result
    review_receipt = acceptance_result.get("verification_receipt")
    assert isinstance(review_receipt, dict), acceptance_result
    assert review_receipt["repository_revision"] == repository_revision
    task = app.agent_tasks.get(task_id)
    assert task is not None
    state_data = dict(task.checkpoint.state_data)
    state_data["repository_revision"] = repository_revision
    state_data["memory_audit"] = {"used_ids": [], "not_used_reason": "Isolated verification fixture uses no memory."}
    app.agent_tasks.checkpoint(
        task_id,
        TaskCheckpoint(phase=task.checkpoint.phase, state_data=state_data),
        actor="agent",
        idempotency_key="http-test-revision",
    )
    project = resolve_project_context(project_root, state_dir)
    preflight = evaluate_project_completion(
        app.agent_verification,
        project.settings,
        task_id=task_id,
        repository_revision=repository_revision,
        project_config_digest=project.config_digest,
        configured_environment_sha256={
            name: project_command_environment_sha256(project.settings, name)
            for name in project.settings.commands
        },
        project_root=project_root,
    )
    assert preflight.complete, (preflight.unsatisfied_criteria, preflight.stale_criteria)
    monkeypatch.setattr(
        http_server,
        "_completion_revision_or_stop",
        lambda *_args: (repository_revision, None),
    )
    old_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        claim = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "claim", "task_id": task_id, "root": str(project_root),
                "owner": "agent", "session_id": "session-http-completion",
                "client_instance_id": "receipt-test",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "agent"},
            method="POST",
        )
        with urllib.request.urlopen(claim, timeout=5) as response:
            attempt_fence = json.loads(response.read().decode("utf-8"))["attempt_fence"]
        mismatch = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "complete", "task_id": task_id, "root": str(project_root),
                "expected_criteria": ["different criterion"],
                "expected_binding": {"goal": "verify configured project rules", "session_id": "session-http-completion"},
                "attempt_fence": attempt_fence,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "agent"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(mismatch, timeout=5)
        assert rejected.value.code == 400
        assert "acceptance criteria" in rejected.value.read().decode("utf-8")
        rejected.value.close()
        assert app.agent_tasks.get(task_id).status.value != "completed"
        assert app.agent_tasks.get(task_id).owner == "agent"
        adoption = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "complete", "task_id": task_id, "root": str(project_root),
                "expected_criteria": ["required_commands"], "allow_adopt": True,
                "expected_binding": {"goal": "verify configured project rules", "session_id": "session-http-completion"},
                "attempt_fence": attempt_fence,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "different-agent"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as adoption_rejected:
            urllib.request.urlopen(adoption, timeout=5)
        assert adoption_rejected.value.code == 409
        assert json.loads(adoption_rejected.value.read().decode("utf-8"))["error_code"] == "task_fence_required"
        adoption_rejected.value.close()
        assert app.agent_tasks.get(task_id).owner == "agent"
        wrong_binding = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({"action": "complete", "task_id": task_id, "root": str(project_root),
                "expected_criteria": ["required_commands"],
                "expected_binding": {"goal": "verify configured project rules", "session_id": "other"}}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "agent"}, method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as binding_rejected:
            urllib.request.urlopen(wrong_binding, timeout=5)
        assert binding_rejected.value.code == 409
        binding_rejected.value.close()
        assert app.agent_tasks.get(task_id).status.value != "completed"
        stale_root = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "complete", "task_id": task_id, "root": str(project_root),
                "expected_root": str(tmp_path / "stale-project-root"),
                "expected_criteria": ["test", "required_commands"],
                "attempt_fence": attempt_fence, "idempotency_key": "reject-stale-root",
                "expected_binding": {
                    "goal": "verify configured project rules",
                    "session_id": "session-http-completion",
                },
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "agent"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as stale_root_rejected:
            urllib.request.urlopen(stale_root, timeout=5)
        assert stale_root_rejected.value.code == 400
        stale_root_rejected.value.close()
        assert app.agent_tasks.get(task_id).status.value != "completed"
        valid_completion = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "complete", "task_id": task_id, "root": str(project_root),
                "expected_root": str(project_root.resolve()),
                "expected_criteria": ["test", "required_commands"],
                "attempt_fence": attempt_fence, "idempotency_key": "complete-verified-project",
                "expected_binding": {
                    "goal": "verify configured project rules",
                    "session_id": "session-http-completion",
                },
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "agent"},
            method="POST",
        )
        # Formal completion persists several fenced transitions and can exceed 5s on Windows.
        with urllib.request.urlopen(valid_completion, timeout=30) as response:
            completion = json.loads(response.read().decode("utf-8"))
        assert completion["success"] is True
        assert completion["task"]["status"] == "completed"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = old_app

    stored = app.agent_tasks.get(task_id)
    assert stored is not None
    assert stored.checkpoint.state_data["repo_root"] == str(project_root.resolve())
    assert stored.checkpoint.state_data["repository_revision"] == repository_revision
    result = app.agent_verification.completion(
        task_id, current_revision=repository_revision, current_mutation_generation=0
    )
    assert result.complete is True
    assert {receipt.evidence_id for receipt in result.receipts} == {
        review_receipt["evidence_id"],
        command_receipt["evidence_id"],
    }


def test_http_task_mutations_reject_wrong_or_missing_session_binding(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "repo-session-checkpoint"
    project_root.mkdir()
    bootstrap_project(project_root)
    state_dir = tmp_path / "state-session-checkpoint"
    state_dir.mkdir()
    config_path = tmp_path / "session-checkpoint.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n[security]\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    task_id = "task-session-checkpoint"
    app.agent_tasks.create(
        task_contract("session-bound task", acceptance_criteria=("check",)),
        ScopeContext(task_id=task_id, session_id="session-owner"),
        task_id=task_id,
        actor="opencode-local",
        repo_root=str(project_root),
    )
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "checkpoint",
                "task_id": task_id,
                "root": str(project_root),
                "session_id": "different-session",
                "checkpoint": {
                    "phase": "mutated",
                    "next_action": "should be rejected",
                    "affected_paths": [],
                    "evidence_ids": [],
                    "blockers": [],
                    "state_data": {"writer": "wrong-session"},
                },
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "opencode-local"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(request, timeout=5)
        assert rejected.value.code == 409
        rejected.value.close()
        assert app.agent_tasks.get(task_id).checkpoint.phase != "mutated"
        request.data = json.dumps({
            "action": "checkpoint",
            "task_id": task_id,
            "root": str(project_root),
            "checkpoint": {
                "phase": "missing-session",
                "next_action": "must be rejected",
                "affected_paths": [],
                "evidence_ids": [],
                "blockers": [],
                "state_data": {"writer": "missing-session"},
            },
        }).encode("utf-8")
        with pytest.raises(urllib.error.HTTPError) as missing_session:
            urllib.request.urlopen(request, timeout=5)
        assert missing_session.value.code == 409
        missing_session.value.close()
        assert app.agent_tasks.get(task_id).checkpoint.phase != "missing-session"
        request.data = json.dumps({
            "action": "fail",
            "task_id": task_id,
            "root": str(project_root),
            "reason": "must not fail a different session's task",
        }).encode("utf-8")
        with pytest.raises(urllib.error.HTTPError) as missing_fail_session:
            urllib.request.urlopen(request, timeout=5)
        assert missing_fail_session.value.code == 409
        missing_fail_session.value.close()
        assert app.agent_tasks.get(task_id).status.value == "planned"
        mutation_payloads = {
            "transition": {"status": "active", "reason": "session guard"},
            "claim": {"owner": "another-agent"},
            "adopt": {"owner": "another-agent"},
            "complete": {"expected_binding": {"goal": "session-bound task"}},
            "fail": {"reason": "session guard"},
            "rollback": {"reason": "session guard"},
            "resume": {},
            "heartbeat": {"ttl_seconds": 60},
            "cleanup_worktree": {"delete_branch": False},
            "checkpoint": {"checkpoint": {
                "phase": "must-not-apply",
                "next_action": "reject wrong session",
                "affected_paths": [],
                "evidence_ids": [],
                "blockers": [],
                "state_data": {},
            }},
        }
        for action, extra in mutation_payloads.items():
            for session in (None, "different-session"):
                payload = {"action": action, "task_id": task_id, "root": str(project_root), **extra}
                if session is not None:
                    if action == "complete":
                        payload["expected_binding"]["session_id"] = session
                    else:
                        payload["session_id"] = session
                request.data = json.dumps(payload).encode("utf-8")
                with pytest.raises(urllib.error.HTTPError) as rejected_mutation:
                    urllib.request.urlopen(request, timeout=5)
                assert rejected_mutation.value.code == 409
                error = json.loads(rejected_mutation.value.read().decode("utf-8"))
                rejected_mutation.value.close()
                assert error["error_code"] == "task_session_binding_mismatch"
                assert error["mutation_applied"] is False
        assert app.agent_tasks.get(task_id).status.value == "planned"
        assert app.agent_tasks.get(task_id).checkpoint.phase != "must-not-apply"
        claim_request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps({
                "action": "claim", "task_id": task_id, "root": str(project_root),
                "owner": "opencode-local", "session_id": "session-owner",
                "client_instance_id": "checkpoint-test",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LocalAI-Agent": "opencode-local"},
            method="POST",
        )
        with urllib.request.urlopen(claim_request, timeout=5) as response:
            attempt_fence = json.loads(response.read().decode("utf-8"))["attempt_fence"]
        request.data = json.dumps({
            "action": "get", "task_id": task_id, "root": str(project_root),
        }).encode("utf-8")
        with urllib.request.urlopen(request, timeout=5) as response:
            expected_revision = json.loads(response.read().decode("utf-8"))["task"]["checkpoint_revision"]
        request.data = json.dumps({
            "action": "checkpoint", "task_id": task_id, "root": str(project_root),
            "session_id": "session-owner", "attempt_fence": attempt_fence,
            "expected_binding": {"goal": "session-bound task", "session_id": "session-owner"},
            "expected_root": str(project_root), "expected_criteria": ["check"],
            "idempotency_key": "checkpoint-without-revision",
            "checkpoint": {
                "phase": "missing-revision", "next_action": "must be rejected",
                "affected_paths": [], "evidence_ids": [], "blockers": [], "state_data": {},
            },
        }).encode("utf-8")
        with pytest.raises(urllib.error.HTTPError) as missing_revision:
            urllib.request.urlopen(request, timeout=5)
        assert missing_revision.value.code == 409
        assert json.loads(missing_revision.value.read().decode("utf-8"))["error_code"] == "task_checkpoint_revision_required"
        missing_revision.value.close()
        assert app.agent_tasks.get(task_id).checkpoint.phase != "missing-revision"
        request.data = json.dumps({
            "action": "checkpoint",
            "task_id": task_id,
            "root": str(project_root),
            "session_id": "session-owner",
            "attempt_fence": attempt_fence,
            "expected_revision": expected_revision,
            "expected_binding": {"goal": "session-bound task", "session_id": "session-owner"},
            "expected_root": str(project_root), "expected_criteria": ["check"],
            "idempotency_key": "checkpoint-current-revision",
            "checkpoint": {
                "phase": "verified",
                "next_action": "continue bound session",
                "affected_paths": [],
                "evidence_ids": [],
                "blockers": [],
                "state_data": {"writer": "bound-session"},
            },
        }).encode("utf-8")
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 200
        assert app.agent_tasks.get(task_id).checkpoint.phase == "verified"

        stale_task = app.agent_tasks.get(task_id)
        stale_checkpoint = stale_task.checkpoint.to_dict()
        expected_revision = hashlib.sha256(
            json.dumps(stale_checkpoint, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        request.data = json.dumps({
            "action": "get", "task_id": task_id, "root": str(project_root),
        }).encode("utf-8")
        with urllib.request.urlopen(request, timeout=5) as response:
            assert json.loads(response.read().decode("utf-8"))["task"]["checkpoint_revision"] == expected_revision
        newer_checkpoint = TaskCheckpoint.from_dict({
            **stale_checkpoint, "phase": "newer", "next_action": "keep newer checkpoint",
        })
        other_store = TaskStore(AgentStateStore(app.agent_state.db_path))
        other_store.checkpoint(task_id, newer_checkpoint, actor="opencode-local")
        request.data = json.dumps({
            "action": "checkpoint",
            "task_id": task_id,
            "root": str(project_root),
            "session_id": "session-owner",
            "expected_revision": expected_revision,
            "attempt_fence": attempt_fence,
            "expected_binding": {"goal": "session-bound task", "session_id": "session-owner"},
            "expected_root": str(project_root), "expected_criteria": ["check"],
            "idempotency_key": "checkpoint-stale-revision",
            "checkpoint": {
                **stale_checkpoint,
                "phase": "stale",
                "next_action": "must not overwrite a newer checkpoint",
            },
        }).encode("utf-8")
        with pytest.raises(urllib.error.HTTPError) as stale_write:
            urllib.request.urlopen(request, timeout=5)
        assert stale_write.value.code == 409, stale_write.value.read().decode("utf-8")
        stale_write.value.close()
        assert app.agent_tasks.get(task_id).checkpoint.phase == "newer"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = previous_app
