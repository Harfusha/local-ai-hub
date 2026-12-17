from __future__ import annotations

import json
import hashlib
from pathlib import Path
import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import (
    build_historical_verification,
    build_project_task_record,
    competing_project_task_attempts,
    list_project_tasks,
    load_project_task,
    validate_project_task_payload,
)
from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError


def _setup_repo(tmp_path: Path) -> RepoKnowledgeStore:
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/agent-os/tasks").mkdir(parents=True)
    return RepoKnowledgeStore(root)


def test_build_and_validate_canonical_task(tmp_path: Path):
    store = _setup_repo(tmp_path)
    task_input = {
        "task_id": "task-v4-core",
        "status": "planned",
        "contract": {
            "goal": "Implement Git-first Agent OS",
            "description": "Full durable state migration",
            "acceptance_criteria": ["All tasks in git", "No private leaks"],
            "non_goals": ["Changing model routes"],
            "constraints": ["Offline migration first"],
            "risk_profile": "high",
        },
        "checkpoint": {
            "phase": "implementation",
            "next_action": "write tests",
            "blockers": [],
            "affected_paths": ["src/local_ai_hub/repo_project_tasks.py"],
        },
    }
    record = build_project_task_record(store, task_input)
    assert record["kind"] == "task"
    assert record["id"] == "task-v4-core"
    assert record["payload"]["contract"]["goal"] == "Implement Git-first Agent OS"

    # Save to disk and verify loading
    task_file = store.root / ".local-ai-hub/agent-os/tasks/task-v4-core.json"
    task_file.write_text(json.dumps(record, indent=2), encoding="utf-8")

    loaded = load_project_task(store.root, "task-v4-core")
    assert loaded["id"] == "task-v4-core"

    all_tasks = list_project_tasks(store.root)
    assert len(all_tasks) == 1
    assert all_tasks[0]["id"] == "task-v4-core"


def test_sibling_attempts_detected_even_when_started_from_different_parent_revisions():
    tasks = [{"kind": "task", "payload": {
        "task_id": task_id,
        "previous_attempt": {"attempt_id": "task-parent", "parent_revision": revision},
    }} for task_id, revision in (("attempt-a", "a" * 64), ("attempt-b", "b" * 64))]
    assert competing_project_task_attempts(tasks) == {
        "attempt-a": ["attempt-a", "attempt-b"],
        "attempt-b": ["attempt-a", "attempt-b"],
    }


def test_project_task_inventory_fails_closed_on_invalid_json(tmp_path: Path):
    store = _setup_repo(tmp_path)
    (store.root / ".local-ai-hub/agent-os/tasks/task-broken.json").write_text("{broken", encoding="utf-8")

    with pytest.raises(RepoPlanValidationError):
        list_project_tasks(store.root)


def test_canonical_task_rejects_legacy_in_progress_status(tmp_path: Path):
    store = _setup_repo(tmp_path)
    record = build_project_task_record(store, {
        "task_id": "task-status-contract",
        "status": "planned",
        "contract": {
            "goal": "Enforce canonical task statuses",
            "description": "No runtime legacy aliases",
            "acceptance_criteria": ["Legacy aliases are rejected"],
            "non_goals": [],
            "constraints": [],
            "risk_profile": "normal",
        },
        "checkpoint": {
            "phase": "test",
            "next_action": "validate status",
            "blockers": [],
            "affected_paths": [],
        },
    })
    record["payload"]["status"] = "in_progress"

    with pytest.raises(RepoPlanValidationError):
        validate_project_task_payload(record)


def test_canonical_task_rejects_malformed_historical_verification(tmp_path: Path):
    store = _setup_repo(tmp_path)
    record = build_project_task_record(store, {
        "task_id": "task-history-contract", "status": "completed",
        "contract": {"goal": "Check history", "acceptance_criteria": ["Verified"]},
        "checkpoint": {"phase": "completed", "next_action": "", "blockers": [], "affected_paths": []},
    })
    record["payload"]["historical_verification"] = [{
        "criterion_digest": [], "revision_digest": "a" * 64,
        "evidence_type": [], "reported_pass": True,
    }]

    with pytest.raises(RepoPlanValidationError):
        validate_project_task_payload(record)


def test_completed_task_verification_summary_is_scoped_and_redacted():
    task = {
        "task_id": "task-remediation",
        "status": "completed",
        "contract": {
            "acceptance_criteria": ["Recheck finding"],
            "slo_profile": {"verified_execution": {
                "version": 1,
                "units": {"Recheck finding": {"evidence_type": "test"}},
            }},
        },
        "verification_receipts": {"Recheck finding": "receipt-private"},
    }
    receipt = {
        "receipt_id": "receipt-private",
        "task_id": "task-remediation",
        "criterion": "Recheck finding",
        "repository_revision": "a" * 40,
        "evidence_type": "test",
        "passed": True,
        "evidence_id": "private-evidence",
        "command_id": "private-command",
        "details": {"token": "private-secret"},
    }

    source_snapshot = "b" * 64
    summary = build_historical_verification(task, [receipt], source_snapshot_id=source_snapshot)

    assert summary == [{
        "criterion_digest": hashlib.sha256(b"Recheck finding").hexdigest(),
        "revision_digest": hashlib.sha256(b"a" * 40).hexdigest(),
        "source_snapshot_digest": source_snapshot,
        "evidence_type": "test",
        "reported_pass": True,
    }]
    assert "receipt-private" not in repr(summary)
    assert "private-evidence" not in repr(summary)
    assert "private-command" not in repr(summary)
    assert "private-secret" not in repr(summary)


def test_completed_task_without_verified_execution_has_no_verification_summaries():
    task = {
        "task_id": "task-ordinary-completion",
        "status": "completed",
        "contract": {"acceptance_criteria": ["Routine change"]},
        "verification_receipts": {"Routine change": "receipt-private"},
    }
    receipt = {
        "receipt_id": "receipt-private",
        "task_id": "task-ordinary-completion",
        "criterion": "Routine change",
        "repository_revision": "a" * 40,
        "evidence_type": "test",
        "passed": True,
    }

    assert build_historical_verification(
        task, [receipt], source_snapshot_id="b" * 64,
    ) == []


def test_completed_task_with_malformed_explicit_verified_execution_is_rejected():
    task = {
        "task_id": "task-invalid-execution-contract",
        "status": "completed",
        "contract": {
            "acceptance_criteria": ["Routine change"],
            "slo_profile": {"verified_execution": {"version": 1, "units": {}}},
        },
        "verification_receipts": {},
    }

    with pytest.raises(RepoPlanValidationError, match="Invalid completed task verification graph"):
        build_historical_verification(task, [], source_snapshot_id="b" * 64)


def test_task_validation_rejects_missing_criteria(tmp_path: Path):
    store = _setup_repo(tmp_path)
    invalid_task = {
        "task_id": "task-invalid",
        "status": "planned",
        "contract": {
            "goal": "Missing criteria",
            "description": "",
            "acceptance_criteria": [],
            "non_goals": [],
            "constraints": [],
            "risk_profile": "normal",
        },
        "checkpoint": {
            "phase": "", "next_action": "", "blockers": [], "affected_paths": [],
        },
    }
    invalid_task["contract"]["slo_profile"] = {"verified_execution": {"version": 1, "units": {}}}
    with pytest.raises(RepoPlanValidationError, match="at least one acceptance criterion"):
        build_project_task_record(store, invalid_task)

def test_routine_project_task_needs_no_acceptance_criteria(tmp_path: Path):
    store = _setup_repo(tmp_path)
    task = {
        "task_id": "routine-task",
        "status": "planned",
        "contract": {
            "goal": "Answer a question", "description": "",
            "acceptance_criteria": [], "constraints": [], "non_goals": [], "risk_profile": "normal",
        },
        "checkpoint": {"phase": "", "next_action": "", "blockers": [], "affected_paths": []},
    }
    record = build_project_task_record(store, task)
    validate_project_task_payload(record)
    formal = dict(record)
    formal["payload"] = {**record["payload"], "contract": {**record["payload"]["contract"], "slo_profile": {
        "verified_execution": {"version": 1, "units": {}},
    }}}
    with pytest.raises(RepoPlanValidationError, match="acceptance criterion"):
        validate_project_task_payload(formal)
