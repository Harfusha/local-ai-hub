from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import (
    CompletionGateError,
    GoalContract,
    TaskCheckpoint,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.repo_knowledge import RepoKnowledgeStore


def _task_with_memory(tmp_path, task_id: str, monkeypatch, *, audited: bool = True):
<<<<<<< HEAD
    repository_root = tmp_path.resolve()
    project_dir = repository_root / ".local-ai-hub"
    project_dir.mkdir()
    (project_dir / "project.json").write_text(
        '{"schema_version":1,"project_id":"608c48ba-c68d-4551-8643-4a53b57b6510","mode":"shared"}',
        encoding="utf-8",
    )
<<<<<<< HEAD
=======
    repository_root = tmp_path / "repo"
    repository_root.mkdir()
    project_dir = repository_root / ".local-ai-hub"
    project_dir.mkdir()
    (project_dir / ".gitignore").write_text("local/\n", encoding="utf-8")
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
    (repository_root / ".local-ai.toml").write_text(
        '[commands.test]\nargv = ["python", "-B", "-c", "print(1)"]\n',
        encoding="utf-8",
    )
<<<<<<< HEAD
<<<<<<< HEAD
    (repository_root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
=======
    (repository_root / ".gitignore").write_text(
        ".local-ai-hub/local/\n.pytest_cache/\n__pycache__/\n", encoding="utf-8"
    )
>>>>>>> codex/pr9-v4-snapshot
=======
    (repository_root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
>>>>>>> codex/pr9-v4-clean-publish
    (repository_root / "test_completion.py").write_text(
        "def test_completion_evidence():\n    assert True\n", encoding="utf-8"
    )
    subprocess.run(["git", "init", "--quiet"], cwd=repository_root, check=True)
    subprocess.run(["git", "config", "user.name", "Hub test"], cwd=repository_root, check=True)
    subprocess.run(["git", "config", "user.email", "hub-test@example.invalid"], cwd=repository_root, check=True)
<<<<<<< HEAD
<<<<<<< HEAD
    subprocess.run(["git", "add", ".gitignore", ".local-ai.toml", "test_completion.py"], cwd=repository_root, check=True)
=======
    subprocess.run(["git", "add", ".gitignore", ".local-ai.toml", ".local-ai-hub/.gitignore", "test_completion.py"], cwd=repository_root, check=True)
>>>>>>> codex/pr9-v4-snapshot
=======
    subprocess.run(["git", "add", ".gitignore", ".local-ai.toml", "test_completion.py"], cwd=repository_root, check=True)
>>>>>>> codex/pr9-v4-clean-publish
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize receipt fixture"], cwd=repository_root, check=True)
    project_id = "608c48ba-c68d-4551-8643-4a53b57b6510"
    RepoKnowledgeStore(repository_root).bootstrap(
        project_id, mode="shared", owner="fixture", idempotency_key="bootstrap-project",
        authorize_write=lambda: True,
    )
    subprocess.run(["git", "add", "."], cwd=repository_root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "bootstrap project identity"], cwd=repository_root, check=True)
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repository_root, check=True, text=True, capture_output=True
    ).stdout.strip()
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repository_root, check=True, text=True, capture_output=True
    ).stdout.strip()
    coordination_id = project_id
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state, task_store=tasks)
    verifier.artifact_store = artifacts
    tasks.verification_store = verifier
    monkeypatch.setattr(
        tasks,
        "_task_memory_context",
        lambda *_args, **_kwargs: {
            "schema_version": 2,
            "context": {
                "root": str(repository_root),
                "coordination_id": coordination_id,
                "task_id": task_id,
                "session_id": "",
                "clone_id": "",
                "worktree_id": "",
                "branch": "",
            },
            "instruction": "Use memory carefully",
            "items": [{"id": "mem-1", "volatile": False}],
            "warnings": [],
            "estimated_tokens": 1,
        },
    )
    task = tasks.create(
        GoalContract(
            goal="validate completion",
            acceptance_criteria=("tests",),
            slo_profile={"verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}}},
        ),
        ScopeContext(repository_id=coordination_id, task_id=task_id),
        task_id=task_id,
        actor="test-agent",
        repo_root=str(repository_root),
        repository_revision=revision,
    )
    state_data = {"repository_revision": revision, "mutation_generation": 0}
    if audited:
        state_data["memory_audit"] = {"used_ids": ["mem-1"]}
    state_data["memory_context"] = task.checkpoint.state_data["memory_context"]
    checkpoint = TaskCheckpoint(state_data=state_data)
    if audited:
        tasks.checkpoint(
            task.task_id, checkpoint, actor="test",
            idempotency_key=f"{task_id}-receipt-context",
        )
    else:
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-snapshot
        tasks.checkpoint(
            task.task_id, checkpoint, actor="test",
            idempotency_key=f"{task_id}-receipt-context",
        )
<<<<<<< HEAD
        assert tasks.get(task.task_id).checkpoint.state_data["memory_audit_pending"] is True
=======
        # Work may be checkpointed before the memory audit is finished;
        # completion must still reject the resulting pending audit below.
        pending = tasks.checkpoint(
            task.task_id, checkpoint, actor="test",
            idempotency_key=f"{task_id}-receipt-context",
        )
        assert pending.checkpoint.state_data["memory_audit_pending"] is True
        assert "memory_audit" not in pending.checkpoint.state_data
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-snapshot
    broker = CommandBroker(
        {
            "commands": {"enabled": True, "allow_read": True, "allow_validation": True},
            "server": {"state_dir": str(tmp_path / "command-state")},
        },
        artifacts,
        type(
            "_RepoState",
            (),
            {
                "fingerprint": lambda _self, cwd: {
                    "fingerprint": subprocess.run(
                        ["git", "rev-parse", "HEAD"],
                        cwd=cwd,
                        check=True,
                        text=True,
                        capture_output=True,
                    ).stdout.strip(),
                    "root": str(cwd),
                }
            },
        )(),
    )
    broker.set_task_store(tasks)
    broker.set_verification_store(verifier)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)
    result = broker.run(
        f'"{sys.executable}" -B -m pytest -q test_completion.py',
        str(repository_root),
        timeout=60,
        task_id=task.task_id,
        criterion="tests",
    )
    assert result.get("success") is True, result.get("error")
    assert isinstance(result.get("verification_receipt"), dict)
    return state, tasks, task


def test_validate_completion_rejects_missing_memory_audit_without_transition(
    tmp_path, monkeypatch
):
    state, tasks, task = _task_with_memory(
        tmp_path, "validate-memory-audit", monkeypatch, audited=False
    )
    before = tasks.get(task.task_id)
    before_events = state.events(f"task:{task.task_id}")

    with pytest.raises(CompletionGateError, match="requires checkpoint memory_audit"):
        tasks.validate_completion(task.task_id)

    after = tasks.get(task.task_id)
    assert after == before
    assert after.status is TaskStatus.PLANNED
    assert state.events(f"task:{task.task_id}") == before_events


def test_validate_completion_accepts_audited_memory_and_persisted_receipt_without_transition(
    tmp_path, monkeypatch
):
    state, tasks, task = _task_with_memory(
        tmp_path, "validate-audited-completion", monkeypatch
    )
    before = tasks.get(task.task_id)
    before_events = state.events(f"task:{task.task_id}")

    validated = tasks.validate_completion(task.task_id)

    assert validated == before
    assert validated.status is TaskStatus.PLANNED
    assert state.events(f"task:{task.task_id}") == before_events


def test_terminal_transition_accepts_valid_memory_audit_and_persisted_receipt(
    tmp_path, monkeypatch
):
    state, tasks, task = _task_with_memory(
        tmp_path, "terminal-valid-memory-completion", monkeypatch
    )
    tasks.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="start",
        actor="test-agent",
        idempotency_key="activate",
    )
    tasks.transition(
        task.task_id,
        TaskStatus.VERIFYING,
        reason="ready",
        actor="test-agent",
        idempotency_key="verify",
    )

    completed = tasks.transition(
        task.task_id,
        TaskStatus.COMPLETED,
        reason="verified",
        actor="test-agent",
        idempotency_key="complete",
    )

    assert completed.status is TaskStatus.COMPLETED
    assert state.events(f"task:{task.task_id}")[-1].kind == "task.transitioned"
