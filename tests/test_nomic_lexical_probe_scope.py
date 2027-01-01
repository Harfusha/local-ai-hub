import contextlib
import sqlite3

import pytest

from tools.nomic_shadow_coverage import _verify_lexical_matches


@contextlib.contextmanager
def lexical_store(rows):
    with contextlib.closing(sqlite3.connect(":memory:")) as con:
        con.row_factory = sqlite3.Row
        con.execute("CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED,path UNINDEXED,chunk_no UNINDEXED,text)")
        con.execute("CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER,workspace TEXT,path TEXT)")
        con.execute("CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,text TEXT,embedding_space TEXT)")
        for workspace, path, ordinal, text, indexed in rows:
            con.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", (workspace, path, ordinal, text, "synthetic"))
            if indexed:
                cursor = con.execute("INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
                                     (workspace, path, ordinal, text))
                con.execute("INSERT INTO chunk_fts_path_rows VALUES(?,?,?)",
                            (cursor.lastrowid, workspace, path))
        yield con


def test_lexical_probe_preserves_workspace_path_and_ordinal():
    rows = [("one", "same.py", 0, "needle example", True),
            ("two", "same.py", 0, "needle example", True)]
    with lexical_store(rows) as con:
        counts = _verify_lexical_matches(con)
    assert counts["lexical_match_workspaces"] == 2
    assert counts["lexical_match_chunks"] == 2
    assert counts["lexical_match_unprobed_workspaces"] == 0
    assert all(type(value) is int for value in counts.values())


def test_punctuation_does_not_prove_a_lexical_match():
    with lexical_store([("one", "same.py", 0, "... !!!", True)]) as con:
        counts = _verify_lexical_matches(con)
    assert counts["lexical_match_workspaces"] == 0
    assert counts["lexical_match_chunks"] == 0
    assert counts["lexical_match_unprobed_workspaces"] == 1
    assert all(type(value) is int for value in counts.values())


def test_probe_limits_and_unmeasured_workspaces():
    rows = [("one", "a.py", i, "Příliš žluťoučký kůň", True) for i in range(5)]
    rows.extend(("two", "b.py", i, "..." if i < 32 else "late term", True) for i in range(33))
    with lexical_store(rows) as con:
        counts = _verify_lexical_matches(con, {"one", "two", "empty"})
    assert counts == {"lexical_match_workspaces": 1, "lexical_match_chunks": 3,
                      "lexical_match_unprobed_workspaces": 2}


def test_other_path_or_workspace_cannot_supply_missing_match():
    rows = [("one", "same.py", 0, "needle example", True),
            ("two", "same.py", 0, "needle example", False),
            ("two", "other.py", 0, "needle example", True)]
    with lexical_store(rows) as con, pytest.raises(ValueError):
        _verify_lexical_matches(con)
