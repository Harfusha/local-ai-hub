from __future__ import annotations

import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskCheckpoint, TaskStatus, TaskStore
from local_ai_hub.agent_verification import (
    VerificationReceipt,
    VerificationStore,
)
from local_ai_hub.repo_plan.agent_bridge import TaskBindingManager
from local_ai_hub.repo_plan.storage import RepoPlanStorage
from local_ai_hub.repo_project_tasks import load_project_task
from tests.agent_fixture_support import bootstrap_project, task_contract


@pytest.mark.parametrize("bound_to_plan", (True, False), ids=("bound", "unbound"))
@pytest.mark.parametrize(
    "late_change",
    ("failed_receipt", "remove_artifact", "after_revalidation", "none"),
    ids=("late-receipt", "late-artifact-purge", "late-revalidation-artifact-purge", "success"),
)
def test_project_completion_keeps_canonical_and_sqlite_status_consistent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bound_to_plan: bool,
    late_change: str,
) -> None:
    from local_ai_hub.agent_tasks import CompletionGateError, ConcurrentTaskUpdateError

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    (repo_root / "README.md").write_text("project completion fixture\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(repo_root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_root), "config", "user.name", "Fixture"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_root), "config", "user.email", "fixture@example.invalid"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo_root), "add", "README.md"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_root), "commit", "--quiet", "-m", "initialize fixture"],
        check=True,
        capture_output=True,
    )
    revision = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()
    bootstrap_project(repo_root)

    criterion = "review project completion flow"
    plan_rel_path = ".local-ai-hub/plans/completion.plan.json"
    storage = RepoPlanStorage(repo_root)
    storage.save_plan_file(plan_rel_path, {
        "schema_version": 1,
        "id": "plan_completion",
        "title": "Completion atomicity",
        "description": "Project task fixture",
        "lifecycle": "active",
        "default_target_ref": "refs/heads/master",
        "spec_refs": [],
        "tasks": {
            "task_completion": {
                "title": "Verify completion",
                "description": "",
                "kind": "code",
                "work_status": "planned",
                "depends_on": [],
                "clarifications": [],
                "acceptance_criteria": [criterion],
                "verified_execution": {
                    "version": 1,
                    "profile": "custom",
                    "required_dimensions": [],
                    "units": {criterion: {
                        "dimension": "general",
                        "depends_on": [],
                        "priority": 0,
                        "evidence_type": "source_review",
                    }},
                },
                "next_action": "",
                "blocker": None,
                "deliveries": {},
            },
        },
    })

    task_id = "project-completion-atomicity"
    if bound_to_plan:
        TaskBindingManager(repo_root).bind_task(
            task_id, "plan_completion", "task_completion", plan_rel_path, contract_revision=1,
        )
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    store = TaskStore(state_store)
    task = store.create(
        task_contract(
            "Keep project and SQLite completion atomic",
            acceptance_criteria=(criterion,),
            evidence_type="source_review",
        ),
        ScopeContext(
            repository_id=str(repo_root),
            branch=subprocess.run(
                ["git", "-C", str(repo_root), "branch", "--show-current"],
                check=True,
                text=True,
                capture_output=True,
            ).stdout.strip(),
            task_id=task_id,
        ),
        task_id=task_id,
        repo_root=str(repo_root),
        repository_revision=revision,
    )
    store.transition(task_id, TaskStatus.ACTIVE, reason="start", actor=task.owner, idempotency_key="active")
    store.transition(task_id, TaskStatus.VERIFYING, reason="ready", actor=task.owner, idempotency_key="verifying")
    store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
        actor=task.owner,
        idempotency_key="verification-context",
    )

    artifact_store = ArtifactStore(tmp_path / "artifacts")
    proof = {
        "kind": "work_source_review",
        "passed": True,
        "task_id": task_id,
        "owner": task.owner,
        "repository_revision": revision,
        "mutation_generation": 0,
        "criteria": [criterion],
    }
    evidence_id = artifact_store.put_json(proof, kind="source_review")
    verifier = VerificationStore(state_store, task_store=store, artifact_store=artifact_store)
    store.set_verification_store(verifier)
    verifier.record(VerificationReceipt.create(
        task_id,
        criterion,
        evidence_id=evidence_id,
        repository_revision=revision,
        owner=task.owner,
        mutation_generation=0,
        evidence_type="source_review",
    ))

    def purge_artifact() -> None:
        with closing(artifact_store._connect()) as con:
            con.execute(
                "DELETE FROM artifact_paging_metadata WHERE artifact_id = ?",
                (evidence_id,),
            )
            removed = con.execute(
                f"DELETE FROM {artifact_store._table} WHERE artifact_id = ?",
                (evidence_id,),
            )
            assert removed.rowcount == 1
            con.commit()

    original_verify_completion = store._verify_completion

    def evaluate_then_apply_late_change(candidate, *, current_revision="", _operator_waiver=None):
        result = original_verify_completion(
            candidate,
            current_revision=current_revision,
            _operator_waiver=_operator_waiver,
        )
        assert result.complete is True
        if late_change == "failed_receipt":
            verifier.record(VerificationReceipt.create(
                task_id,
                criterion,
                passed=False,
                repository_revision=revision,
                owner=task.owner,
                mutation_generation=0,
                evidence_type="source_review",
            ), update_task=False)
        elif late_change == "remove_artifact":
            purge_artifact()
        return result

    if late_change != "none":
        monkeypatch.setattr(store, "_verify_completion", evaluate_then_apply_late_change)
    if late_change == "after_revalidation":
        original_publish = store._publish_project_task_update

        def publish_then_purge_after_revalidation(*args, **kwargs):
            result = original_publish(*args, **kwargs)
            if kwargs.get("prepare_only") is True:
                purge_artifact()
            return result

        monkeypatch.setattr(store, "_publish_project_task_update", publish_then_purge_after_revalidation)
    _, pending = store._plan_sync_paths(task_id)

    def complete_task() -> None:
        store.transition(
            task_id,
            TaskStatus.COMPLETED,
            reason=(
                f"{late_change} after completion evaluation"
                if late_change != "none" else "verified completion"
            ),
            actor=task.owner,
            idempotency_key=(
                f"late-project-{late_change}" if late_change != "none" else "verified-project-completion"
            ),
            _trusted_current_revision=revision,
        )

    completion_error: Exception | None = None
    if late_change == "failed_receipt":
        with pytest.raises(
            ConcurrentTaskUpdateError,
            match="verification receipts changed during transition; reload and retry",
        ):
            complete_task()
    elif late_change in {"remove_artifact", "after_revalidation"}:
        try:
            complete_task()
        except (CompletionGateError, ConcurrentTaskUpdateError) as exc:
            completion_error = exc
    else:
        complete_task()

    current = store.get(task_id)
    expected_status = TaskStatus.VERIFYING if late_change != "none" else TaskStatus.COMPLETED
    assert current is not None
    observed_state = {
        "sqlite_status": current.status.value,
        "project_status": load_project_task(repo_root, task_id)["payload"]["status"],
        "pending_plan_sync_intent": pending.exists(),
    }
    if bound_to_plan:
        plan, _ = storage.read_plan_file(plan_rel_path)
        observed_state["plan_status"] = plan["tasks"]["task_completion"]["work_status"]
    expected_state = {
        "sqlite_status": expected_status.value,
        "project_status": expected_status.value,
        "pending_plan_sync_intent": False,
    }
    if bound_to_plan:
        expected_state["plan_status"] = "done" if expected_status is TaskStatus.COMPLETED else "in_progress"
    assert observed_state == expected_state
    if late_change in {"remove_artifact", "after_revalidation"}:
        assert isinstance(completion_error, (CompletionGateError, ConcurrentTaskUpdateError)), (
            "completion accepted after its verification artifact was purged"
        )
