"""Final source-map and original-source roster must bind the exact workspace."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3

import pytest

from local_ai_hub import nomic_shadow_finalizer as finalizer
from local_ai_hub.rag_workspaces import _write_original_document_source
from local_ai_hub.nomic_shadow_producer import produce_nomic_shadow_final_index_set
from tests.test_nomic_shadow_finalizer import _CandidateStore, _Owner, _SourceStore, _snapshot


class _RosterStore(_CandidateStore):
    """Supply the fixture replay contract from persisted rows, independent of the writer DTO."""

    def ingest_document(self, *, workspace, **kwargs):
        result = super().ingest_document(workspace=workspace, **kwargs)
        with closing(self._connect()) as con:
            con.row_factory = sqlite3.Row
            row, = con.execute("""
                SELECT workspace,path,root_path_sha256,source_id,generation,
                       raw_content_sha256,indexed_input_sha256,content_bytes,updated_at_ns
                  FROM rag_original_sources WHERE workspace=?
            """, (workspace,))
        return {**result, "source_receipt": {"schema": "hub-rag-original-document-source/1", **dict(row)}}


@pytest.mark.parametrize("fault", [
    None, "map_workspace", "extra_original", "changed_payload", "wrong_chunk_number",
    "unmapped_chunk", "lost_chunk", "foreign_workspace",
])
def test_final_roster_binds_standalone_and_project_workspaces(tmp_path, monkeypatch, fault):
    standalone_root, project_root = tmp_path / "standalone", tmp_path / "project"
    standalone_root.mkdir()
    project_root.mkdir()
    project_bytes = b"def example():\n    return 42\n"
    (project_root / "example.py").write_bytes(project_bytes)
    standalone, project = "workspace-a", "workspace-b"
    snapshot = _snapshot(standalone_root, workspace=standalone, raw="original standalone")
    stores = {
        standalone: _SourceStore(tmp_path / "standalone.sqlite3", snapshot, standalone),
        project: _SourceStore(tmp_path / "project.sqlite3", None, project),
    }
    with closing(stores[project]._connect()) as con:
        con.execute("INSERT INTO project_file_owners VALUES(?,?,?)",
                    (project, str(project_root.resolve()), "example.py"))
        con.execute("INSERT INTO files VALUES(?,?,?,?,?)", (
            project, "example.py", hashlib.sha1(project_bytes, usedforsecurity=False).hexdigest(), "en", 1))
        con.execute("INSERT INTO chunks VALUES(?,?,?)", (project, "example.py", 0))
        con.commit()
    entries = [
        {"workspace": standalone, "root": str(standalone_root), "source_store": stores[standalone],
         "source_receipts": [snapshot["receipt"]]},
        {"workspace": project, "root": str(project_root), "source_store": stores[project],
         "source_receipts": []},
    ]
    original_assert = finalizer._assert_db_identity
    stages = []

    def inspect_then_mutate(path, identity, *, should_stop):
        original_assert(path, identity, should_stop=should_stop)
        stages.append(Path(path))
        with closing(sqlite3.connect(path)) as con:
            assert con.execute("SELECT COUNT(*) FROM nomic_shadow_final_source_map").fetchone()[0] == 1
            if fault == "map_workspace":
                assert con.execute("UPDATE nomic_shadow_final_source_map SET candidate_workspace=?",
                                   (project,)).rowcount == 1
            elif fault == "changed_payload":
                assert con.execute("UPDATE rag_original_sources SET raw_content='different'").rowcount == 1
            elif fault == "wrong_chunk_number":
                assert con.execute("UPDATE chunks SET chunk_no=1 WHERE workspace=?", (project,)).rowcount == 1
            elif fault == "unmapped_chunk":
                con.execute("INSERT INTO chunks VALUES(?,?,?)", (project, "extra.py", 0))
            elif fault == "lost_chunk":
                assert con.execute("DELETE FROM chunks WHERE workspace=?", (project,)).rowcount == 1
            elif fault == "foreign_workspace":
                con.execute("INSERT INTO files VALUES(?,?,?,?,?)", ("unregistered", "other.py", "other", "en", 0))
            elif fault == "extra_original":
                root_sha = hashlib.sha256(os.path.normcase(str(project_root.resolve())).encode()).hexdigest()
                _write_original_document_source(
                    con, workspace=project, path="doc:unexpected", root_path_sha256=root_sha,
                    raw_content="unexpected", indexed_input="Title: unexpected\nContent:\nunexpected",
                    title="unexpected", metadata_json="{}")
            con.commit()

    monkeypatch.setattr(finalizer, "_assert_db_identity", inspect_then_mutate)
    result = produce_nomic_shadow_final_index_set(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        workspace_entries=entries, owner=_Owner(), deadline=123.0,
        store_factory=lambda config, *, services: _RosterStore(config, services, stores))
    assert len(stages) == 1
    assert result["activation_allowed"] is False
    if fault is None:
        assert result["success"] is True, result
        assert stages[0].is_file()
    else:
        assert result["success"] is False, result
        assert not stages[0].exists()
