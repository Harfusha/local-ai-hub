import json
import sqlite3
import sys
from contextlib import closing

import pytest

from tools.audit_preprocess_inventory import main, rag_coverage


def _stores(tmp_path, count, mode):
    projects, rag = tmp_path / "projects.sqlite", tmp_path / "rag.sqlite"
    with closing(sqlite3.connect(projects)) as con:
        con.executescript("""
            CREATE TABLE projects(root,workspace,status,phase,paused DEFAULT 0,last_error,
                retry_after DEFAULT 0,inventory_request_generation DEFAULT 0,inventory_completed_generation DEFAULT 0);
            CREATE TABLE file_refs(root,path,content_hash,needs_hash,rag_hash);
            INSERT INTO projects(root,workspace,status,phase) VALUES('root-a','workspace-a','complete','complete');
        """)
        con.executemany("INSERT INTO file_refs VALUES('root-a',?,'hash',0,'hash')",
                        ((f"file-{i:03}.py",) for i in range(count)))
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.executescript("""
            CREATE TABLE project_file_owners(workspace,root,path);
            CREATE TABLE chunks(workspace,path,text,embedding,embedding_space);
        """)
        for i in range(count):
            path = f"file-{i:03}.py"
            space = "private-space-b" if mode == "across" and i == count - 1 else "private-space-a"
            con.execute("INSERT INTO project_file_owners VALUES('workspace-a','root-a',?)", (path,))
            con.execute("INSERT INTO chunks VALUES('workspace-a',?,'private-text','[0.123456,0.987654]',?)", (path, space))
        if mode == "within":
            con.execute("INSERT INTO chunks VALUES('workspace-a','file-000.py','private-text','[0.123456,0.987654]','private-space-b')")
        # Neither another root nor an unowned standalone document may affect this root.
        con.execute("INSERT INTO project_file_owners VALUES('workspace-a','root-b','other.py')")
        con.execute("INSERT INTO chunks VALUES('workspace-a','other.py','private-text','[0.123456,0.987654]','private-space-c')")
        con.execute("INSERT INTO chunks VALUES('workspace-a','manual:note','private-text','[0.123456,0.987654]','private-space-d')")
        con.execute("INSERT INTO chunks VALUES('workspace-b','file-000.py','private-text','[0.123456,0.987654]','private-space-e')")
        con.commit()
    return projects, rag


@pytest.mark.parametrize("count,mode,mixed,complete", [
    (401, "across", True, 401),
    (1, "within", True, 0),
    (401, "single", False, 401),
])
def test_vector_space_consistency_across_owned_pages(tmp_path, count, mode, mixed, complete):
    projects, rag = _stores(tmp_path, count, mode)
    row = rag_coverage(projects, rag, vector_metadata=True)[0]
    assert row["reference_coverage_complete"]
    assert row["vector_metadata_mixed_spaces"] is mixed
    assert row["vector_metadata_complete_references"] == complete
    assert "private-space" not in str(row)
    assert "private-text" not in str(row)
    assert "[0.123456,0.987654]" not in str(row)
    assert rag_coverage(projects, rag)[0]["vector_metadata_mixed_spaces"] is None


def test_vector_space_consistency_unavailable_is_unknown(tmp_path):
    projects, rag = _stores(tmp_path, 1, "single")
    with closing(sqlite3.connect(rag)) as con:
        con.execute("ALTER TABLE chunks RENAME COLUMN embedding_space TO unavailable")
        con.commit()
    row = rag_coverage(projects, rag, vector_metadata=True)[0]
    assert row["vector_metadata_mixed_spaces"] is None
    assert "private-space" not in str(row)


def test_cli_keeps_one_wal_snapshot_across_pages(tmp_path, monkeypatch, capsys):
    projects, rag = _stores(tmp_path, 401, "single")
    connect = sqlite3.connect
    writes = []
    with closing(connect(rag)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"

        def change_labels(sql):
            if "SELECT path, embedding_space" in sql and "file-400.py" in sql:
                with writer:
                    writer.execute("UPDATE chunks SET embedding_space='replacement'")
                writes.append(True)

        def reader(*args, **kwargs):
            con = connect(*args, **kwargs)
            con.set_trace_callback(change_labels)
            return con

        monkeypatch.setattr(sqlite3, "connect", reader)
        monkeypatch.setattr(sys, "argv", ["audit", str(projects), "--rag-database", str(rag),
                                         "--vector-metadata", "--root", "root-a"])
        main()
        assert writes == [True]
        report, = json.loads(capsys.readouterr().out)
        assert report["vector_metadata_mixed_spaces"] is False
        assert report["vector_metadata_complete_references"] == 401
        assert writer.execute("SELECT COUNT(*) FROM chunks WHERE embedding_space='replacement'").fetchone()[0] > 400


@pytest.mark.parametrize("options", [
    ["--root", "root-a"], ["--vector-metadata"], ["--classify-declarative"],
    ["--rag-database", "rag", "--root", "root-a", "--stored-vector-witness", "--vector-metadata"],
])
def test_cli_rejects_ignored_coverage_options(monkeypatch, options, capsys):
    monkeypatch.setattr(sys, "argv", ["audit", "unused", *options])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert capsys.readouterr().out == ""
