"""Local checkpoint references survive refresh without becoming Git proof."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskCheckpoint, TaskStore
from local_ai_hub.evidence import EvidenceStore, is_current_evidence_id
from local_ai_hub.repo_agent_state import rebuild_agent_state_projection
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from tests.agent_fixture_support import bootstrap_project, task_contract


@pytest.fixture
def checkpointed_task(tmp_path: Path):
    root = tmp_path / "repo"
    project_id = bootstrap_project(root)
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
    source = root / "module.py"
    source.write_bytes(b"value = 1\n")
    state = tmp_path / "state"
    evidence = EvidenceStore(state)
    evidence_id = evidence.put(str(root), {
        "path": "module.py", "text": "value = 1\n",
        "file_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "start_line": 1, "end_line": 1,
    })
    assert evidence_id and is_current_evidence_id(evidence_id, evidence)
    tasks = TaskStore(AgentStateStore(state / "agent_state.sqlite"))
    task = tasks.create(
        task_contract("Preserve checkpoint source references"),
        ScopeContext(repository_id=project_id), task_id="task-evidence", repo_root=str(root),
    )
    tasks.checkpoint(task.task_id, TaskCheckpoint(
        phase="implementation", next_action="review source", affected_paths=("module.py",),
        evidence_ids=(evidence_id,), state_data={"progress": "source inspected"},
    ))
    return root, state, source, evidence, evidence_id, tasks, task.task_id


def test_projection_preserves_local_evidence_without_publishing_ids(checkpointed_task):
    root, state, _source, evidence, evidence_id, tasks, task_id = checkpointed_task

    assert rebuild_agent_state_projection(root, state)["success"]
    task = tasks.get(task_id, repo_root=str(root))

    assert task.checkpoint.evidence_ids == (evidence_id,)
    assert task.checkpoint.state_data["progress"] == "source inspected"
    assert is_current_evidence_id(evidence_id, evidence)
    portable = (root / ".local-ai-hub" / "agent-os" / "tasks" / f"{task_id}.json").read_text()
    assert evidence_id not in portable
    assert "evidence_ids" not in json.loads(portable)["payload"]["checkpoint"]


def test_retained_source_reference_becomes_stale_after_source_edit(checkpointed_task):
    root, state, source, evidence, evidence_id, tasks, task_id = checkpointed_task
    source.write_bytes(b"value = 2\n")

    assert rebuild_agent_state_projection(root, state)["success"]
    task = tasks.get(task_id, repo_root=str(root))

    assert task.checkpoint.evidence_ids == (evidence_id,)
    assert not is_current_evidence_id(evidence_id, evidence)
    assert evidence.get(evidence_id, verify=True)["stale"] is True
    assert task.verification_receipts == {}


@pytest.mark.parametrize("change", ["checkpoint", "contract"])
def test_changed_portable_task_does_not_inherit_local_evidence(checkpointed_task, change):
    root, state, _source, _evidence, _evidence_id, tasks, task_id = checkpointed_task
    knowledge = RepoKnowledgeStore(root)
    existing = knowledge.get("task", task_id, verify_sources=False)
    record = existing["record"]
    if change == "checkpoint":
        record["payload"]["checkpoint"]["next_action"] = "inspect a different subject"
    else:
        record["payload"]["contract"]["goal"] = "Resolve a different obligation"
    saved = knowledge.save(
        record, expected_revision=existing["revision"], owner="fixture",
        idempotency_key=f"external-{change}", authorize_write=lambda: True,
    )
    assert saved["success"] is True

    assert rebuild_agent_state_projection(root, state)["success"]
    assert tasks.get(task_id, repo_root=str(root)).checkpoint.evidence_ids == ()


def test_fresh_checkout_rebuild_has_no_physical_evidence_ids(checkpointed_task, tmp_path):
    root, _state, _source, _evidence, _evidence_id, _tasks, task_id = checkpointed_task
    subprocess.run(
        ["git", "-C", str(root), "add", "--", ".local-ai-hub", "module.py"],
        check=True, capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-qm", "Publish canonical task fixture"],
        check=True, capture_output=True,
    )
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(root), str(clone)],
        check=True, capture_output=True,
    )
    state = tmp_path / "clone-state"

    assert rebuild_agent_state_projection(clone, state)["success"]
    tasks = TaskStore(AgentStateStore(state / "agent_state.sqlite"))
    task = tasks.get(task_id, repo_root=str(clone))

    assert task.checkpoint.evidence_ids == ()
    assert task.verification_receipts == {}


def test_rebound_worktree_scope_cannot_inherit_local_evidence(checkpointed_task):
    root, state, _source, _evidence, _evidence_id, tasks, task_id = checkpointed_task
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
        raw = connection.execute(
            "SELECT checkpoint FROM agent_tasks_projection WHERE task_id=?", (task_id,),
        ).fetchone()[0]
        checkpoint = json.loads(raw)
        checkpoint["state_data"]["_agent_task_scope"]["worktree_id"] = "other-worktree"
        connection.execute(
            "UPDATE agent_tasks_projection SET checkpoint=? WHERE task_id=?",
            (json.dumps(checkpoint), task_id),
        )
        connection.commit()

    assert rebuild_agent_state_projection(root, state)["success"]
    assert tasks.get(task_id, repo_root=str(root)).checkpoint.evidence_ids == ()
