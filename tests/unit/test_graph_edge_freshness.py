import os

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


@pytest.fixture
def graph(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "graph.py"
    source.write_text(
        "class Base:\n    pass\n\nclass Child(Base):\n    pass\n\n"
        "def target():\n    return 1\n\ndef caller():\n    return target()\n",
        encoding="utf-8",
    )
    config = {"server": {"state_dir": str(tmp_path / "state")}, "search": {"prefer_git_files": False}}
    index = CodeIndex(config, repo_tools=RepositoryTools(config))
    try:
        assert index.update_file(str(root), "graph.py")["success"]
        yield index, root, source
    finally:
        index.close()


@pytest.mark.parametrize(("method", "symbol", "edges"), [
    ("find_callers", "target", "callers"),
    ("find_callees", "caller", "callees"),
    ("find_implementations", "Base", "implementations"),
])
@pytest.mark.parametrize("change", ["unchanged", "size", "mtime", "removed"])
def test_unscoped_graph_candidates_have_file_stat_freshness(graph, method, symbol, edges, change):
    index, root, source = graph
    before = source.stat()
    if change == "size":
        with source.open("ab") as stream:
            stream.write(b"# extra\n")
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    elif change == "mtime":
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 5_000_000_000))
    elif change == "removed":
        source.unlink()
    result = getattr(index, method)(str(root), symbol)
    assert result[edges], result
    if change == "unchanged":
        assert result["freshness"]["status"] == "stat_current_candidates"
        assert result.get("stale", False) is False
    else:
        assert result["stale"] is True
        assert result["freshness"]["status"] == "stale_candidates"
        assert result["coverage"]["complete"] is False


@pytest.mark.parametrize(("method", "edges"), [
    ("find_callers", "callers"), ("find_callees", "callees"),
    ("find_implementations", "implementations"),
])
def test_empty_graph_edges_do_not_certify_current_source(graph, method, edges):
    index, root, _ = graph
    result = getattr(index, method)(str(root), "absent_symbol")
    assert result[edges] == []
    assert result["coverage"]["complete"] is False
    assert result["coverage"]["freshness_status"] == "no_candidates"


def test_graph_check_bounds_paths_without_inventing_freshness(graph, monkeypatch):
    from local_ai_hub import code_index_edge_freshness as freshness

    index, root, source = graph
    second = root / "second.py"
    second.write_text("def another():\n    target()\n", encoding="utf-8")
    assert index.update_file(str(root), second.name)["success"]
    monkeypatch.setattr(freshness, "_MAX_PATHS", 1)
    result = index.find_callers(str(root), "target")
    assert [row["path"] for row in result["callers"]] == [source.name, second.name]
    assert result["freshness"]["status"] == "verification_incomplete"
    assert result["freshness"]["checked_paths"] == result["freshness"]["unknown_path_count"] == 1
    assert result["coverage"]["complete"] is False
    assert "stale" not in result


def test_graph_with_current_file_stats_still_has_partial_source_coverage(graph):
    from local_ai_hub.services import LocalAIServices

    index, root, source = graph
    source.write_text("def outer(): middle()\ndef middle(): inner()\ndef inner(): pass\n", encoding="utf-8")
    assert index.update_file(str(root), source.name)["success"]
    service = LocalAIServices.__new__(LocalAIServices)
    service.code_index = index
    result = service.call_graph(str(root), "middle")
    assert result["caller_count"] == result["callee_count"] == 1
    assert result["freshness"]["status"] == "stat_current_candidates"
    assert result["partial"] is True
