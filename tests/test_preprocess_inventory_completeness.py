"""Inventory limits must never certify a partial project index."""

from contextlib import closing

from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_preprocess_pages_partial_inventory_without_increasing_limit(indexed_project, monkeypatch):
    root, _base, pre, _index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    for i in range(3):
        (root / f"extra_{i}.py").write_text(f"def extra_{i}(): pass\n", encoding="utf-8")
    pre.repo_tools.max_files = 2
    partial = pre.repo_tools.file_inventory(str(root), include_hashes=False)
    assert partial["success"] and not partial["complete"]
    assert "file_limit" in partial["inventory_status"]["reasons"]
    assert len(partial["files"]) == 2

    assert pre.register(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
    row = pre._project_row(str(root))
    assert row["phase"] == "inventory"
    with pre._db_lock, closing(pre._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == 0
    for _ in range(10):
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        if pre._project_row(str(root))["phase"] == "hash":
            break
    assert pre._project_row(str(root))["phase"] == "hash"
    assert pre.repo_tools.max_files == 2
    with pre._db_lock, closing(pre._connect()) as con:
        paths = {r[0] for r in con.execute("SELECT path FROM file_refs WHERE root=?", (str(root),))}
    assert paths == {"orders.py", "extra_0.py", "extra_1.py", "extra_2.py"}
