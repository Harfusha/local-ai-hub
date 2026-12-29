"""Persisted completion must preserve ambiguous receipt timestamps."""

from dataclasses import replace

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore
from local_ai_hub.artifacts import ArtifactStore


def test_persisted_completion_rejects_conflicting_same_time_receipts(tmp_path):
    state = AgentStateStore(tmp_path / "state.sqlite3", enabled=True)
    tasks = TaskStore(state)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    task_id, owner, criterion = "task-tie", "reviewer", "review docs"
    tasks.create(
        GoalContract(goal="Review", acceptance_criteria=(criterion,), slo_profile={
            "verified_execution": {"version": 1, "units": {criterion: {"evidence_type": "source_review"}}},
        }),
        ScopeContext(repository_id="", task_id=task_id), task_id=task_id, actor=owner,
    )
    evidence = artifacts.put_json({
        "kind": "work_source_review", "passed": True, "task_id": task_id,
        "owner": owner, "criteria": [criterion], "repository_revision": "rev-1", "mutation_generation": 0,
    }, kind="source_review")
    passed = VerificationReceipt(
        receipt_id="receipt-pass", task_id=task_id, criterion=criterion, owner=owner,
        evidence_id=evidence, evidence_type="source_review", observed_at=100.0, repository_revision="rev-1",
    )
    failed = VerificationReceipt(
        receipt_id="receipt-fail", task_id=task_id, criterion=criterion, owner=owner,
        evidence_type="source_review", observed_at=100.0, passed=False, repository_revision="rev-1",
    )
    verifier.record(passed)
    verifier.record(failed)
    result = verifier.completion(task_id, current_revision="rev-1")
    assert result.complete is False
    assert "review docs:receipt_timestamp_ambiguous" in result.hard_blockers
    verifier.record(replace(passed, receipt_id="receipt-newer", observed_at=101.0))
    assert verifier.completion(task_id, current_revision="rev-1").complete is True
