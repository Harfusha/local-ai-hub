from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_eviction_coverage_prioritizes_unavailability_then_deferral_then_indexing(tmp_path):
    index = CodeIndex({"server": {"state_dir": str(tmp_path)}}, SimpleNamespace())
    assert index._eviction_coverage("repo") is None
    state = {"queued": True, "evicted": True, "indexing": True, "deferred": True, "available": False}
    index.set_evicted_root_request_callback(lambda root: state)
    for reason, queued, clear in [
        ("eviction_status_unavailable", False, "available"),
        ("code_index_budget_limited", True, "deferred"),
        ("code_index_in_progress", True, "indexing"),
        ("lru_eviction", True, "evicted"),
    ]:
        assert index._eviction_coverage("repo") == {
            "complete": False,
            "scope": "persisted_index",
            "reason": reason,
            "reindex_queued": queued,
        }
        del state[clear]
    assert index._eviction_coverage("repo") is None


def test_deferred_and_running_index_never_report_complete_cached_symbols(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    tools = RepositoryTools(config)
    index = CodeIndex(config, tools)
    prep = ProjectPreprocessor(config, services=None, rag=None, scheduler=SimpleNamespace(),
                               runtime=None, repo_tools=tools, code_index=index)
    prep._init_db()
    index.set_evicted_root_request_callback(prep.request_code_index_rebuild)
    try:
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                        "VALUES(?,?,'complete','complete',0,0)", (str(root), "workspace"))
        with closing(index._connect()) as con, con:
            con.execute("INSERT INTO symbols(root,path,name,kind,line,end_line,container,name_path,signature,access,docstring) "
                        "VALUES(?, 'module.py','sample','function',1,1,'','sample','','public','')", (str(root),))
        assert "coverage" not in index.find_symbol(str(root), "sample")
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='waiting',phase='file_card_enrichment',stats_json=? WHERE root=?",
                        ('{"code_index_deferred":true}', str(root)))
        assert prep.request_code_index_rebuild(str(root))["deferred"]
        assert index.find_symbol(str(root), "sample")["coverage"]["reason"] == "code_index_budget_limited"
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET stats_json=? WHERE root=?",
                        ('{"code_index_deferred":true,"code_index_timeout_deferred":true}', str(root)))
        coverage = index.find_symbol(str(root), "sample")["coverage"]
        assert coverage["reason"] == "code_index_timeout" and not coverage["complete"]
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='running',phase='code_index',stats_json='{}' WHERE root=?", (str(root),))
        coverage = index.find_symbol(str(root), "sample")["coverage"]
        assert coverage["reason"] == "code_index_in_progress" and coverage["reindex_queued"]
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (str(root),))
        assert "coverage" not in index.find_symbol(str(root), "sample")
    finally:
        prep.close()
