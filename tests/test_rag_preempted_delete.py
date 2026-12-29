"""Verify deletion accounting against an isolated SQLite workspace."""

from local_ai_hub.rag import RAGStore


def test_index_step_counts_deletion_only_after_publication(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "obsolete.py"
    source.write_text("def obsolete(): pass\n", encoding="utf-8")
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *args, **kwargs: None)
    workspace = store.workspace_id(str(root))

    def indexed():
        return store.indexed_lexical_paths(workspace=workspace, paths=[source.name])

    initial = store.index_step(str(root), workspace=workspace, max_files=1)
    assert initial["success"] and initial["done"], initial
    assert indexed() == {source.name}
    source.unlink()

    # Yield after selection, before the real SQLite publication starts.
    publish = store.index_paths_step

    def pause_deletion(*args, **kwargs):
        assert kwargs["deleted_paths"] == [source.name]
        kwargs["should_yield"] = lambda: True
        return publish(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "index_paths_step", pause_deletion)
        paused = store.index_step(str(root), workspace=workspace, max_files=1)
    assert paused["success"] and paused["preempted"] and not paused["done"], paused
    assert paused["processed_files"] == paused["deleted_files"] == 0
    assert paused["remaining_changed_files"] == 1
    assert indexed() == {source.name}

    resumed = store.index_step(str(root), workspace=workspace, max_files=1)
    assert resumed["success"] and resumed["done"] and not resumed["preempted"], resumed
    assert resumed["processed_files"] == resumed["deleted_files"] == 1
    assert resumed["remaining_changed_files"] == 0
    assert not indexed()
