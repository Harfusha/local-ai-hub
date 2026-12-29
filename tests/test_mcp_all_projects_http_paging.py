"""Verify MCP continuation metadata against a real, scoped HTTP inventory."""

import asyncio
import logging
import threading
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import client as client_module, http_server, mcp_server
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_all_projects_mcp_continuation_matches_http(tmp_path, monkeypatch):
    allowed = [tmp_path / name for name in ("alpha", "beta", "gamma")]
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": list(map(str, allowed))},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    with closing(pre), http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        pre.enabled = True
        monkeypatch.setattr(pre, "_wake_all", lambda: None)
        for root in [*allowed, tmp_path / "alpha-private"]:
            root.mkdir()
            assert pre.register(str(root))["success"]
        assert pre.pause(str(allowed[1]))["success"]
        app = SimpleNamespace(config=config, logger=logging.getLogger(__name__), preprocessor=pre)
        monkeypatch.setattr(http_server, "APP", app)
        monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": server.server_port}})
        monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kwargs: None)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with closing(client_module.HubClient(auto_start=False)) as client:
                monkeypatch.setattr(mcp_server, "CLIENT", client)
                asyncio.run(_compare_pages(client, allowed))
        finally:
            server.shutdown()
            thread.join(timeout=3)


async def _compare_pages(client, allowed):
    args = {"action": "preprocess_status", "mode": "all_projects", "limit": 1}
    revision = None
    for offset, root in enumerate(allowed):
        query = f"/api/preprocess/projects?page=1&limit=1&offset={offset}"
        if revision is not None:
            query += f"&revision={revision}"
        http = client.get(query)
        _, mcp = await mcp_server.mcp.call_tool("local_ai_repo", args)
        assert http["success"] is True, http
        assert mcp["success"] is True, mcp
        if revision is None:
            revision = http["inventory_revision"]
            assert len(revision) == 64
        next_offset = offset + 1 if offset + 1 < len(allowed) else None
        for page in (http, mcp):
            assert page["scope"] == "all_projects"
            assert page["inventory_revision"] == revision
            assert page["offset"] == offset
            assert page["next_offset"] == next_offset
            assert page["total_projects"] == page["registered_count"] == len(allowed)
            assert page["invalid_count"] == 0
            assert [row["root"] for row in page["projects"]] == [str(root)]
            assert page["status_counts"] == {page["projects"][0]["status"]: 1}
        assert mcp["status_counts"] == http["status_counts"]
        if offset == 1:
            assert mcp["projects"][0]["paused"] is http["projects"][0]["paused"] is True
        args = {**args, "offset": mcp["next_offset"], "expected_revision": mcp["inventory_revision"]}
