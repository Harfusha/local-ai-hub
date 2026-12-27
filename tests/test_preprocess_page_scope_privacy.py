import time

from local_ai_hub import preprocess_project_page, preprocess_status
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


def test_inventory_reports_invalid_registrations_only_without_scope(monkeypatch, tmp_path):
    root = str(tmp_path)
    row = RegisteredProjectRow(root, 1.0)
    snapshot = RegisteredProjectSnapshot(3, (row,), True, "unused", invalid_count=2)
    monkeypatch.setattr(preprocess_project_page, "registered_project_roots", lambda *_args, **_kwargs: snapshot)
    monkeypatch.setattr(preprocess_project_page, "authorized_registration", lambda *_args: True)
    deadline = time.monotonic() + 3
    unscoped = preprocess_project_page._authorized_snapshot(object(), {}, deadline)
    scoped = preprocess_project_page._authorized_snapshot(object(), {"security": {"allowed_roots": [root]}}, deadline)
    assert (unscoped.registered_count, unscoped.invalid_count) == (3, 2)
    assert (scoped.registered_count, scoped.invalid_count) == (1, 0)
    snapshot = RegisteredProjectSnapshot(2, (row,), True, "unused", invalid_count=1)
    changed = preprocess_project_page._authorized_snapshot(object(), {}, deadline)
    same_scope = preprocess_project_page._authorized_snapshot(object(), {"security": {"allowed_roots": [root]}}, deadline)
    assert changed.revision != unscoped.revision
    assert same_scope.revision == scoped.revision


def test_scoped_page_does_not_read_process_wide_metrics(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "project"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root)]},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    try:
        pre.enabled = True
        assert pre.register(str(root))["success"]

        def forbidden():
            raise AssertionError("process-wide metric was read")

        monkeypatch.setattr(pre, "ingestion_reuse_rate", forbidden)
        monkeypatch.setattr(pre, "storage_maintenance_status", forbidden, raising=False)
        status, page = preprocess_project_page.preprocessing_projects_page(
            pre, config=config, offset=0, limit=1, revision=None,
        )
        assert status == 200 and len(page["projects"]) == 1
        assert page["ingestion_reuse_rate"] is None
        assert "storage_maintenance" not in page
    finally:
        pre.close()


def test_scoped_project_page_does_not_expose_global_maintenance_or_reuse(monkeypatch, tmp_path):
    root = str(tmp_path)
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(root, 1.0),), True, "a" * 64)
    monkeypatch.setattr(preprocess_project_page, "_authorized_snapshot", lambda *_args: snapshot)
    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", lambda *_args, **_kwargs: {
        "success": True, "projects": [{"root": root}], "queue_summary": {},
        "storage_maintenance": {"scope": "process_local_bounded_slices"}, "ingestion_reuse_rate": 0.75,
    })
    status, page = preprocess_project_page.preprocessing_projects_page(
        object(), config={"security": {"allowed_roots": [root]}}, offset=0, limit=1, revision=None,
    )
    assert status == 200 and page["projects"] == [{"root": root}]
    assert "storage_maintenance" not in page
    assert page.get("ingestion_reuse_rate") is None
