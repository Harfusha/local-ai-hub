"""Exercise registration removal, stale selections and scope on private state."""

import logging
import threading
from types import SimpleNamespace

from local_ai_hub import client as client_module, http_server, mcp_server
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices


def _preprocessor(config):
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False,
                                              foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    pre.enabled = True
    pre._wake_all = lambda: None
    return pre


def test_unregister_reregister_and_scope_survive_restart(tmp_path, monkeypatch):
    root, other = tmp_path / "repo", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root), str(other)]},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = _preprocessor(config)
    services = LocalAIServices.__new__(LocalAIServices)
    services.config, services.preprocessor = config, pre
    app = SimpleNamespace(config=config, logger=logging.getLogger(__name__), preprocessor=pre, services=services)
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

        def http_action(action, target):
            return client.post("/api/preprocess", {"action": action, "root": str(target)})

        def mcp_action(action, target):
            return mcp_server.local_ai_repo(action=action, root=str(target))

        def inventory(expected):
            http = client.get("/api/preprocess/projects?page=1&offset=0&limit=8")
            mcp = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=8)
            for result in (http, mcp):
                assert result["success"] is True, result
                assert {row["root"] for row in result["projects"]} == {str(p) for p in expected}
            return http["inventory_revision"]

        def reopen():
            nonlocal pre
            pre.close()
            pre = _preprocessor(config)
            app.preprocessor = pre
            services.preprocessor = pre

        try:
            assert http_action("register", root)["success"] is True
            assert mcp_action("preprocess", other)["success"] is True
            selected_revision = inventory([root, other])
            assert mcp_action("preprocess_unregister", root)["success"] is True
            inventory([other])
            # A stale selection must not remove the remaining project.
            for result in (http_action("unregister", root), mcp_action("preprocess_unregister", root)):
                assert result["success"] is True and result["removed"] == 0, result
            inventory([other])
            stale_http = client.get(
                f"/api/preprocess/projects?page=1&offset=0&limit=8&revision={selected_revision}"
            )
            stale_mcp = mcp_server.local_ai_repo(
                action="preprocess_status", mode="all_projects", limit=8,
                expected_revision=selected_revision,
            )
            assert stale_http["success"] is False, stale_http
            assert stale_mcp["success"] is False, stale_mcp
            reopen()
            inventory([other])
            assert http_action("register", root)["success"] is True
            inventory([root, other])

            # Selection survives in the caller, but permission is revoked.
            app.config = {**config, "security": {"allowed_roots": [str(other)]}}
            services.config = app.config
            denied_http = http_action("unregister", root)
            denied_mcp = mcp_action("preprocess_unregister", root)
            assert denied_http.get("success") is False, denied_http
            assert denied_mcp.get("success") is False, denied_mcp
            app.config = config
            services.config = config
            reopen()
            inventory([root, other])
            assert http_action("unregister", root)["success"] is True
            reopen()
            inventory([other])
            assert mcp_action("preprocess", root)["success"] is True
            reopen()
            inventory([root, other])

            # Missing checkout: only exact registered metadata may be removed.
            root.rmdir()
            allowed = {**config, "security": {"allowed_roots": [str(tmp_path)]}}
            app.config = services.config = allowed
            assert http_action("unregister", tmp_path / "never-registered")["success"] is False
            denied_purge = client.post("/api/preprocess", {
                "action": "unregister", "root": str(root), "purge_data": True,
            })
            assert denied_purge["success"] is False
            app.config = services.config = {**config, "security": {"allowed_roots": [str(other)]}}
            assert mcp_action("preprocess_unregister", root)["success"] is False
            exact = {**config, "security": {"allowed_roots": [str(root), str(other)]}}
            app.config = services.config = exact
            assert mcp_action("preprocess_unregister", root)["success"] is True
            reopen()
            inventory([other])
        finally:
            client.close()
            server.shutdown()
            thread.join(timeout=3)
            pre.close()
