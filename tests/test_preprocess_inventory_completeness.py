"""Inventory limits must never certify a partial project index."""

from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_preprocess_refuses_partial_inventory_and_recovers_with_larger_limit(indexed_project, monkeypatch):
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
    assert not pre._step_inventory(dict(pre._project_row(str(root))))
    row = pre._project_row(str(root))
    assert row["phase"] == "inventory"
    assert row["last_error"] == "inventory_incomplete:file_limit"
    status = pre.status(str(root))
    assert status["projects"][0]["error_code"] == "inventory_incomplete"

    full = pre.repo_tools.file_inventory(str(root), include_hashes=False, max_files=10)
    assert full["complete"] and len(full["files"]) == 4
    pre.repo_tools.max_files = 10
    assert pre.refresh(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
