import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.rag_search import RAGSearchMixin
from local_ai_hub.rag_search_helpers import _literal_scope_path_params, _scope_path_index_bounds


@pytest.mark.parametrize("scope", ["src/a%.py", "Src/a_b", "Část/AbC", "a!b", "Z", "src\\Mixed/"])
def test_scope_index_bounds_preserve_literal_sqlite_matches(scope):
    exact, pattern = _literal_scope_path_params(scope)
    variants = {exact, exact.swapcase(), exact.lower(), exact.upper()}
    paths = {v + suffix for v in variants for suffix in ("", "/child", "/child/file", "0", "-other")}
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE paths(path TEXT)")
        con.executemany("INSERT INTO paths VALUES(?)", [(p,) for p in paths])
        original = set(con.execute("SELECT path FROM paths WHERE path=? OR path LIKE ? ESCAPE '!'", (exact, pattern)))
        bounds = _scope_path_index_bounds(exact)
        values = ",".join("(?,?)" for _ in bounds)
        params = tuple(value for pair in bounds for value in pair)
        bounded = set(con.execute(
            f"WITH bounds(lo,hi) AS (VALUES {values}) SELECT path FROM bounds JOIN paths "
            "ON path>=lo AND path<hi WHERE path=? OR path LIKE ? ESCAPE '!'", (*params, exact, pattern)))
    assert bounded == original


def test_bulk_fts_mapping_survives_batch_boundary_and_rollback():
    from local_ai_hub.rag_storage import RAGStorageMixin
    store = object.__new__(RAGStorageMixin)
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED, path UNINDEXED, chunk_no UNINDEXED, text);
            CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY, workspace TEXT, path TEXT);
        """)
        con.execute("BEGIN")
        store._insert_chunk_fts_rows(con, [("w", str(i), i, "needle") for i in range(4101)])
        assert con.execute(
            "SELECT count(*) FROM chunk_fts f JOIN chunk_fts_path_rows m "
            "ON f.rowid=m.fts_rowid AND f.path=m.path AND f.workspace=m.workspace"
        ).fetchone()[0] == 4101
        con.rollback()
        assert con.execute("SELECT count(*) FROM chunk_fts").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM chunk_fts_path_rows").fetchone()[0] == 0


@pytest.mark.parametrize("other_workspace", ["other", "target"])
def test_scoped_fts_map_preserves_results_and_avoids_global_scan(tmp_path, other_workspace):
    database = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT);
            INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1');
            CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,text TEXT,content_hash TEXT,
                PRIMARY KEY(workspace,path,chunk_no));
            CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED,path UNINDEXED,chunk_no UNINDEXED,text);
            CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY,workspace TEXT,path TEXT);
            CREATE INDEX idx_map ON chunk_fts_path_rows(workspace,path,fts_rowid);
        """)
        rows = [(other_workspace, f"src/z-{i}.py", 0, "common needle", "hash") for i in range(5000)]
        rows += [("target", "src/a%.py", 0, "common needle", "hash"),
                 ("target", "src/aX.py", 0, "common needle", "hash"),
                 ("target", "SRC/a%.py/child", 0, "common needle", "hash"),
                 ("target", "src/a%.py/child", 0, "common needle", "hash"),
                 ("target", "src/aX.py/child", 0, "common needle", "hash")]
        # A foreign row inside the scoped rowid interval must never leak.
        rows.insert(5003, ("foreign", "src/a%.py", 0, "common needle", "foreign-hash"))
        con.executemany("INSERT INTO chunks VALUES(?,?,?,?,?)", rows)
        con.executemany("INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
                        [row[:4] for row in rows])
        con.execute("INSERT INTO chunk_fts_path_rows SELECT rowid,workspace,path FROM chunk_fts")
        con.commit()

    class Search(RAGSearchMixin):
        steps = 0

        def _connect(self):
            con = sqlite3.connect(database)
            def progress():
                self.steps += 1
                return 0
            con.set_progress_handler(progress, 100)
            return con

    search = Search()
    mapped = search._search_fts_candidates("common needle", "target", scope_path="src/a%.py")
    mapped_steps = search.steps
    search.steps = 0
    with closing(search._connect()) as con:
        con.execute("""SELECT c.path,c.chunk_no,c.text,c.content_hash,bm25(chunk_fts)
            FROM chunk_fts_path_rows m CROSS JOIN chunk_fts ON chunk_fts.rowid=m.fts_rowid
            JOIN chunks c ON c.workspace=m.workspace AND c.path=m.path AND c.chunk_no=chunk_fts.chunk_no
            WHERE m.workspace=? AND (m.path=? OR m.path LIKE ? ESCAPE '!')
              AND chunk_fts.workspace=m.workspace AND chunk_fts.path=m.path AND chunk_fts MATCH ?
            ORDER BY chunk_fts.rank LIMIT ?""",
            ("target", "src/a%.py", "src/a!%.py/%", '"common" OR "needle"', 16)).fetchall()
    if other_workspace == "target":
        assert mapped_steps < search.steps
    with closing(sqlite3.connect(database)) as con:
        con.execute("DELETE FROM rag_meta")
        con.commit()
    search.steps = 0
    legacy = search._search_fts_candidates("common needle", "target", scope_path="src/a%.py")
    assert mapped["status"] == legacy["status"]
    # Equal BM25 ranks have no defined ordering in either SQL query.
    assert sorted(mapped["candidates"], key=lambda row: row["path"]) == sorted(
        legacy["candidates"], key=lambda row: row["path"]
    )
    assert {row["path"] for row in mapped["candidates"]} == {
        "src/a%.py", "SRC/a%.py/child", "src/a%.py/child",
    }
    assert mapped_steps < search.steps


def test_unscoped_fts_bounds_preserve_interleaved_results_and_snapshot(tmp_path):
    database = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(database)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.executescript("""
            CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT);
            INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1');
            CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,text TEXT,content_hash TEXT,
                embedding_space TEXT, PRIMARY KEY(workspace,path,chunk_no));
            CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED,path UNINDEXED,chunk_no UNINDEXED,text);
            CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY,workspace TEXT,path TEXT);
            CREATE INDEX idx_map ON chunk_fts_path_rows(workspace,path,fts_rowid);
        """)

        def insert(workspace, path, text):
            writer.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?)",
                           (workspace, path, 0, text, path, "space"))
            row = writer.execute("INSERT INTO chunk_fts VALUES(?,?,?,?)", (workspace, path, 0, text))
            writer.execute("INSERT INTO chunk_fts_path_rows VALUES(?,?,?)",
                           (row.lastrowid, workspace, path))

        for workspace, path, text in [
            ("target", "a", "GraphRAG repository tenant"),
            ("foreign", "foreign", "GraphRAG repository tenant"),
            ("target", "b", "repository tenant extra words"),
            ("foreign", "foreign2", "tenant"),
            ("target", "c", "tenant extra words here"),
        ]:
            insert(workspace, path, text)
        writer.commit()
        published = []

        class Search(RAGSearchMixin):
            def _connect(self):
                con = sqlite3.connect(database)

                def trace(sql):
                    if "chunk_fts.rowid BETWEEN" in sql and not published:
                        insert("target", "new", "GraphRAG repository tenant new")
                        writer.commit()
                        published.append(True)

                con.set_trace_callback(trace)
                return con

        search = Search()
        mapped = search._search_fts_candidates("GraphRAG repository_id tenant", "target", embedding_space="space")
        assert published == [True]
        assert {row["path"] for row in mapped["candidates"]} == {"a", "b", "c"}
        writer.execute("DELETE FROM rag_meta")
        writer.commit()
        legacy = search._search_fts_candidates("GraphRAG repository_id tenant", "target", embedding_space="space")
        assert {row["path"] for row in legacy["candidates"]} == {"a", "b", "c", "new"}
        writer.execute("INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1')")
        writer.commit()
        current = search._search_fts_candidates("GraphRAG repository_id tenant", "target", embedding_space="space")
        assert current == legacy


@pytest.mark.parametrize("match_count", [0, 1, 64, 65, 200])
def test_unscoped_fts_sparse_matches_avoid_scanning_workspace_map(tmp_path, match_count):
    database = tmp_path / "sparse.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT);
            INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1');
            CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,text TEXT,content_hash TEXT,
                embedding_space TEXT, PRIMARY KEY(workspace,path,chunk_no));
            CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED,path UNINDEXED,chunk_no UNINDEXED,text);
            CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY,workspace TEXT,path TEXT);
            CREATE INDEX idx_map ON chunk_fts_path_rows(workspace,path,fts_rowid);
        """)
        rows = [("target", str(i), 0, "noise", "hash", "space") for i in range(5000)]
        for i in range(match_count):
            rows.insert(i * 20, (
                "foreign" if i % 7 == 1 else "target", f"match/{i}", 0,
                "rare " + "extra " * (i % 5), f"hash-{i}", "other" if i % 7 == 2 else "space",
            ))
        con.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?)", rows)
        con.execute("INSERT INTO chunk_fts SELECT workspace,path,chunk_no,text FROM chunks")
        con.execute("INSERT INTO chunk_fts_path_rows SELECT rowid,workspace,path FROM chunk_fts")
        con.commit()

    class Search(RAGSearchMixin):
        steps = 0

        def _connect(self):
            con = sqlite3.connect(database)

            def progress():
                self.steps += 1
                return 0

            con.set_progress_handler(progress, 100)
            return con

    def search():
        return store._search_fts_candidates(
            "rare", "target", limit=200, embedding_space="space", excluded_paths={"match/3"},
        )

    store = Search()
    mapped = search()
    steps = store.steps
    with closing(sqlite3.connect(database)) as con:
        con.execute("DELETE FROM rag_meta")
        con.commit()
    assert mapped == search()
    assert {row["path"] for row in mapped["candidates"]} == {
        f"match/{i}" for i in range(match_count) if i % 7 not in (1, 2) and i != 3
    }
    if match_count <= 64:
        # Even with 5000 unrelated paths, work scales with the sparse hits.
        assert steps < 100


@pytest.mark.parametrize("query", ["missing", "needle"])
def test_short_fts_read_observes_cancellation_before_publishing(query):
    from threading import Event

    cancelled = Event()

    class Search(RAGSearchMixin):
        def _connect(self):
            con = sqlite3.connect(":memory:")
            con.executescript("""
                CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT);
                INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1');
                CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,text TEXT,content_hash TEXT);
                CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED,path UNINDEXED,chunk_no UNINDEXED,text);
                CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY,workspace TEXT,path TEXT);
                INSERT INTO chunks VALUES('w','a',0,'needle','hash');
                INSERT INTO chunk_fts VALUES('w','a',0,'needle');
                INSERT INTO chunk_fts_path_rows VALUES(1,'w','a');
            """)

            def cancel_on_match(sql):
                if "chunk_fts MATCH" in sql:
                    cancelled.set()

            con.set_trace_callback(cancel_on_match)
            return con

    with pytest.raises(TimeoutError, match="FTS5"):
        Search()._search_fts_candidates(query, "w", cancel_event=cancelled)
    assert cancelled.is_set()
