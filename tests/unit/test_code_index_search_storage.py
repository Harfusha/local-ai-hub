from contextlib import closing

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def test_compact_search_preserves_queries_and_migrates_in_batches(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text(
        'class Třída:\n    def žlutý(self):\n        """Searchable documentation."""\n        return 1\n',
        encoding="utf-8",
    )
    index = CodeIndex({"server": {"state_dir": str(tmp_path / "state")}}, RepositoryTools({}))
    try:
        assert index.update_file(str(root), "module.py")["success"]
        queries = ("žlutý", "Třída", "Searchable documentation", "module", "Třída žlutý", "public MCP tools")
        expected = {q: index.query(str(root), q)["symbols"] for q in queries}
        assert expected["žlutý"] and expected["Searchable documentation"]
        with closing(index._connect()) as con:
            path_id = con.execute(
                "SELECT id FROM symbol_trigram_paths WHERE root=? AND path=?", (str(root), "module.py")
            ).fetchone()[0]
            rowid = con.execute("SELECT rowid FROM symbols WHERE root=? LIMIT 1", (str(root),)).fetchone()[0]
            con.execute("DELETE FROM symbol_search WHERE rowid IN (SELECT rowid FROM symbols WHERE root=?)", (str(root),))
            con.execute("UPDATE symbol_trigram_paths SET path_grams_shared=1 WHERE id=?", (path_id,))
            con.executemany(
                "INSERT INTO symbol_trigram_postings VALUES(?,?,?,?)",
                [(path_id, rowid, "name_path", gram) for gram in ("abc", "def", "ghi")]
                + [(path_id, rowid, "tool_entrypoint", "too")],
            )
            con.commit()
        # A partial migration must use a complete scan, and retain tool evidence.
        first = index._migrate_symbol_search_batch(2)
        assert first["success"] and first["removed"] == 2 and first["paths_completed"] == 0
        assert index._migrate_symbol_search_batch(2)["paths_completed"] == 1
        with closing(index._connect()) as con:
            assert con.execute(
                "SELECT COUNT(*) FROM symbol_trigram_postings WHERE path_id=? AND field='tool_entrypoint'",
                (path_id,),
            ).fetchone()[0] == 1
            con.execute("DELETE FROM symbol_trigram_postings WHERE path_id=? AND field='tool_entrypoint'", (path_id,))
            con.commit()
        assert {q: index.query(str(root), q)["symbols"] for q in queries} == expected
        (root / "module.py").write_text("def replacement(): return 2\n", encoding="utf-8")
        assert index.update_file(str(root), "module.py")["success"]
        assert index.query(str(root), "replacement")["symbols"]
        assert not index.query(str(root), "žlutý")["symbols"]
    finally:
        index.close()


def test_tool_registration_boost_requires_a_text_match(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text(
        "def public_tools(): return 1\ndef unrelated(): return 2\n", encoding="utf-8"
    )
    index = CodeIndex({"server": {"state_dir": str(tmp_path / "state")}}, RepositoryTools({}))
    try:
        assert index.update_file(str(root), "module.py")["success"]
        with closing(index._connect()) as con:
            path_id = con.execute("SELECT id FROM symbol_trigram_paths").fetchone()[0]
            rowid = con.execute("SELECT rowid FROM symbols WHERE name='unrelated'").fetchone()[0]
            con.execute("INSERT INTO symbol_trigram_postings VALUES(?,?,'tool_entrypoint','too')", (path_id, rowid))
            con.commit()
        result = index.query(str(root), "public MCP tools architecture")
        assert {item["name"] for item in result["symbols"]} == {"public_tools"}
        with closing(index._connect()) as con:
            con.execute("DROP TABLE symbol_search")
            con.commit()
        index._query_l1.clear()
        assert index.query(str(root), "public MCP tools architecture")["symbols"] == result["symbols"]
    finally:
        index.close()


def test_schema_preserves_compact_indexes_and_rows(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text("def target(): return 1\n", encoding="utf-8")
    index = CodeIndex({"server": {"state_dir": str(tmp_path / "state")}}, RepositoryTools({}))
    try:
        assert index.update_file(str(root), "module.py")["success"]
        with closing(index._connect()) as con:
            before = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
            index._schema(con)
            names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            assert {"compact_graph_term_content", "compact_graph_file_content"} <= names
            assert con.execute("SELECT COUNT(*) FROM compact_graph_files").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] == before
    finally:
        index.close()
