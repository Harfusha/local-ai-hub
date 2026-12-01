"""Server memory refreshes must require the agent's own usage declaration."""
from __future__ import annotations

import json
import subprocess

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import (
    CompletionGateError, GoalContract, TaskCheckpoint, TaskStore,
)


def _task_with_snapshot(tmp_path, monkeypatch, snapshot_kind):
    root = tmp_path / "repo"
    control = root / ".local-ai-hub"
    control.mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    for args in (
        ["init", "--quiet"], ["add", ".local-ai-hub"],
        ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "--quiet", "-m", "memory audit fixture"],
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    tasks = TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    snapshot = {"kind": snapshot_kind, "id": "memory-initial"}

    def collect(task_id, _contract, context, **_kwargs):
        return {
            "schema_version": 2,
            "context": {
                "root": str(root), "coordination_id": project_id, "task_id": task_id,
                "session_id": context.session_id, "clone_id": "", "worktree_id": "", "branch": "",
            },
            "items": [{"id": snapshot["id"], "volatile": False}] if snapshot["kind"] == "items" else [],
            "warnings": [{"code": "memory_context_unavailable"}] if snapshot["kind"] == "warnings" else [],
            "instruction": "Declare which advisory facts informed this attempt.",
            "estimated_tokens": 1,
        }

    monkeypatch.setattr(tasks, "_task_memory_context", collect)
    task = tasks.create(
        GoalContract(goal="Require an explicit memory audit", acceptance_criteria=("verified",),
                     slo_profile={"verified_execution": {
                         "version": 1, "units": {"verified": {"evidence_type": "test"}},
                     }}),
        ScopeContext(repository_id=project_id, task_id="memory-audit"),
        task_id="memory-audit", actor="agent", repo_root=str(root),
    )
    return tasks, task, snapshot, root


@pytest.mark.parametrize("operation", ["create", "resume", "session_repair"])
@pytest.mark.parametrize("snapshot_kind", ["items", "warnings", "empty"])
def test_fresh_memory_requires_explicit_audit_and_preserves_audited_history(
    tmp_path, monkeypatch, operation, snapshot_kind,
):
    tasks, task, snapshot, root = _task_with_snapshot(
        tmp_path, monkeypatch, snapshot_kind if operation == "create" else "items",
    )
    prior_audit = {"used_ids": ["memory-initial"]}
    if operation != "create":
        tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": prior_audit}))
        snapshot.update(kind=snapshot_kind, id="memory-refreshed")
        if operation == "resume":
            task = tasks.resume(task.task_id, actor="agent", idempotency_key="resume-memory")
        else:
            task = tasks.repair_missing_session(
                task.task_id, session_id="new-session", repo_root=str(root), actor="agent",
            )
        assert task.checkpoint.state_data["memory_audit_history"][-1] == prior_audit

    state_data = task.checkpoint.state_data
    assert "memory_audit" not in state_data
    assert state_data.get("memory_audit_pending", False) is (snapshot_kind != "empty")
    checkpointed = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="work"))
    assert checkpointed.checkpoint.state_data["memory_context"] == state_data["memory_context"]
    assert "memory_audit" not in checkpointed.checkpoint.state_data
    if snapshot_kind == "empty":
        tasks._validate_memory_audit(checkpointed)
        return

    with pytest.raises(CompletionGateError, match="requires checkpoint memory_audit"):
        tasks.validate_completion(task.task_id)
    audit = {"used_ids": [], "not_used_reason": "I verified the change against current source directly."}
    audited = tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": audit}))
    tasks._validate_memory_audit(audited)
    carried = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="verify"))
    assert carried.checkpoint.state_data["memory_audit"] == audit
    assert "memory_audit_pending" not in carried.checkpoint.state_data
