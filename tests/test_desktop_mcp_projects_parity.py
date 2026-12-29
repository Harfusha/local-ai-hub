"""Compare project inventory consumers against one isolated HTTP service."""

import logging
import threading
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import client as client_module, http_server, mcp_server
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tools.desktop import HubControl


def test_desktop_http_and_mcp_share_authorized_inventory(tmp_path, monkeypatch):
    roots = [tmp_path / name for name in ("alpha", "beta", "private")]
    for root in roots:
        root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root) for root in roots[:2]]},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    try:
        for root in roots:
            assert pre.register(str(root))["success"]
        app = SimpleNamespace(config=config, logger=logging.getLogger(__name__), preprocessor=pre)
        monkeypatch.setattr(http_server, "APP", app)
        with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
            server.daemon_threads = True
            monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
                "server": {"port": server.server_address[1]}
            })
            client = client_module.HubClient(auto_start=False)
            monkeypatch.setattr(client, "post", lambda *a, **k: {"success": True})  # telemetry only
            monkeypatch.setattr(mcp_server, "CLIENT", client)
            control = HubControl()
            monkeypatch.setattr(control, "_client", lambda: client)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                first = client.get("/api/preprocess/projects?page=1&offset=0&limit=1")
                assert first["next_offset"] == 1
                revision = first["inventory_revision"]
                second = client.get(f"/api/preprocess/projects?page=1&offset=1&limit=1&revision={revision}")
                assert second["next_offset"] is None
                mcp_first = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1)
                mcp_second = mcp_server.local_ai_repo(
                    action="preprocess_status", mode="all_projects", limit=1,
                    offset=1, expected_revision=mcp_first["inventory_revision"],
                )
                # Keep the HTTP page small so the desktop must follow the same
                # revision across requests, as the MCP caller does above.
                from tools import desktop_project_pages as desktop_pages_module
                from urllib.parse import parse_qs, urlsplit

                monkeypatch.setattr(desktop_pages_module, "PROJECT_PAGE_SIZE", 1)
                original_get = client.get
                desktop_pages = []

                def record_pages(path, *args, **kwargs):
                    if path.startswith("/api/preprocess/projects?"):
                        desktop_pages.append(parse_qs(urlsplit(path).query))
                    return original_get(path, *args, **kwargs)

                monkeypatch.setattr(client, "get", record_pages)
                desktop = control.read("Projects")
                assert [query["offset"] for query in desktop_pages] == [["0"], ["1"]]
                assert "revision" not in desktop_pages[0]
                assert desktop_pages[1]["revision"] == [revision]
                expected = [str(root) for root in roots[:2]]
                for rows in (
                    first["projects"] + second["projects"],
                    mcp_first["projects"] + mcp_second["projects"],
                    desktop["projects"],
                ):
                    assert [row["root"] for row in rows] == expected
                assert desktop["inventory_revision"] == revision == mcp_first["inventory_revision"]
                assert desktop["total_projects"] == 2

                # Corrupt only the private registration in this temporary database.
                with closing(pre._connect()) as con:
                    con.execute("UPDATE projects SET registered_at=? WHERE root=?", ("invalid", str(roots[2])))
                    con.commit()
                scoped = client.get("/api/preprocess/projects?page=1&offset=0&limit=100")
                assert scoped["registered_count"] == 2 and scoped["invalid_count"] == 0
                app.config = {key: value for key, value in config.items() if key != "security"}
                unrestricted = client.get("/api/preprocess/projects?page=1&offset=0&limit=100")
                mcp_all = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1)
                desktop_all = control.read("Projects")
                for result in (unrestricted, mcp_all, desktop_all):
                    assert result["total_projects"] == 2
                    assert (result["registered_count"], result["invalid_count"]) == (3, 1)
            finally:
                client.close()
                server.shutdown()
                thread.join(timeout=3)
    finally:
        pre.close()



def test_missing_project_root_waits_and_reindexes_through_http_and_mcp(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root)]},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False,
                                               foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(pre, "_wake_all", lambda: None)
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: False)
    try:
        assert pre.register(str(root))["success"] is True
        registered_root = str(root.resolve())
        root.rmdir()
        with pre._db_maintenance_lock:
            missing = pre._cleanup_deleted_projects_locked(prune_missing=False)
        assert missing["success"] is True
        assert missing["pruned_count"] == 0
        stored = pre._project_row(registered_root)
        assert stored["status"] == "waiting"
        assert stored["last_error"] == "project_root_missing"
        assert stored["paused"] == 0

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
                http_missing = client.get("/api/preprocess/projects?page=1&offset=0&limit=10")
                mcp_missing = mcp_server.local_ai_repo(
                    action="preprocess_status", mode="all_projects", limit=10,
                )
                assert http_missing["success"] is True and mcp_missing["success"] is True
                observed = [
                    (name, [(item.get("root"), item.get("status"))
                            for item in result.get("projects", [])])
                    for name, result in (("http", http_missing), ("mcp", mcp_missing))
                ]
                assert all(any(root_value == registered_root for root_value, _ in rows)
                           for _, rows in observed), observed
                for result in (http_missing, mcp_missing):
                    row = next(item for item in result["projects"] if item["root"] == registered_root)
                    assert row["status"] == "missing"
                    assert row["root_available"] is False
                    assert row["error_code"] == "project_root_missing"
                    assert row["paused"] is False

                root.mkdir()
                with closing(pre._connect()) as con:
                    con.execute(
                        "UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?",
                        (registered_root,),
                    )
                    con.commit()
                with pre._db_maintenance_lock:
                    recovered = pre._cleanup_deleted_projects_locked(prune_missing=False)
                assert recovered["success"] is True and recovered["pruned_count"] == 0
                stored = pre._project_row(registered_root)
                assert stored["status"] == "queued"
                assert stored["phase"] == "inventory"
                assert stored["force_refresh"] == 1
                assert stored["last_error"] is None

                http_recovered = client.get("/api/preprocess/projects?page=1&offset=0&limit=10")
                mcp_recovered = mcp_server.local_ai_repo(
                    action="preprocess_status", mode="all_projects", limit=10,
                )
                for result in (http_recovered, mcp_recovered):
                    assert result["success"] is True
                    row = next(item for item in result["projects"] if item["root"] == registered_root)
                    assert row["status"] == "queued"
                    assert row["phase"] == "inventory"
                    assert row.get("error_code") is None
            finally:
                client.close()
                server.shutdown()
                thread.join(timeout=3)
    finally:
        pre.close()
