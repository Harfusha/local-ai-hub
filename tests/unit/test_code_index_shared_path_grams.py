from contextlib import closing

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def _index(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    path = "special_directory.py"
    (root / path).write_text("def alpha(): return 1\ndef beta(): return 2\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools({}))
    assert index.update_file(str(root), path)["success"]
    return index, root, path, config


def _logical_paths(index):
    with closing(index._connect()) as con:
        return [tuple(row) for row in con.execute(
            "SELECT root,path,symbol_rowid,field,gram FROM symbol_trigrams "
            "WHERE field='path' ORDER BY root,path,symbol_rowid,gram"
        )]


def _legacy_shared_path(index, root, path):
    with closing(index._connect()) as con:
        path_id = con.execute(
            "SELECT id FROM symbol_trigram_paths WHERE root=? AND path=?", (str(root), path)
        ).fetchone()[0]
        con.executemany(
            "INSERT INTO symbol_trigram_postings VALUES(?,-1,'path',?)",
            ((path_id, path.lower()[i:i + 3]) for i in range(len(path) - 2)),
        )
        con.execute("UPDATE symbol_trigram_paths SET path_grams_shared=1 WHERE id=?", (path_id,))
        con.execute("DELETE FROM symbol_search WHERE rowid IN (SELECT rowid FROM symbols WHERE root=? AND path=?)",
                    (str(root), path))
        con.commit()


def test_shared_path_grams_preserve_search_and_legacy_migration(tmp_path):
    index, root, path, config = _index(tmp_path)
    try:
        _legacy_shared_path(index, root, path)
        shared = _logical_paths(index)
        assert shared
        before = index.query(str(root), "special directory")["symbols"]
        assert {item["name"] for item in before} == {"alpha", "beta"}
        with closing(index._connect()) as con:
            con.execute("""INSERT INTO symbol_trigram_postings(path_id,symbol_rowid,field,gram)
                SELECT p.id,s.rowid,'path',t.gram FROM symbol_trigram_paths p
                JOIN symbols s ON s.root=p.root AND s.path=p.path
                JOIN symbol_trigram_postings t ON t.path_id=p.id AND t.symbol_rowid=-1""")
            con.execute("DELETE FROM symbol_trigram_postings WHERE symbol_rowid=-1")
            con.execute("UPDATE symbol_trigram_paths SET path_grams_shared=0")
            con.commit()
        assert _logical_paths(index) == shared
        assert index._migrate_path_grams_batch()["converted"] > 0
        assert _logical_paths(index) == shared
        assert index.query(str(root), "special directory")["symbols"] == before
        with closing(index._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM symbol_trigram_postings WHERE field='path'").fetchone()[0] < len(shared)
    finally:
        index.close()


def test_legacy_view_is_upgraded_on_reopen(tmp_path):
    index, root, path, config = _index(tmp_path)
    _legacy_shared_path(index, root, path)
    with closing(index._connect()) as con:
        con.execute("""INSERT INTO symbol_trigram_postings(path_id,symbol_rowid,field,gram)
            SELECT p.id,s.rowid,'path',t.gram FROM symbol_trigram_paths p
            JOIN symbols s ON s.root=p.root AND s.path=p.path
            JOIN symbol_trigram_postings t ON t.path_id=p.id AND t.symbol_rowid=-1""")
        con.execute("DELETE FROM symbol_trigram_postings WHERE symbol_rowid=-1")
        con.execute("DROP TRIGGER prune_single_posting")
        con.execute("DROP VIEW symbol_trigrams")
        con.execute("ALTER TABLE symbol_trigram_paths DROP COLUMN path_grams_shared")
        con.execute("""CREATE VIEW symbol_trigrams AS SELECT p.root,p.path,t.symbol_rowid,t.field,t.gram
            FROM symbol_trigram_paths p JOIN symbol_trigram_postings t ON t.path_id=p.id""")
        con.commit()
    index.close()
    reopened = CodeIndex(config, RepositoryTools({}))
    try:
        with closing(reopened._connect()) as con:
            assert "path_grams_shared" in {row[1] for row in con.execute("PRAGMA table_info(symbol_trigram_paths)")}
        assert reopened.query(str(root), "special directory")["symbols"]
    finally:
        reopened.close()


def test_read_only_query_observes_writer_commits(tmp_path):
    writer, root, path, config = _index(tmp_path)
    reader = CodeIndex(config, RepositoryTools({}), read_only=True)
    try:
        assert reader.query(str(root), "alpha")["symbols"]
        (root / path).write_text("def gamma(): return 3\n", encoding="utf-8")
        assert writer.update_file(str(root), path)["success"]
        assert not reader.query(str(root), "alpha")["symbols"]
        assert reader.query(str(root), "gamma")["symbols"]
    finally:
        reader.close()
        writer.close()


def test_bounded_migration_vacuum_preserves_index(tmp_path):
    index, root, _, _ = _index(tmp_path)
    try:
        with closing(index._connect()) as con:
            con.execute("CREATE TABLE fragmentation_fixture (value BLOB)")
            con.executemany("INSERT INTO fragmentation_fixture VALUES (?)", [(b"x" * 8192,)] * 128)
            con.execute("DROP TABLE fragmentation_fixture")
            con.commit()
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = index.measure_storage()["physical_bytes"]
        index.max_index_bytes = int(before / 1.05)
        result = index.enforce_size_limit()
        assert result["vacuum"]["method"] == "bounded_migration_vacuum"
        assert result["within_budget"]
        assert result["evicted_paths"] == []
        assert index.query(str(root), "alpha")["symbols"]
    finally:
        index.close()
