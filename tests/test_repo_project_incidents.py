from __future__ import annotations

import json
from pathlib import Path
import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_incidents import (
    build_project_incident_record,
    list_project_incidents,
    load_project_incident,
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
    (root / ".local-ai-hub/agent-os/incidents").mkdir(parents=True)
    return RepoKnowledgeStore(root)


def test_build_and_validate_canonical_incident(tmp_path: Path):
    store = _setup_repo(tmp_path)
    inc_input = {
        "incident_id": "inc-db-lock",
        "operation_class": "command",
        "error_class": "sqlite3.OperationalError",
        "signature_hash": "a1b2c3d4e5f60718293a",
        "resolved": True,
        "redacted_message": "database is locked under concurrent test run",
        "root_cause": "Unclosed SQLite connection in worker fixture",
        "verified_fix": "Add closing() context manager in pytest db teardown fixture",
        "confidence": 1.0,
        "affected_paths": ["tests/conftest.py"],
    }
    record = build_project_incident_record(store, inc_input)
    assert record["kind"] == "incident"
    assert record["id"] == "inc-db-lock"

    inc_file = store.root / ".local-ai-hub/agent-os/incidents/inc-db-lock.json"
    inc_file.write_text(json.dumps(record, indent=2), encoding="utf-8")

    loaded = load_project_incident(store.root, "inc-db-lock")
    assert loaded["id"] == "inc-db-lock"

    all_inc = list_project_incidents(store.root, resolved_only=True)
    assert len(all_inc) == 1
    assert all_inc[0]["payload"]["root_cause"] == "Unclosed SQLite connection in worker fixture"


<<<<<<< HEAD
def test_ignored_state_is_portable_in_canonical_incident(tmp_path: Path):
    store = _setup_repo(tmp_path)
    record = build_project_incident_record(store, {
        "incident_id": "inc-ignored",
        "operation_class": "agent",
        "error_class": "RuntimeError",
        "signature_hash": "1122334455667788",
        "resolved": False,
        "ignored": True,
        "expires_at": 4_000_000_000,
    })
    assert record["payload"]["ignored"] is True
    assert record["payload"]["expires_at"] == 4_000_000_000


=======
>>>>>>> codex/pr9-v4-master-publish
def test_project_incident_inventory_fails_closed_on_invalid_json(tmp_path: Path):
    store = _setup_repo(tmp_path)
    (store.root / ".local-ai-hub/agent-os/incidents/inc-broken.json").write_text("{broken", encoding="utf-8")

    with pytest.raises(RepoPlanValidationError):
        list_project_incidents(store.root)


def test_incident_rejects_trivial_resolved(tmp_path: Path):
    store = _setup_repo(tmp_path)
    trivial_input = {
        "incident_id": "inc-trivial",
        "operation_class": "agent",
        "error_class": "RuntimeError",
        "signature_hash": "1122334455667788",
        "resolved": True,
        "redacted_message": "fail",
        "verified_fix": "resolved",
    }
    with pytest.raises(RepoPlanValidationError, match="verified_fix must describe the actual fix"):
        build_project_incident_record(store, trivial_input)


@pytest.mark.parametrize("verified_fix", [
    "Resolved by operator", "Manual fix applied", "Operator cleared unresolved incidents",
])
def test_incident_rejects_vague_verified_fix(tmp_path: Path, verified_fix: str):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError, match="verified_fix must describe the actual fix"):
        build_project_incident_record(store, {
            "incident_id": "inc-vague-fix",
            "operation_class": "agent",
            "error_class": "RuntimeError",
            "signature_hash": "1122334455667788",
            "resolved": True,
            "redacted_message": "worker failed",
            "verified_fix": verified_fix,
        })


def test_incident_does_not_treat_string_false_as_resolved(tmp_path: Path):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError):
        build_project_incident_record(store, {
            "incident_id": "inc-false-string",
            "operation_class": "agent",
            "error_class": "RuntimeError",
            "signature_hash": "1122334455667788",
            "resolved": "false",
            "verified_fix": "This must not turn an unresolved incident into a resolved one",
        })


def test_incident_rejects_bearer_token_in_redacted_message(tmp_path: Path):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError):
        build_project_incident_record(store, {
            "incident_id": "inc-leaked-token",
            "operation_class": "mcp",
            "error_class": "PermissionError",
            "signature_hash": "1122334455667788",
            "resolved": False,
            "redacted_message": "Authorization: Bearer eyJhbGciOiJub25lIn0.private-session-token",
        })


def test_incident_rejects_nonfinite_confidence(tmp_path: Path):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError, match="confidence must be finite"):
        build_project_incident_record(store, {
            "incident_id": "inc-invalid-confidence",
            "operation_class": "verification",
            "error_class": "RuntimeError",
            "signature_hash": "1122334455667788",
            "resolved": False,
            "confidence": float("nan"),
        })
