import sqlite3
from contextlib import closing

from local_ai_hub.preprocess_lexical import initialize_fts_rows, insert_fts_rows
from tools.audit_preprocess_retrieval import audit


def test_readonly_retrieval_distinguishes_published_missing_and_unindexed(tmp_path):
    root = tmp_path / "indexed"
    empty = tmp_path / "empty"
    root.mkdir()
    empty.mkdir()
    missing = tmp_path / "missing"
    database = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE projects(root TEXT, status TEXT, phase TEXT);
            CREATE TABLE file_refs(root TEXT, path TEXT, needs_hash INTEGER, content_hash TEXT);
            CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT);
        """)
        con.executemany("INSERT INTO projects VALUES(?,?,?)", [
            (str(root), "complete", "complete"), (str(empty), "waiting", "lexical"),
            (str(missing), "error", "inventory"),
        ])
        con.execute("INSERT INTO file_refs VALUES(?,?,0,?)", (str(root), "source.py", "hash"))
        con.execute("INSERT INTO source_index VALUES(?,?,?)", (str(root), "source.py", "hash"))
        con.commit()
        initialize_fts_rows(con, allow_create=True)
        insert_fts_rows(con, [(str(root), "source.py", "def unique_identifier_example(): pass")])
        con.commit()
    before = database.read_bytes()
    rows = {row["root"]: row for row in audit(database)}
    assert rows[str(root)]["retrieval"] == "retrieved"
    assert rows[str(root)]["sample_path_returned"] is True
    assert rows[str(empty)]["retrieval"] == "no_published_source"
    assert rows[str(missing)]["retrieval"] == "directory_missing_or_unknown"
    assert [row["root"] for row in audit(database, root=str(root))] == [str(root)]
    assert audit(database, root="not-registered") == []
    assert database.read_bytes() == before
