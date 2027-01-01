import sqlite3
import struct
from contextlib import closing

import pytest

from tools.audit_preprocess_inventory import stored_vector_witness


@pytest.mark.parametrize("foreign_path", ["other-root/module.py", "doc:standalone"])
def test_workspace_vector_score_does_not_establish_project_coverage(tmp_path, foreign_path):
    projects, rag = tmp_path / "projects.db", tmp_path / "rag.db"
    with closing(sqlite3.connect(projects)) as con, con:
        con.execute("CREATE TABLE projects(root TEXT,workspace TEXT)")
        con.execute("INSERT INTO projects VALUES(?,?)", ("requested-root", "workspace"))
    with closing(sqlite3.connect(rag)) as con, con:
        con.execute("CREATE TABLE chunks(workspace TEXT,path TEXT,embedding_space TEXT,embedding BLOB)")
        con.execute("INSERT INTO chunks VALUES(?,?,?,?)",
                    ("workspace", foreign_path, "space", struct.pack("2f", 1, 0)))

    report = stored_vector_witness(projects, rag, "requested-root")
    # The witness scores stored vectors by workspace and space only.
    # This result cannot certify source ownership or project coverage.
    assert report["status"] == "scored"
    assert report["scope"] == "stored_vector_scoring_only"
    assert report["sample_rows"] == 1
    assert report["sample_scope"] == "workspace_and_embedding_space"
    assert report["project_coverage_verified"] is False
    assert report["source_ownership_verified"] is False
