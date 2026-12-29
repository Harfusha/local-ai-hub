"""Security regression coverage for unavailable project registrations."""

import logging
import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import client as client_module, http_server, mcp_server, preprocess_project_page
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub import repository_scope


def _preprocessor(tmp_path, root):
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root)]},
        "preprocessing": {
            "enabled": False,
            "fs_watcher_enabled": False,
            "require_project_markers": False,
            "reject_temp_projects": False,
        },
    }
    pre = ProjectPreprocessor(
        config, None, SimpleNamespace(workspace_id=str),
        SimpleNamespace(background_allowed=lambda: False), None,
        RepositoryTools(config),
    )
    pre.enabled = True
    pre._wake_all = lambda: None
    pre._background_work_allowed = lambda: False
    return config, pre


@contextmanager
def _status_surfaces(monkeypatch, config, pre):
    app = SimpleNamespace(config=config, logger=logging.getLogger(__name__), preprocessor=pre)
    monkeypatch.setattr(http_server, "APP", app)
    with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        server.daemon_threads = True
        monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
            "server": {"port": server.server_address[1]}
        })
        client = client_module.HubClient(auto_start=False)
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield app, client
        finally:
            client.close()
            server.shutdown()
            thread.join(timeout=3)


def _mark_root_missing(pre, root):
    registered_root = str(root.resolve())
    assert pre.register(registered_root)["success"] is True
    root.rmdir()
    with pre._db_maintenance_lock:
        result = pre._cleanup_deleted_projects_locked(prune_missing=False)
    assert result["success"] is True and result["pruned_count"] == 0
    stored = pre._project_row(registered_root)
    assert stored["status"] == "waiting"
    assert stored["last_error"] == "project_root_missing"
    assert stored["paused"] == 0
    return registered_root


def _project_rows(client):
    http = client.get("/api/preprocess/projects?page=1&offset=0&limit=10")
    mcp = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=10)
    assert http["success"] is True
    assert mcp["success"] is True
    return http, mcp


def test_missing_registered_root_outside_allowlist_is_hidden_from_http_and_mcp(tmp_path, monkeypatch):
    root = tmp_path / "registered"
    root.mkdir()
    other_allowed = tmp_path / "other-allowed"
    other_allowed.mkdir()
    config, pre = _preprocessor(tmp_path, root)
    try:
        registered_root = _mark_root_missing(pre, root)
        config["security"]["allowed_roots"] = [str(other_allowed)]
        with _status_surfaces(monkeypatch, config, pre) as (_, client):
            http, mcp = _project_rows(client)
            for result in (http, mcp):
                assert all(item.get("root") != registered_root for item in result["projects"])
                assert result["total_projects"] == 0
    finally:
        pre.close()


def test_missing_registered_root_replaced_by_symlink_is_hidden_from_http_and_mcp(tmp_path, monkeypatch):
    root = tmp_path / "registered"
    root.mkdir()
    outside_target = tmp_path / "outside-target"
    outside_target.mkdir()
    config, pre = _preprocessor(tmp_path, root)
    try:
        registered_root = _mark_root_missing(pre, root)
        try:
            root.symlink_to(outside_target, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            pytest.skip(f"Host cannot create a directory symlink/junction: {type(exc).__name__}")
        with _status_surfaces(monkeypatch, config, pre) as (_, client):
            http, mcp = _project_rows(client)
            for result in (http, mcp):
                assert all(item.get("root") != registered_root for item in result["projects"])
                assert result["total_projects"] == 0
    finally:
        pre.close()


def test_missing_registered_root_reported_as_existing_link_is_hidden_from_http_and_mcp(
    tmp_path, monkeypatch,
):
    root = tmp_path / "registered"
    root.mkdir()
    config, pre = _preprocessor(tmp_path, root)
    try:
        registered_root = _mark_root_missing(pre, root)
        real_lexists = preprocess_project_page.os.path.lexists

        def link_aware_lexists(path):
            if str(path) == registered_root:
                return True
            return real_lexists(path)

        # Model the filesystem predicate for a dangling symlink/junction.
        # Unlike exists(), lexists() must report dangling links as present.
        monkeypatch.setattr(preprocess_project_page.os.path, "lexists", link_aware_lexists)
        with _status_surfaces(monkeypatch, config, pre) as (_, client):
            http, mcp = _project_rows(client)
            for result in (http, mcp):
                assert all(item.get("root") != registered_root for item in result["projects"])
                assert result["total_projects"] == 0
    finally:
        pre.close()


def test_synthetic_windows_junction_is_hidden_from_http_and_mcp(tmp_path, monkeypatch):
    root = tmp_path / "registered"
    root.mkdir()
    config, pre = _preprocessor(tmp_path, root)
    try:
        registered_root = _mark_root_missing(pre, root)
        real_lstat = Path.lstat

        def reparse_lstat(path):
            if os.path.normcase(str(path)) == os.path.normcase(registered_root):
                return SimpleNamespace(
                    st_mode=stat.S_IFDIR,
                    st_file_attributes=0x0400,
                    st_reparse_tag=0xA0000003,
                )
            return real_lstat(path)

        # Exercise the production Windows reparse-point fallback on any host.
        synthetic_windows_os = SimpleNamespace(**{**vars(os), "name": "nt"})
        monkeypatch.setattr(repository_scope, "os", synthetic_windows_os)
        monkeypatch.setattr(Path, "is_junction", lambda self: False, raising=False)
        monkeypatch.setattr(Path, "lstat", reparse_lstat)
        real_lexists = preprocess_project_page.os.path.lexists

        def link_aware_lexists(path):
            if str(path) == registered_root:
                return True
            return real_lexists(path)

        monkeypatch.setattr(preprocess_project_page.os.path, "lexists", link_aware_lexists)
        assert repository_scope._is_redirecting_link(Path(registered_root)) is True
        with _status_surfaces(monkeypatch, config, pre) as (_, client):
            http, mcp = _project_rows(client)
            for result in (http, mcp):
                assert all(item.get("root") != registered_root for item in result["projects"])
                assert result["total_projects"] == 0
    finally:
        pre.close()
