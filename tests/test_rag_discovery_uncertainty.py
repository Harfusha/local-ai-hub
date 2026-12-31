"""Full RAG discovery must not certify a partial filesystem scan."""

from contextlib import closing
import os
from pathlib import Path

from tests.test_audit_round3_rag import fixture_store  # noqa: F401


def _file_rows(store, workspace):
    with closing(store._connect()) as con:
        return [tuple(row) for row in con.execute(
            "SELECT * FROM files WHERE workspace=? ORDER BY path", (workspace,)
        )]


def _paths(store, workspace):
    with closing(store._connect()) as con:
        return {row[0] for row in con.execute(
            "SELECT path FROM files WHERE workspace=?", (workspace,)
        )}


def _assert_incomplete(result):
    assert result["success"] is False, result
    assert result["retryable"] is True, result
    assert result["error_code"] == "rag_discovery_incomplete", result


def test_unreadable_new_directory_does_not_publish_partial_inventory(fixture_store, monkeypatch):
    root, store = fixture_store
    workspace = store.workspace_id(str(root))
    (root / "healthy.py").write_text("def healthy(): return 1\n", encoding="utf-8")
    assert store.index(str(root), workspace=workspace)["success"] is True
    before = _file_rows(store, workspace)
    (root / "healthy.py").unlink()
    hidden = root / "new_directory"
    hidden.mkdir()
    (hidden / "new.py").write_text("def new(): return 2\n", encoding="utf-8")
    scandir = os.scandir

    def fail_new_directory(path):
        if Path(path) == hidden:
            raise PermissionError("fixture directory unavailable")
        return scandir(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", fail_new_directory)
        result = store.index(str(root), workspace=workspace)
    _assert_incomplete(result)
    assert _file_rows(store, workspace) == before
    assert store.index(str(root), workspace=workspace)["success"] is True
    assert _paths(store, workspace) == {"new_directory/new.py"}


def test_new_path_stat_failure_does_not_publish_partial_inventory(fixture_store, monkeypatch):
    root, store = fixture_store
    workspace = store.workspace_id(str(root))
    (root / "healthy.py").write_text("def healthy(): return 1\n", encoding="utf-8")
    assert store.index(str(root), workspace=workspace)["success"] is True
    before = _file_rows(store, workspace)
    (root / "healthy.py").write_text("def healthy(): return 42\n", encoding="utf-8")
    new_path = root / "new.py"
    new_path.write_text("def new(): return 2\n", encoding="utf-8")
    original_iter = store._iter_files
    original_stat = Path.stat
    yielded = False

    def tracked_iter(*args, **kwargs):
        nonlocal yielded
        for path in original_iter(*args, **kwargs):
            if path == new_path:
                yielded = True
            yield path

    def fail_new_stat(path, *args, **kwargs):
        if yielded and path == new_path:
            raise PermissionError("fixture file unavailable after discovery")
        return original_stat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_iter_files", tracked_iter)
        patch.setattr(Path, "stat", fail_new_stat)
        result = store.index(str(root), workspace=workspace)
    assert yielded
    _assert_incomplete(result)
    assert _file_rows(store, workspace) == before
    assert store.index(str(root), workspace=workspace)["success"] is True
    assert _paths(store, workspace) == {"healthy.py", "new.py"}
