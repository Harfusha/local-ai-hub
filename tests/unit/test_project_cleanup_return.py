"""A checkout returning during orphan cleanup must retain its registration."""

from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_checkout_returning_during_secondary_cleanup_is_requeued(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False,
                                              foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(pre, "_wake_all", lambda: None)
    try:
        assert pre.register(str(root))["success"]
        root.rmdir()

        def finish_secondary_purge(resolved, workspace):
            assert resolved == str(root) and workspace
            root.mkdir()
            return True

        monkeypatch.setattr(pre, "_purge_project_secondary_indexes", finish_secondary_purge)
        result = pre._unregister_locked(str(root), True, require_missing=True)
        row = pre._project_row(str(root))
        assert row is not None, result
        assert row["status"] == "queued" and row["phase"] == "inventory"
        assert row["paused"] == 0 and row["force_refresh"] == 1
        assert row["last_error"] is None
    finally:
        pre.close()


def test_interrupted_purge_cannot_be_bypassed_by_unregister_without_purge(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False,
                                              foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(pre, "_wake_all", lambda: None)
    try:
        assert pre.register(str(root))["success"]
        monkeypatch.setattr(pre, "_purge_project_secondary_indexes", lambda *_: False)
        assert not pre.unregister(str(root), purge_data=True)["success"]
        assert pre._project_row(str(root))["last_error"] == "project_cleanup_pending"
        assert not pre.unregister(str(root), purge_data=False)["success"]
        assert pre._project_row(str(root)) is not None
        monkeypatch.setattr(pre, "_purge_project_secondary_indexes", lambda *_: True)
        assert pre.unregister(str(root), purge_data=True)["success"]
        assert pre._project_row(str(root)) is None
    finally:
        pre.close()
