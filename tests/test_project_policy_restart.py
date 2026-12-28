"""Restart rechecks offline project policy while preserving operator state."""

import time

from local_ai_hub.preprocess import ProjectPreprocessor
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_restart_revalidates_offline_config_without_resuming_paused_or_waiting(indexed_project, monkeypatch):
    root, _base, pre, _index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    (root / "keep.py").write_text("value = 1\n", encoding="utf-8")
    paused = root.parent / "paused"
    waiting = root.parent / "waiting"
    paused.mkdir()
    waiting.mkdir()
    for path in (root, paused, waiting):
        assert pre.register(str(path))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
    assert pre._step_hash(dict(pre._project_row(str(root))))
    pre._set_project(str(root), status="complete", phase="complete", next_check_at=time.time() + 1800)
    assert pre.pause(str(paused))["success"]
    (paused / "paused.py").write_text("value = 1\n", encoding="utf-8")
    (waiting / "waiting.py").write_text("value = 1\n", encoding="utf-8")
    assert pre._step_inventory(dict(pre._project_row(str(waiting))))
    assert pre._step_hash(dict(pre._project_row(str(waiting))))
    retry = time.time() + 600
    pre._set_project(str(waiting), status="waiting", phase="code_index", retry_after=retry,
                     next_check_at=retry, last_error="code_index_batch_failed:MemoryError")
    before = dict(pre._project_row(str(root)))
    assert pre.close()

    # Change policy while the Hub is stopped.
    (root / ".local-ai.toml").write_text('exclude_paths = ["orders.py"]\n', encoding="utf-8")
    (paused / ".local-ai.toml").write_text('exclude_paths = ["paused.py"]\n', encoding="utf-8")
    (waiting / ".local-ai.toml").write_text('exclude_paths = ["waiting.py"]\n', encoding="utf-8")
    reopened = ProjectPreprocessor(pre.config, None, pre.rag, pre.scheduler, None, pre.repo_tools)
    reopened.enabled = True
    monkeypatch.setattr(reopened, "_yield", lambda: False)
    try:
        row = reopened._project_row(str(root))
        assert row["phase"] == "inventory"
        assert row["status"] in {"queued", "waiting"}
        assert row["inventory_request_generation"] > before["inventory_request_generation"]
        assert row["inventory_content_recheck_generation"] == before["inventory_content_recheck_generation"]
        assert reopened._project_row(str(paused))["paused"] == 1
        waiting_row = reopened._project_row(str(waiting))
        assert waiting_row["status"] == "waiting" and waiting_row["retry_after"] == retry
        assert reopened._step_inventory(dict(row))
        from contextlib import closing
        with closing(reopened._connect()) as con:
            refs = con.execute("SELECT path,needs_hash FROM file_refs WHERE root=?", (str(root),)).fetchall()
        assert {ref["path"] for ref in refs} == {"keep.py"}
        assert refs[0]["needs_hash"] == 0

        # A waiting project keeps its deadline. Its eventual retry uses the
        # new policy, and a paused project applies policy only after resume.
        assert waiting_row["phase"] == "inventory"
        reopened._set_project(str(waiting), status="queued", retry_after=0, next_check_at=0)
        assert reopened._step_inventory(dict(reopened._project_row(str(waiting))))
        assert reopened.resume(str(paused), source="battery")["success"]
        paused_row = reopened._project_row(str(paused))
        assert not paused_row["paused"] and paused_row["phase"] == "inventory"
        assert reopened._step_inventory(dict(paused_row))
        with closing(reopened._connect()) as con:
            for path in (paused, waiting):
                assert con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (str(path),)).fetchone()[0] == 0
    finally:
        assert reopened.close()
