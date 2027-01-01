from contextlib import closing
import sqlite3

import pytest

from local_ai_hub.rag_search import RAGSearchMixin

from tests.test_nomic_cuda_cutover import SPACE, WORKSPACE, _add_fts, _check, _cpu_route, _db, _route


def _external_fts(con):
    con.executescript("""
        CREATE TABLE fts_content(id INTEGER PRIMARY KEY, workspace TEXT, path TEXT, chunk_no INTEGER, text TEXT);
        INSERT INTO fts_content SELECT rowid,workspace,path,chunk_no,text FROM chunks;
        CREATE VIRTUAL TABLE chunk_fts USING fts5(
            workspace UNINDEXED, path UNINDEXED, chunk_no UNINDEXED, text,
            content='fts_content', content_rowid='id'
        );
        CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY, workspace TEXT, path TEXT);
        INSERT INTO chunk_fts_path_rows SELECT id,workspace,path FROM fts_content;
        INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1');
    """)
    con.commit()


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_external_content_requires_working_lexical_matches(device, tmp_path):
    class Search(RAGSearchMixin):
        def _connect(self):
            return sqlite3.connect((tmp_path / "snapshot.sqlite3").as_uri() + "?mode=ro", uri=True)

    def scoped_hits(con):
        with closing(sqlite3.connect(tmp_path / "snapshot.sqlite3")) as target:
            con.backup(target)
        return Search()._search_fts_candidates(
            "chunk", WORKSPACE, scope_path="a.py", embedding_space=SPACE,
        )

    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        route = _cpu_route if device == "cpu" else _route
        _add_fts(old)
        _external_fts(new)

        def matches():
            return new.execute("SELECT COUNT(*) FROM chunk_fts WHERE chunk_fts MATCH 'chunk'").fetchone()[0]

        assert new.execute("SELECT COUNT(*) FROM chunk_fts").fetchone()[0] == 3
        assert matches() == 0
        assert scoped_hits(new) == {"status": "MATCHES_EMPTY", "candidates": []}
        old.execute("PRAGMA query_only=ON")
        new.execute("PRAGMA query_only=ON")
        before = (old.total_changes, new.total_changes)
        with pytest.raises(ValueError, match="lexical"):
            _check(old, new, route)
        assert before == (old.total_changes, new.total_changes)

        new.execute("PRAGMA query_only=OFF")
        new.execute("INSERT INTO chunk_fts(chunk_fts) VALUES('rebuild')")
        new.commit()
        new.execute("PRAGMA query_only=ON")
        assert matches() == 3
        search = scoped_hits(new)
        assert search["status"] == "MATCHES_FOUND"
        assert sorted((c["path"], c["chunk_no"]) for c in search["candidates"]) == [("a.py", 0), ("a.py", 1)]
        before = (old.total_changes, new.total_changes)
        result = _check(old, new, route)
        assert result["lexical_rows_verified"] is True
        assert result["lexical_match_workspaces"] == 1
        assert result["lexical_match_chunks"] >= 1
        assert result["activation_allowed"] is False
        assert before == (old.total_changes, new.total_changes)
        assert old.execute("PRAGMA query_only").fetchone()[0] == 1
        assert new.execute("PRAGMA query_only").fetchone()[0] == 1
