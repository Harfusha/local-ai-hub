from contextlib import closing

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.code_index_trigrams import redundant_symbol_fields
from local_ai_hub.repo_tools import RepositoryTools


def test_redundancy_requires_full_text_containment():
    assert redundant_symbol_fields("method", "Container.method", "Container") == {"name", "container"}
    assert redundant_symbol_fields("other", "Container.method", "Elsewhere") == set()
    assert redundant_symbol_fields("Žluť", "Třída.Žluť", "Třída") == {"name", "container"}


def test_compaction_preserves_results_and_nonredundant_fields(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    path = "module.py"
    (root / path).write_text("class Container:\n    def method(self): return 1\n", encoding="utf-8")
    index = CodeIndex({"server": {"state_dir": str(tmp_path / "state")}}, RepositoryTools({}))
    try:
        assert index.update_file(str(root), path)["success"]
        with closing(index._connect()) as con:
            con.execute("""INSERT INTO symbols(root,path,name,kind,line,end_line,container,name_path,signature,access,docstring)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (str(root), path, "delta", "function", 20, 20, "outside", "Elsewhere", "", "public", ""))
            index._replace_symbol_trigrams(con, str(root), [path])
            path_id = con.execute("SELECT id FROM symbol_trigram_paths WHERE root=? AND path=?", (str(root), path)).fetchone()[0]
            for rowid, name, container in con.execute("SELECT rowid,name,container FROM symbols WHERE root=? AND path=?", (str(root), path)):
                for field, raw in (("name", name), ("container", container)):
                    value = str(raw or "").lower()
                    con.executemany("INSERT OR IGNORE INTO symbol_trigram_postings VALUES(?,?,?,?)",
                                    [(path_id, rowid, field, value[i:i+3]) for i in range(len(value)-2)])
            con.execute("UPDATE symbol_trigram_paths SET redundant_grams_compacted=0 WHERE id=?", (path_id,))
            con.commit()
        queries = ("method", "Container", "outside", "delta", "Container method")
        before = {q: index.query(str(root), q)["symbols"] for q in queries}
        assert index._compact_symbol_grams_batch(2)["removed"] == 2
        while index._compact_symbol_grams_batch(8192)["paths_completed"] == 0:
            pass
        after = {q: index.query(str(root), q)["symbols"] for q in queries}
        assert after == before
        assert after["outside"] and after["delta"]
        with closing(index._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM symbol_trigram_postings WHERE field='container' AND gram='out'").fetchone()[0] == 1
    finally:
        index.close()
