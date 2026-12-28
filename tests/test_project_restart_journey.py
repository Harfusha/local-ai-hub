"""Synthetic project configuration, restart and cleanup recovery journey."""

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.project_config import resolve_project_context
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_project_config_refresh_restart_and_cleanup_recovery(indexed_project, monkeypatch):
    root, _base, pre, _index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    assert pre.register(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
    assert pre._step_hash(dict(pre._project_row(str(root))))
    assert pre._step_lexical({"root": str(root)})
    assert pre.candidate_paths_lexical(str(root), "settle_order") == ["orders.py"]

    config = root / ".local-ai.toml"
    config.write_text('exclude_paths = ["orders.py"]\n', encoding="utf-8")
    assert resolve_project_context(root, pre.state_dir).settings.exclude_paths == ("orders.py",)
    assert pre.refresh(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
    assert pre._step_hash(dict(pre._project_row(str(root))))
    assert pre._step_lexical({"root": str(root)})
    assert pre.candidate_paths_lexical(str(root), "settle_order") == []

    # Simulate a secondary-index cleanup failure in this isolated fixture.
    monkeypatch.setattr(pre, "_purge_project_secondary_indexes", lambda *_args: False)
    failed = pre.unregister(str(root), purge_data=True)
    assert not failed["success"]
    assert pre._project_row(str(root))["last_error"] == "project_cleanup_pending"
    assert pre.close()

    # Fixture RAG only supplies workspace_id; no secondary store exists here.
    reopened = ProjectPreprocessor(pre.config, None, None, pre.scheduler, None, pre.repo_tools)
    reopened.enabled = True
    try:
        assert reopened._project_row(str(root))["last_error"] == "project_cleanup_pending"
        blocked = reopened.register(str(root))
        assert not blocked["success"]
        assert blocked["error_code"] == "project_cleanup_pending"
        assert reopened.unregister(str(root), purge_data=True)["success"]
        assert reopened._project_row(str(root)) is None
        assert (root / "orders.py").exists()
        assert config.exists()
    finally:
        assert reopened.close()
