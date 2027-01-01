import hashlib
import sqlite3
import threading
from contextlib import closing

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor


@pytest.mark.parametrize("initial_status", ["missing", "inside_regular_file"])
@pytest.mark.parametrize("changed", [False, True])
def test_reappeared_reference_only_invalidates_the_pending_version(tmp_path, monkeypatch, initial_status, changed):
    database = tmp_path / "refs.sqlite3"
    root, path = str(tmp_path / "project"), "module.py"
    old = hashlib.sha256(b"old source").hexdigest()
    new = hashlib.sha256(b"new source").hexdigest()
    current = new if changed else old
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("""CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,
                    rag_hash TEXT,needs_hash INTEGER,PRIMARY KEY(root,path))""")
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?,0)", (root, path, current, current))

    checks = []

    def reappeared(checked_root, checked_path):
        checks.append((checked_root, checked_path))
        return "inside_regular_file"

    monkeypatch.setattr("local_ai_hub.preprocess.checked_relative_source", reappeared)
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep._db_lock = threading.RLock()
    prep._connect = lambda: sqlite3.connect(database)
    prep._reconcile_missing_reference_rows(
        root=root, missing=[path], existence={path: initial_status}, pending_hashes={path: old})
    with closing(sqlite3.connect(database)) as con:
        row = con.execute("SELECT content_hash,rag_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                          (root, path)).fetchone()
    assert row == ((new, new, 0) if changed else (old, None, 1))
    if initial_status == "missing":
        assert checks == [(root, path)]


def test_registration_checked_inside_each_missing_reference_batch(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.preprocess._MISSING_REF_WRITE_BATCH_SIZE", 1)
    database = tmp_path / "refs.sqlite3"
    root = str(tmp_path)
    paths = ["first.py", "second.py"]
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,"
                    "rag_hash TEXT,needs_hash INTEGER,PRIMARY KEY(root,path))")
        con.executemany("INSERT INTO file_refs VALUES(?,?,'old','old',0)",
                        [(root, path) for path in paths])
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, workspace TEXT)")
        con.execute("INSERT INTO projects VALUES(?, 'original')", (root,))
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep._db_lock = threading.RLock()
    opened = []

    def connect():
        con = sqlite3.connect(database)
        if opened:
            with con:
                con.execute("UPDATE projects SET workspace='replacement'")
        opened.append(True)
        return con

    def current(con):
        assert con.in_transaction
        return con.execute("SELECT workspace FROM projects WHERE root=?", (root,)).fetchone()[0] == "original"

    prep._connect = connect
    assert not prep._reconcile_missing_reference_rows(
        root=root, missing=paths, pending_hashes=dict.fromkeys(paths, "old"),
        existence=dict.fromkeys(paths, "inaccessible"), current_registration=current,
    )
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT path,needs_hash,rag_hash FROM file_refs ORDER BY path").fetchall() == [
            ("first.py", 1, None), ("second.py", 0, "old"),
        ]
