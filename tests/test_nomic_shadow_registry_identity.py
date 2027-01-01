import contextlib
import sqlite3
from unittest.mock import patch

import pytest

from local_ai_hub import nomic_candidate_execution
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("change", ["none", "owner", "second_inventory", "unreadable"])
def test_candidate_rechecks_registration_identity_after_cleanup(tmp_path, change):
    root = "C:/synthetic-project"
    rows = [{"root": root, "workspace": api.WORKSPACE}]
    fixture = api.ShadowServiceTests()
    service = fixture._service({"status": "verified", "count": 0, "receipts": []}, project_rows=rows)
    db = tmp_path / "registry.sqlite3"

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    with contextlib.closing(connect()) as con:
        con.execute("CREATE TABLE projects(root TEXT,workspace TEXT,registered_at REAL)")
        con.execute("INSERT INTO projects VALUES(?,?,?)", (root, api.WORKSPACE, 100.0))
        con.commit()
    service.preprocessor._connect = connect

    def update_registration(value):
        with contextlib.closing(connect()) as con:
            con.execute("UPDATE projects SET registered_at=? WHERE root=?", (value, root))
            con.commit()

    reads = []
    original_inventory = service.rag.list_original_document_source_receipts

    def inventory(workspace, *, standalone_only):
        result = original_inventory(workspace, standalone_only=standalone_only)
        reads.append(workspace)
        if change == "second_inventory" and len(reads) == 2:
            update_registration(101.0)
        return result

    service.rag.list_original_document_source_receipts = inventory
    binding = {"artifact_sha256": "a" * 64}
    completed = {
        "success": True, "candidate_only": True, "production_authorized": False,
        "activation_allowed": False, "full_coverage_verified": False,
        "owner_receipt_verified": True, "standalone_inventory_verified": True,
        "workspace_count": 1, "standalone_receipt_count": 0,
        "index_path": "private-stage.sqlite3", "artifact_binding": binding,
    }

    def run_owner(*args, **kwargs):
        if change == "owner":
            update_registration(101.0)
        elif change == "unreadable":
            update_registration("unreadable")
        return completed.copy()

    with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", side_effect=run_owner):
        result = fixture._call(service)

    assert result["activation_allowed"] is False
    assert result["production_authorized"] is False
    if change == "none":
        assert result["success"] is True
    else:
        assert result["success"] is False
        assert result["error_code"] == (
            "nomic_shadow_workspace_roster_unavailable" if change == "unreadable"
            else "nomic_shadow_workspace_roster_changed"
        )
        assert result["stale_candidate_retained"] is True
        assert result["index_path"] == completed["index_path"]
        assert result["artifact_binding"] == binding
        assert not result.get("cleanup_unconfirmed")
