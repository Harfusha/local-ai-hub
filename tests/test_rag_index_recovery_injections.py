from contextlib import contextmanager
from pathlib import Path

import pytest

from local_ai_hub import rag_maintenance
from test_rag_hybrid import _store


def test_source_change_during_embedding_leaves_path_retryable(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: {
            "operation": operation, "language": language, "model": "test-embedding-model",
            "backend": "test-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )
    root = tmp_path / "project"
    root.mkdir()
    source = root / "module.py"
    source.write_text("value = 'before'\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    original_check = rag_maintenance._rag_source_still_current
    mutated = False
    checks = 0

    def mutate_at_publish_check(*args, **kwargs):
        nonlocal mutated, checks
        checks += 1
        if not mutated:
            mutated = True
            source.write_text("value = 'after'\n", encoding="utf-8")
        return original_check(*args, **kwargs)

    monkeypatch.setattr(rag_maintenance, "_rag_source_still_current", mutate_at_publish_check)
    result = store.index_paths_step(str(root), workspace=workspace, paths=["module.py"])
    assert mutated and checks >= 1
    assert result.get("success") is False
    assert result.get("error") == "source_changed_before_publish"
    assert store.indexed_paths(workspace=workspace, paths=["module.py"]) == set()

    # Restore only the publish-check injection, retaining the qualified fake route.
    monkeypatch.setattr(rag_maintenance, "_rag_source_still_current", original_check)
    retry = store.index_paths_step(str(root), workspace=workspace, paths=["module.py"])
    assert retry.get("success") is True
    assert store.indexed_paths(workspace=workspace, paths=["module.py"]) == {"module.py"}
    assert store.indexed_chunk_paths(workspace=workspace, paths=["module.py"]) == {"module.py"}


def test_source_change_after_write_lock_leaves_path_retryable(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: {
            "operation": operation, "language": language, "model": "test-embedding-model",
            "backend": "test-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )
    root = tmp_path / "project"
    root.mkdir()
    source = root / "module.py"
    source.write_text("value = 'before'\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    original_transaction = rag_maintenance.write_transaction
    changed = False

    @contextmanager
    def mutate_after_write_lock(*args, **kwargs):
        nonlocal changed
        with original_transaction(*args, **kwargs) as connection:
            if not changed:
                changed = True
                source.write_text("value = 'after'\n", encoding="utf-8")
            yield connection

    monkeypatch.setattr(rag_maintenance, "write_transaction", mutate_after_write_lock)
    result = store.index_paths_step(str(root), workspace=workspace, paths=["module.py"])

    assert changed
    assert result.get("success") is False
    assert result.get("error") == "source_changed_before_publish"
    assert store.indexed_paths(workspace=workspace, paths=["module.py"]) == set()


def test_source_change_during_publish_leaves_path_retryable(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: {
            "operation": operation, "language": language, "model": "test-embedding-model",
            "backend": "test-backend", "device": "cpu", "model_digest": "a" * 64,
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
        published_file = connection.execute(
            "SELECT 1 FROM files WHERE workspace=? AND path=?",
            (current_workspace, "module.py"),
        ).fetchone()
        if published_file and not changed:
            changed = True
            source.write_text("value = 'after'\n", encoding="utf-8")

    monkeypatch.setattr(store, "_bump_workspace_index_generation", mutate_during_publish)
    result = store.index_paths_step(str(root), workspace=workspace, paths=["module.py"])

    assert changed
    assert result.get("success") is False
    assert result.get("error") == "source_changed_before_publish"
    assert store.indexed_paths(workspace=workspace, paths=["module.py"]) == set()
