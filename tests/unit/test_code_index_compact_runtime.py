from contextlib import closing

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def _index(state):
    config = {"server": {"state_dir": str(state)}, "code_index": {"max_index_bytes": 64 * 1024**2}}
    return CodeIndex(config, RepositoryTools(config))


def test_runtime_shared_content_updates_and_reopens(tmp_path):
    roots = [tmp_path / "first", tmp_path / "second"]
    source = "def helper():\n    return 1\n\ndef caller():\n    return helper()\n"
    for root in roots:
        root.mkdir()
        (root / "module.py").write_text(source, encoding="utf-8")
    index = _index(tmp_path / "state")
    for root in roots:
        assert index.update_file(str(root), "module.py")["success"]
        assert index.find_callers(str(root), "helper")["count"] == 1
        assert index.find_referencing_symbols(str(root), "helper")["references_count"] == 1
    with closing(index._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0] == 1
    (roots[0] / "module.py").write_text("def replacement():\n    return 2\n", encoding="utf-8")
    result = index.update_file(str(roots[0]), "module.py")
    assert result["success"]
    assert result["metadata_update"]["refs"]["deleted"] == 1
    reopened = _index(tmp_path / "state")
    assert reopened.find_callers(str(roots[0]), "helper")["count"] == 0
    assert reopened.find_callers(str(roots[1]), "helper")["count"] == 1
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    readonly = CodeIndex(config, RepositoryTools(config), read_only=True)
    assert readonly.find_dead_code(str(roots[1]))["success"]
    reopened._remove_indexed_paths(str(roots[0]), ["module.py"])
    assert reopened.find_callers(str(roots[1]), "helper")["count"] == 1
    with closing(reopened._connect()) as con:
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert con.execute("SELECT COUNT(*) FROM compact_graph_contents").fetchone()[0] == 1
