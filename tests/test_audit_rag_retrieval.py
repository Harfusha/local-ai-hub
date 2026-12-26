import sqlite3
from contextlib import closing

import pytest

from tools.audit_rag_retrieval import audit


@pytest.mark.parametrize("content", ["uniqueidentifier example", "čtení dat", "機能 設定値"])
def test_readonly_rag_witness_respects_root_and_workspace(tmp_path, content):
    root = tmp_path / "project"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    projects = tmp_path / "projects.sqlite3"
    rag = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(projects)) as con:
        con.execute("CREATE TABLE projects(root TEXT,status TEXT,phase TEXT)")
        con.executemany("INSERT INTO projects VALUES(?,?,?)", [
            (str(root), "complete", "complete"), (str(other), "waiting", "rag"),
        ])
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.executescript("""
            CREATE TABLE project_file_owners(workspace TEXT,root TEXT,path TEXT);
            CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,text TEXT,content_hash TEXT);
            CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED,path UNINDEXED,chunk_no UNINDEXED,text);
        """)
        con.execute("INSERT INTO project_file_owners VALUES(?,?,?)", ("workspace", str(root), "source.py"))
        con.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", ("workspace", "source.py", 0, content, "hash"))
        con.execute("INSERT INTO chunk_fts VALUES(?,?,?,?)", ("workspace", "source.py", 0, content))
        con.commit()
    before = rag.read_bytes()
    rows = {row["root"]: row for row in audit(projects, rag)}
    assert rows[str(root)]["retrieval"] == "retrieved"
    assert rows[str(other)]["retrieval"] == "no_owned_chunks"
    assert [row["root"] for row in audit(projects, rag, root=str(root))] == [str(root)]
    assert audit(projects, rag, root=str(tmp_path / "unregistered")) == []
    assert rag.read_bytes() == before
