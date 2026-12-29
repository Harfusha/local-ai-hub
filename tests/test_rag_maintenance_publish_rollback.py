from contextlib import closing
import sqlite3

from local_ai_hub import rag_maintenance
from test_rag_hybrid import _store


def test_source_change_after_rows_stage_rolls_back_maintenance_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: {
            "operation": operation,
            "language": language,
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
        },
    )
    root = tmp_path / "project"
    root.mkdir()
    source = root / "module.py"
    source.write_text("value = 'before'\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    original_bump = store._bump_workspace_index_generation
    changed = False

    def mutate_during_publish(connection, current_workspace):
        nonlocal changed
        original_bump(connection, current_workspace)
        staged = connection.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (current_workspace, "module.py"),
        ).fetchone()
        if staged and not changed:
            changed = True
            source.write_text("value = 'after'\n", encoding="utf-8")

    monkeypatch.setattr(store, "_bump_workspace_index_generation", mutate_during_publish)
    result = store.index_paths_step(str(root), workspace=workspace, paths=["module.py"])

    assert changed
    assert source.read_text(encoding="utf-8") == "value = 'after'\n"
    assert result.get("success") is False
    assert result.get("error") == "source_changed_before_publish"
    assert result.get("stale_source_paths") == ["module.py"]

    with closing(sqlite3.connect(store.db_path)) as db:
        assert db.execute(
            "SELECT path,text FROM chunks WHERE workspace=?", (workspace,)
        ).fetchall() == []
        assert db.execute(
            "SELECT path FROM files WHERE workspace=?", (workspace,)
        ).fetchall() == []
        assert db.execute(
            "SELECT path FROM project_file_owners WHERE workspace=?", (workspace,)
        ).fetchall() == []
