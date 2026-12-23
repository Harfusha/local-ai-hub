import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def test_compact_postings_preserve_lookup_reopen_and_root_isolation(tmp_path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "search": {"prefer_git_files": False}}
    tools = RepositoryTools(cfg)
    roots = [tmp_path / "alpha", tmp_path / "beta"]
    path = "service_with_a_long_repeated_path.py"
    index = CodeIndex(cfg, repo_tools=tools)
    for root, name in zip(roots, ["AlphaHandler", "BetaHandler"]):
        root.mkdir()
        (root / path).write_text(f"def {name}():\n    return 42\n", encoding="utf-8")
        assert index.update_files_batch(str(root), [path])["files_processed"] == 1
    with closing(index._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM symbol_trigram_paths").fetchone()[0] == 2
        columns = {row[1] for row in con.execute("PRAGMA table_info(symbol_trigram_postings)")}
        assert columns == {"path_id", "gram", "symbol_rowid", "field"}
        # FTS stores one searchable row per symbol without expanding each gram.
        assert con.execute("SELECT COUNT(*) FROM symbol_search").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM symbol_trigrams").fetchone()[0] == 0
    index.close()
    index = CodeIndex(cfg, repo_tools=tools)
    try:
        for root, name in zip(roots, ["AlphaHandler", "BetaHandler"]):
            assert {s["name"] for s in index.query(str(root), "Handler")["symbols"]} == {name}
        index._remove_indexed_paths(str(roots[0]), [path])
        with closing(index._connect()) as con:
            assert con.execute("SELECT count(*) FROM symbol_trigram_paths").fetchone()[0] == 1
            assert con.execute("SELECT count(*) FROM symbol_search").fetchone()[0] == 1
            assert con.execute(
                "SELECT count(*) FROM symbol_search JOIN symbols s ON s.rowid=symbol_search.rowid "
                "WHERE symbol_search MATCH ? AND s.root=?", ('\"handler\"', str(roots[1])),
            ).fetchone()[0] == 1
    finally:
        index.close()


def test_orphan_pruning_respects_active_roots_and_row_limit(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("def ExampleHandler(): pass\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(cfg, repo_tools=RepositoryTools(cfg))
    try:
        assert index.update_files_batch(str(root), ["main.py"])["files_processed"] == 1
        with closing(index._connect()) as con:
            # Existing orphan postings can be present in older derived caches.
            path_id = con.execute("SELECT id FROM symbol_trigram_paths WHERE root=?", (str(root),)).fetchone()[0]
            symbol_id = con.execute("SELECT rowid FROM symbols WHERE root=?", (str(root),)).fetchone()[0]
            con.executemany(
                "INSERT INTO symbol_trigram_postings(path_id,symbol_rowid,field,gram) VALUES(?,?,?,?)",
                [(path_id, symbol_id, "name", gram) for gram in ("abc", "bcd", "cde", "def", "efg")],
            )
            con.execute("DELETE FROM symbols")
            con.commit()
        index._active_roots_provider = lambda: [str(root)]
        protected = index.prune_orphaned_trigrams(dry_run=False)
        assert protected["rows_pruned"] == 0
        before = protected["orphan_trigrams_available"]
        assert before > 3
        index._active_roots_provider = lambda: []
        assert index.prune_orphaned_trigrams(dry_run=False, max_rows=3)["rows_pruned"] == 3
        assert index.prune_orphaned_trigrams()["orphan_trigrams_available"] == before - 3
    finally:
        index.close()


def test_previous_trigram_layout_is_archived_once_and_durable_state_stays_intact(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    cfg = {"server": {"state_dir": str(state)}}
    old = state / "code-index.sqlite3"
    with closing(sqlite3.connect(old)) as con:
        con.executescript("""
            CREATE TABLE symbols(root,path,name);
            CREATE TABLE symbol_trigrams(root,path,symbol_rowid,field,gram);
            INSERT INTO symbol_trigrams VALUES('demo','main.py',1,'name','abc');
        """)
    durable = state / "preprocess.sqlite3"
    durable.write_bytes(b"untouched")
    for _ in range(2):
        index = CodeIndex(cfg, repo_tools=RepositoryTools(cfg))
        index.close()
    archived, = state.glob("code-index.sqlite3.corrupt-*")
    with closing(sqlite3.connect(archived)) as con:
        assert con.execute("SELECT gram FROM symbol_trigrams").fetchone() == ("abc",)
    assert durable.read_bytes() == b"untouched"


def test_schema_change_never_splits_a_live_wal_from_the_index(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    cfg = {"server": {"state_dir": str(state)}}
    old = state / "code-index.sqlite3"
    with closing(sqlite3.connect(old)) as owner:
        owner.execute("PRAGMA journal_mode=WAL")
        owner.executescript("""
            CREATE TABLE symbols(root,path,name);
            CREATE TABLE symbol_trigrams(root,path,symbol_rowid,field,gram);
            INSERT INTO symbol_trigrams VALUES('demo','main.py',1,'name','abc');
        """)
        with pytest.raises(sqlite3.DatabaseError, match="offline cache"):
            CodeIndex(cfg, repo_tools=RepositoryTools(cfg))
        assert not list(state.glob("code-index.sqlite3.corrupt-*"))
        assert owner.execute("SELECT gram FROM symbol_trigrams").fetchone() == ("abc",)
    with closing(sqlite3.connect(old)) as con:
        assert con.execute("SELECT gram FROM symbol_trigrams").fetchone() == ("abc",)
