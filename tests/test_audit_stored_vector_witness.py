import sqlite3
import struct
from contextlib import closing

from tools.audit_preprocess_inventory import stored_vector_witness


def test_stored_vector_witness_is_scoped_and_read_only(tmp_path):
    projects, rag = tmp_path / "projects.db", tmp_path / "rag.db"
    with closing(sqlite3.connect(projects)) as con:
        con.execute("CREATE TABLE projects(root TEXT, workspace TEXT)")
        con.execute("INSERT INTO projects VALUES('root', 'workspace')")
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.execute("CREATE TABLE chunks(workspace TEXT, embedding_space TEXT, embedding BLOB)")
        con.executemany("INSERT INTO chunks VALUES(?,?,?)", [
            ("workspace", "space", struct.pack("2f", 1, 0)),
            ("workspace", "space", struct.pack("2f", 0, 1)),
            ("workspace", "other", struct.pack("2f", 1, 0)),
            ("other", "space", struct.pack("2f", 1, 0)),
        ])
        con.commit()
    before = (projects.read_bytes(), rag.read_bytes())
    report = stored_vector_witness(projects, rag, "root")
    assert report["status"] == "scored"
    assert report["sample_rows"] == report["valid_vectors"] == 2
    assert report["dimension"] == 2
    assert report["self_score"] == 1
    assert report["self_is_top"] and report["finite_scores"]
    assert stored_vector_witness(projects, rag, "absent")["status"] == "project_not_registered"
    assert (projects.read_bytes(), rag.read_bytes()) == before


def test_stored_vector_sample_uses_exact_space_and_bounds_payload(tmp_path):
    projects, rag = tmp_path / "projects.db", tmp_path / "rag.db"
    with closing(sqlite3.connect(projects)) as con, con:
        con.execute("CREATE TABLE projects(root, workspace)")
        con.execute("INSERT INTO projects VALUES('root', 'workspace')")
    with closing(sqlite3.connect(rag)) as con, con:
        con.execute("CREATE TABLE chunks(workspace, embedding_space TEXT COLLATE NOCASE, embedding)")
        con.executemany("INSERT INTO chunks VALUES('workspace',?,?)", [
            ("unit", "[1,0]"), ("UNIT", "[0,1]"), ("unit", " " * 524288 + "[0,1]"),
        ])
    report = stored_vector_witness(projects, rag, "root")
    assert report["status"] == "scored"
    assert (report["sample_rows"], report["valid_vectors"]) == (2, 1)
    with closing(sqlite3.connect(rag)) as con, con:
        con.execute("UPDATE chunks SET embedding_space='   '")
    assert stored_vector_witness(projects, rag, "root")["status"] == "invalid_embedding_space"


def test_stored_vector_witness_rejects_zero_query(tmp_path):
    projects, rag = tmp_path / "projects.db", tmp_path / "rag.db"
    with closing(sqlite3.connect(projects)) as con:
        con.execute("CREATE TABLE projects(root TEXT, workspace TEXT)")
        con.execute("INSERT INTO projects VALUES('root', 'workspace')")
        con.commit()
    with closing(sqlite3.connect(rag)) as con:
        con.execute("CREATE TABLE chunks(workspace TEXT, embedding_space TEXT, embedding BLOB)")
        con.execute("INSERT INTO chunks VALUES(?,?,?)", ("workspace", "space", struct.pack("2f", 0, 0)))
        con.commit()
    assert stored_vector_witness(projects, rag, "root")["status"] == "invalid_query_vector"
