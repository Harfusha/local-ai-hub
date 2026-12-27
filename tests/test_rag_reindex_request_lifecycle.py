"""Exercise the persisted RAG reindex target through real SQLite indexing."""
from contextlib import closing

from test_rag_hybrid import _qualified_embedding_route_for_algorithm_tests, _store


def test_requested_space_is_consumed_only_after_all_paths_are_reindexed(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    for name in ("first.py", "second.py"):
        (root / name).write_text(f"def {name[:-3]}(): return 1\n", encoding="utf-8")
    workspace = "reindex-lifecycle"
    store.services.space_id = "old-space"
    initial = store.index_paths_step(str(root), workspace=workspace,
                                    paths=["first.py", "second.py"])
    assert initial["success"] is True, initial
    store.services.space_id = "new-space"
    result = store.search("query", workspace=workspace, use_reranker=False, language="en")
    assert result["reindex_requested"] is True, result
    assert result["reindex_scheduled"] is False, result
    assert store.paths_needing_reindex(str(root), workspace=workspace) == ["first.py", "second.py"]

    with monkeypatch.context() as patch:
        patch.setattr(store.services, "embed", lambda *_a, **_kw: {
            "success": False, "error_code": "embedding_backend_unavailable",
        })
        failed = store.index_paths_step(str(root), workspace=workspace, paths=["first.py"])
        assert failed["success"] is False, failed
    with closing(store._connect()) as con:
        assert store._stored_workspace_reindex_target(con, workspace) == "new-space"
    assert store.paths_needing_reindex(str(root), workspace=workspace) == ["first.py", "second.py"]

    first = store.index_paths_step(str(root), workspace=workspace, paths=["first.py"])
    assert first["success"] is True, first
    with closing(store._connect()) as con:
        assert store._stored_workspace_reindex_target(con, workspace) == "new-space"
    second = store.index_paths_step(str(root), workspace=workspace, paths=["second.py"])
    assert second["success"] is True, second
    with closing(store._connect()) as con:
        assert store._stored_workspace_reindex_target(con, workspace) is None
        assert store._stored_workspace_embedding_space(con, workspace) == "new-space"
    assert store.paths_needing_reindex(str(root), workspace=workspace) == []
