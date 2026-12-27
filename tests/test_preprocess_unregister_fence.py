"""Unregister must not race a step publishing derived project data."""
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("cleanup", [True, False])
def test_step_recovery_cannot_clear_a_new_checkpoint(tmp_path, monkeypatch, cleanup):
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "require_project_markers": False, "fs_watcher_enabled": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
    }
    root = tmp_path / "project"
    root.mkdir()
    prep = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=str),
                               SimpleNamespace(background_allowed=lambda: False), SimpleNamespace(),
                               RepositoryTools(config))
    prep.enabled = True
    try:
        assert prep.register(str(root))["success"]
        prep._set_project(str(root), status="error", last_error="temporary", retry_after=10)
        read_row = prep._project_row

        def concurrent_cleanup(path):
            previous = read_row(path)
            with closing(prep._connect()) as con:
                if cleanup:
                    con.execute("UPDATE projects SET paused=1,status='error',last_error='project_cleanup_pending' WHERE root=?",
                                (str(root),))
                else:
                    con.execute("UPDATE projects SET inventory_request_generation=inventory_request_generation+1 WHERE root=?",
                                (str(root),))
                con.commit()
            return previous

        monkeypatch.setattr(prep, "_project_row", concurrent_cleanup)
        prep._mark_step_recovered(str(root))
        row = read_row(str(root))
        if cleanup:
            assert (row["paused"], row["status"], row["last_error"]) == (1, "error", "project_cleanup_pending")
        else:
            assert row["last_error"] == "temporary"
            assert row["inventory_request_generation"] == 1
    finally:
        prep.close()


def test_interrupted_purge_remains_fenced_until_explicit_retry(tmp_path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "idle_diagnostics_enabled": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
    }
    root = tmp_path / "project"
    root.mkdir()
    rag = SimpleNamespace(workspace_id=lambda path: path, remove_project=lambda *_a, **_kw: None)
    prep = ProjectPreprocessor(config, SimpleNamespace(), rag,
                               SimpleNamespace(background_allowed=lambda: True), SimpleNamespace(),
                               RepositoryTools(config))

    class InterruptedPurge(BaseException):
        pass

    def interrupt(*_args):
        row = prep._project_row(str(root))
        assert (row["status"], row["paused"], row["last_error"]) == ("error", 1, "project_cleanup_pending")
        raise InterruptedPurge()

    def pending():
        row = prep._project_row(str(root))
        return row["status"], row["paused"], row["last_error"]

    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        with monkeypatch.context() as scoped:
            scoped.setattr(prep, "_purge_project_secondary_indexes", interrupt)
            with pytest.raises(InterruptedPurge):
                prep.unregister(str(root), purge_data=True)
        expected = ("error", 1, "project_cleanup_pending")
        assert pending() == expected
        # Reopening exercises startup registry repair against the durable fence.
        prep.close()
        prep = ProjectPreprocessor(config, SimpleNamespace(), rag,
                                   SimpleNamespace(background_allowed=lambda: True), SimpleNamespace(),
                                   RepositoryTools(config))
        prep.enabled = True
        assert pending() == expected
        prep.resume()
        prep.resume(str(root))
        prep.pause(str(root))
        assert prep.refresh(str(root))["error_code"] == "project_cleanup_pending"
        assert prep.unregister(str(root), purge_data=False)["error_code"] == "project_cleanup_pending"
        assert pending() == expected
        assert prep.unregister(str(root), purge_data=True)["success"]
        assert prep._project_row(str(root)) is None
    finally:
        prep.close()


def test_unregister_defers_until_project_step_finishes(tmp_path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "idle_diagnostics_enabled": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
    }
    rag = SimpleNamespace(workspace_id=lambda root: root, remove_project=lambda *_args, **_kwargs: None)
    prep = ProjectPreprocessor(config, SimpleNamespace(), rag,
                               SimpleNamespace(background_allowed=lambda: True), SimpleNamespace(),
                               RepositoryTools(config))
    root = tmp_path / "project"
    root.mkdir()
    entered, finish = threading.Event(), threading.Event()
    worker = None
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        assert prep.register(str(root))["success"]
        row = dict(prep._project_row(str(root)))

        def step(_row):
            entered.set()
            assert finish.wait(5)
            return False

        monkeypatch.setattr(prep, "_step", step)
        worker = threading.Thread(target=prep._run_project_step, args=(row,))
        worker.start()
        assert entered.wait(5)
        result = prep.unregister(str(root), purge_data=True)
        assert result["error_code"] == "project_step_active"
        assert result["operation_not_started"] and result["retryable"]
        assert prep._project_row(str(root)) is not None
        root.rmdir()
        monkeypatch.setattr(prep, "_vacuum_derived_databases", lambda: None)
        cleanup = prep.cleanup_deleted_projects()
        assert not cleanup["success"]
        assert cleanup["deferred_projects"] == [str(root)]
        assert prep._project_row(str(root)) is not None
        finish.set()
        worker.join(5)
        assert not worker.is_alive()
        assert prep.unregister(str(root), purge_data=True)["success"]
        assert prep._project_row(str(root)) is None
    finally:
        finish.set()
        if worker is not None:
            worker.join(5)
        prep.close()


def test_registration_cannot_race_a_project_purge(tmp_path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "idle_diagnostics_enabled": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
    }
    entered, finish = threading.Event(), threading.Event()
    root, other = tmp_path / "project", tmp_path / "other"
    root.mkdir()
    other.mkdir()

    def remove_project(*_args, **_kwargs):
        entered.set()
        assert finish.wait(5)

    rag = SimpleNamespace(workspace_id=lambda path: path, remove_project=remove_project)
    prep = ProjectPreprocessor(config, SimpleNamespace(), rag,
                               SimpleNamespace(background_allowed=lambda: True), SimpleNamespace(),
                               RepositoryTools(config))
    result = []
    worker = None
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        worker = threading.Thread(target=lambda: result.append(prep.unregister(str(root), purge_data=True)))
        worker.start()
        assert entered.wait(5)
        refused = prep.register(str(root), force=True)
        assert refused["error_code"] == "project_registration_active"
        assert refused["operation_not_started"] and refused["retryable"]
        with monkeypatch.context() as scoped:
            scoped.setattr(prep, "_related_worktrees", lambda _root: [str(root)])
            writes = []
            scoped.setattr(prep, "_write_retry", lambda *_args, **_kwargs: writes.append(True))
            prep._register_discovered_worktrees(str(other))
            assert not writes
        assert prep.register(str(other))["success"]
        finish.set()
        worker.join(5)
        assert not worker.is_alive() and result[0]["success"]
        assert prep.register(str(root))["success"]
        assert prep._project_row(str(root)) is not None
    finally:
        finish.set()
        if worker is not None:
            worker.join(5)
        prep.close()
