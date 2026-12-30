"""Code-index failure must leave a durable retry instead of completing."""

from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_memory_error_preserves_code_index_retry(indexed_project, monkeypatch):
    root, _base, pre, index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    pre.code_index = index
    assert pre.register(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
    assert pre._step_hash(dict(pre._project_row(str(root))))
    pre._set_project(str(root), phase="code_index", status="queued")

    def fail_batch(*_args):
        raise MemoryError("synthetic allocation failure")

    update = index.update_files_batch
    monkeypatch.setattr(index, "update_files_batch", fail_batch)
    pre._run_project_step(dict(pre._project_row(str(root))))
    waiting = pre._project_row(str(root))
    assert waiting["phase"] == "code_index"
    assert waiting["status"] == "queued"  # Retry remains queued until its deadline.
    assert waiting["last_error"] == "code_index_batch_failed:MemoryError"
    assert waiting["retry_after"] > 0

    # Simulate the scheduler admitting the due retry after its backoff.
    monkeypatch.setattr(index, "update_files_batch", update)
    pre._set_project(str(root), phase="code_index", status="queued", retry_after=0, next_check_at=0)
    for _ in range(4):
        pre._run_project_step(dict(pre._project_row(str(root))))
        if pre._project_row(str(root))["phase"] != "code_index":
            break
    recovered = pre._project_row(str(root))
    assert recovered["phase"] == "deterministic"
    assert recovered["last_error"] != "code_index_batch_failed:MemoryError"
