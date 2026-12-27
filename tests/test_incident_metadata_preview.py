from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_incidents import (
    INCIDENT_PREVIEW_LIMIT, build_project_incident_record, list_project_incidents,
    preview_project_incidents,
)
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError

PROJECT = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
OTHER = "2c87f406-0385-4da9-bf44-e76c1e49b423"


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "synthetic-project"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": PROJECT, "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/agent-os/incidents").mkdir(parents=True)
    return root.resolve()


def _record(root: Path, incident_id: str, *, foreign: bool = False) -> Path:
    store = RepoKnowledgeStore(root, read_only=True)
    row = build_project_incident_record(store, {
        "incident_id": incident_id, "operation_class": "tool",
        "error_class": "SyntheticError", "signature_hash": "1122334455667788",
        "resolved": False, "ignored": True, "redacted_message": "Synthetic text",
        "updated_at": 1_700_000_000,
    })
    if foreign:
        row["project_id"] = OTHER
    path = root / ".local-ai-hub/agent-os/incidents" / f"{incident_id}.json"
    path.write_text(json.dumps(row, indent=2), encoding="utf-8")
    return path


def test_preview_is_metadata_only_and_empty_is_not_uninitialized(tmp_path):
    root = _root(tmp_path)
    empty = preview_project_incidents(root)
    assert empty["root"] == str(root) and empty["project_id"] == PROJECT
    assert empty["state"] == "available" and empty["complete"] is True
    assert empty["incidents"] == [] and empty["checked_entries"] == 0
    _record(root, "inc-synthetic")
    result = preview_project_incidents(root)
    assert result["complete"] is True and result["returned_count"] == 1
    assert result["incidents"] == [{
        "incident_id": "inc-synthetic", "project_id": PROJECT,
        "operation_class": "tool", "error_class": "SyntheticError",
        "resolved": False, "ignored": True, "updated_at": 1_700_000_000,
    }]
    uninitialized = tmp_path / "uninitialized"
    uninitialized.mkdir()
    unknown = preview_project_incidents(uninitialized.resolve())
    assert unknown["state"] == "not_initialized"
    assert unknown["project_id"] is None and unknown["complete"] is False
    assert unknown["incidents"] == [] and unknown["checked_entries"] == 0


def test_one_preview_checks_only_limit_plus_lookahead_and_no_source_verification(tmp_path, monkeypatch):
    root = _root(tmp_path)
    for i in range(INCIDENT_PREVIEW_LIMIT + 10):
        _record(root, f"inc-{i:03d}")
    directory = root / ".local-ai-hub/agent-os/incidents"
    iterated = []
    observed = []
    original_iterdir = Path.iterdir
    original_get = RepoKnowledgeStore.get

    def counted_iterdir(self):
        for entry in original_iterdir(self):
            if self == directory:
                iterated.append(entry.name)
            yield entry

    def counted_get(self, kind, record_id, **kwargs):
        observed.append((kind, record_id, kwargs.get("verify_sources")))
        return original_get(self, kind, record_id, **kwargs)

    monkeypatch.setattr(Path, "iterdir", counted_iterdir)
    monkeypatch.setattr(RepoKnowledgeStore, "get", counted_get)
    result = preview_project_incidents(root)
    assert len(iterated) == INCIDENT_PREVIEW_LIMIT + 1
    assert len(observed) == INCIDENT_PREVIEW_LIMIT
    assert all(kind == "incident" and verify is False for kind, _, verify in observed)
    assert result["state"] == "available" and result["complete"] is False
    assert result["capped"] is True and result["checked_entries"] == INCIDENT_PREVIEW_LIMIT
    assert result["returned_count"] == INCIDENT_PREVIEW_LIMIT and "total" not in result


def test_preview_foreign_and_broken_records_are_incomplete_not_empty(tmp_path):
    root = _root(tmp_path)
    _record(root, "inc-good")
    _record(root, "inc-foreign", foreign=True)
    (root / ".local-ai-hub/agent-os/incidents/inc-broken.json").write_text("{broken", encoding="utf-8")
    result = preview_project_incidents(root)
    assert result["complete"] is False and result["capped"] is False
    assert result["checked_entries"] == 3 and result["invalid_count"] == 2
    assert [row["incident_id"] for row in result["incidents"]] == ["inc-good"]
    with pytest.raises(RepoPlanValidationError):
        list_project_incidents(root)  # Existing strict inventory remains unchanged.


def test_preview_rejects_directory_parent_link(tmp_path):
    root = _root(tmp_path)
    directory = root / ".local-ai-hub/agent-os"
    (directory / "incidents").rmdir()
    directory.rmdir()
    target = tmp_path / "foreign"
    (target / "incidents").mkdir(parents=True)
    try:
        directory.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Synthetic directory symlinks unavailable")
    with pytest.raises(RepoPlanValidationError):
        preview_project_incidents(root)


def test_preview_detects_directory_change_and_rejects_invalid_scope(tmp_path, monkeypatch):
    root = _root(tmp_path)
    _record(root, "inc-good")
    directory = root / ".local-ai-hub/agent-os/incidents"
    original_get = RepoKnowledgeStore.get
    before = directory.stat()

    def changed_get(self, kind, record_id, **kwargs):
        row = original_get(self, kind, record_id, **kwargs)
        os.utime(directory, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
        return row

    monkeypatch.setattr(RepoKnowledgeStore, "get", changed_get)
    with pytest.raises(RepoPlanConflictError):
        preview_project_incidents(root)
    with pytest.raises(RepoPlanValidationError):
        preview_project_incidents("relative")
    with pytest.raises(RepoPlanValidationError):
        preview_project_incidents(root, limit=26)
