import contextlib
import hashlib
import sqlite3
from pathlib import Path

import pytest

from tests.test_nomic_project_only_stage import project_only_stage  # noqa: F401
from tools.nomic_staged_shadow_coverage import verify_recorded_nomic_shadow_coverage


def test_offline_verifier_rejects_changed_closed_stage(project_only_stage):
    config, result, root, _, _ = project_only_stage
    stage = Path(result["index_path"])
    binding = result["artifact_binding"]
    summary = {
        "success": True, "status": "candidate_index_prepared_unqualified",
        "candidate_only": True, "production_authorized": False, "qualified": False,
        "activation_allowed": False, "terminal": True, "retryable": False,
        "candidate_identity_sha256": result["identity"]["identity_sha256"],
        "owner_receipt_sha256": binding["terminal_receipt_sha256"],
        "artifact_sha256": binding["artifact_sha256"],
        "source_count": result["standalone_receipt_count"],
    }
    kwargs = {"operator_summary": summary, "device": result["identity"]["device"],
              "stage_name": stage.name, "workspace_roots": {"project-only": str(root)}, "source_snapshot": {}}
    assert verify_recorded_nomic_shadow_coverage(config, **kwargs)["coverage_verified"] is True
    assert hashlib.sha256(stage.read_bytes()).hexdigest() == summary["artifact_sha256"]
    # A valid, closed SQLite file is no longer the artifact the owner returned.
    with contextlib.closing(sqlite3.connect(stage)) as con:
        con.execute("INSERT INTO rag_meta(key,value) VALUES('synthetic_change','changed')")
        con.commit()
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert hashlib.sha256(stage.read_bytes()).hexdigest() != summary["artifact_sha256"]
    with pytest.raises(ValueError, match="staged artifact digest differs"):
        verify_recorded_nomic_shadow_coverage(config, **kwargs)
