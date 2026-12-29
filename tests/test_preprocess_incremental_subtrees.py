"""Watcher batches must reconcile subtree changes and respect inventory limits."""

from contextlib import closing

from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def _paths(pre, root):
    with closing(pre._connect()) as con:
        return {row[0] for row in con.execute("SELECT path FROM file_refs WHERE root=?", (str(root),))}


def _register_inventory(root, pre):
    assert pre.register(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))


def test_deleted_subtree_in_mixed_batch_requires_full_inventory(indexed_project, monkeypatch):
    root, _base, pre, _index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    folder = root / "folder"
    folder.mkdir()
    child = folder / "a.py"
    child.write_text("value = 1\n", encoding="utf-8")
    _register_inventory(root, pre)
    assert "folder/a.py" in _paths(pre, root)

    child.unlink()
    folder.rmdir()
    (root / "orders.py").write_text("value = 2\n", encoding="utf-8")
    row = dict(pre._project_row(str(root)))
    assert not pre._step_incremental_inventory(row, {"folder", "orders.py"})
    assert pre._step_inventory(row)
    assert _paths(pre, root) == {"orders.py"}


def test_incremental_addition_cannot_bypass_inventory_limit(indexed_project, monkeypatch):
    root, _base, pre, _index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    pre.repo_tools.max_files = 1
    _register_inventory(root, pre)
    (root / "new.py").write_text("value = 1\n", encoding="utf-8")
    row = dict(pre._project_row(str(root)))
    assert not pre._step_incremental_inventory(row, {"new.py"})
    pre._set_project(str(root), phase="inventory", status="running")
    row = dict(pre._project_row(str(root)))
    assert pre._step_inventory(row)
    assert _paths(pre, root) == {"orders.py"}
    # A full paged pass must verify coverage before publishing the addition.
    for _ in range(12):
        row = dict(pre._project_row(str(root)))
        if row["phase"] == "hash":
            break
        assert pre._step_inventory(row)
    assert pre._project_row(str(root))["phase"] == "hash"
    assert _paths(pre, root) == {"orders.py", "new.py"}
