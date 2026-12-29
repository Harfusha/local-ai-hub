"""Exercise preprocessing mutations through MCP and the desktop bridge."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


def test_mcp_registration_and_desktop_pause_match_http_and_mcp_state(
    running_http_hub, tmp_path, monkeypatch
):
    from local_ai_hub import client as client_module, mcp_server

    base_url, app = running_http_hub
    root = tmp_path / "isolated-project"
    root.mkdir()
    (root / "main.py").write_text("value = 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "pre-state")},
        "preprocessing": {
            "enabled": False,
            "fs_watcher_enabled": False,
            "require_project_markers": False,
            "reject_temp_projects": False,
        },
    }
    pre = ProjectPreprocessor(
        config,
        None,
        SimpleNamespace(workspace_id=str),
        SimpleNamespace(background_allowed=lambda: False),
        None,
        RepositoryTools(config),
    )
    pre.enabled = True
    monkeypatch.setattr(app, "preprocessor", pre)
    monkeypatch.setattr(app.services, "preprocessor", pre)

    port = urlsplit(base_url).port
    monkeypatch.setattr(
        client_module,
        "load_config",
        lambda *args, **kwargs: {"server": {"port": port}},
    )
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    client_config = tmp_path / "desktop-bridge.toml"
    client_config.write_text(
        "[local_ai_hub]\nconfig_schema_version=1\n[server]\n"
        f"port={port}\nstate_dir={json.dumps(str(tmp_path / 'desktop-state'))}\n"
        "[security]\nallowed_roots=["
        f"{json.dumps(str(tmp_path))}]\n",
        encoding="utf-8",
    )
    desktop_bridge = Path(__file__).resolve().parents[2] / "tools/desktop.py"

    def desktop_request(op, args):
        completed = subprocess.run(
            [sys.executable, "-B", str(desktop_bridge), "--bridge", "--config", str(client_config)],
            input=json.dumps({"op": op, "args": args}),
            capture_output=True,
            text=True,
            timeout=40,
            check=True,
        )
        envelope = json.loads(completed.stdout)
        assert envelope["ok"] is True, envelope
        return envelope["result"]

    def http_project():
        with urlopen(
            base_url + "/api/preprocess/status?" + urlencode({"root": str(root)}),
            timeout=15,
        ) as response:
            result = json.load(response)
        assert result["success"] is True, result
        return next(row for row in result["projects"] if row["root"] == str(root))

    def mcp_project():
        result = mcp_server.local_ai_repo(
            action="preprocess_status", mode="all_projects", limit=20
        )
        assert result["success"] is True, result
        return next(row for row in result["projects"] if row["root"] == str(root))

    try:
        registered = mcp_server.local_ai_repo(action="preprocess", root=str(root))
        assert registered["success"] is True, registered
        assert http_project()["root"] == mcp_project()["root"] == str(root)

        changed = desktop_request(
            "project", {"action": "pause", "confirmed": True, "root": str(root)}
        )
        assert changed["success"] is True, changed
        http_row = http_project()
        mcp_row = mcp_project()
        desktop_rows = desktop_request("read", {"view": "Projects"})["projects"]
        desktop_row = next(row for row in desktop_rows if row["root"] == str(root))
        projected = [http_row, mcp_row, desktop_row]
        assert all(row["paused"] is True for row in projected), projected
        assert len({(row["root"], row["status"], row["phase"], row["paused"]) for row in projected}) == 1
        resumed = mcp_server.local_ai_repo(action="preprocess_resume", root=str(root))
        assert resumed["success"] is True, resumed
        http_row = http_project()
        mcp_row = mcp_project()
        desktop_rows = desktop_request("read", {"view": "Projects"})["projects"]
        desktop_row = next(row for row in desktop_rows if row["root"] == str(root))
        projected = [http_row, mcp_row, desktop_row]
        assert all(row["paused"] is False for row in projected), projected
        assert len({(row["root"], row["status"], row["phase"], row["paused"]) for row in projected}) == 1

        before_refresh_generation = pre._project_row(str(root))["inventory_request_generation"]
        refreshed = desktop_request("project", {"action": "refresh", "confirmed": True, "root": str(root)})
        assert refreshed["success"] is True, refreshed
        after_refresh_generation = pre._project_row(str(root))["inventory_request_generation"]
        assert after_refresh_generation > before_refresh_generation
        http_row = http_project()
        mcp_row = mcp_project()
        desktop_rows = desktop_request("read", {"view": "Projects"})["projects"]
        desktop_row = next(row for row in desktop_rows if row["root"] == str(root))
        projected = [http_row, mcp_row, desktop_row]
        assert all(row["paused"] is False for row in projected), projected
        assert len({(row["root"], row["status"], row["phase"], row["paused"]) for row in projected}) == 1

        # cancel is explicitly implemented as pause: it stops scheduling and preserves the request generation.
        before_cancel_generation = pre._project_row(str(root))["inventory_request_generation"]
        cancelled = mcp_server.local_ai_repo(action="preprocess_cancel", root=str(root))
        assert cancelled["success"] is True, cancelled
        cancelled_row = next(row for row in cancelled["projects"] if row["root"] == str(root))
        assert cancelled_row["paused"] is True and cancelled_row["status"] == "paused", cancelled_row
        cancelled_store_row = pre._project_row(str(root))
        assert cancelled_store_row["paused"] == 1 and cancelled_store_row["status"] == "paused"
        assert cancelled_store_row["inventory_request_generation"] == before_cancel_generation
        http_row = http_project()
        mcp_row = mcp_project()
        desktop_rows = desktop_request("read", {"view": "Projects"})["projects"]
        desktop_row = next(row for row in desktop_rows if row["root"] == str(root))
        projected = [http_row, mcp_row, desktop_row]
        assert all(row["paused"] is True for row in projected), projected
        assert len({(row["root"], row["status"], row["phase"], row["paused"]) for row in projected}) == 1
    finally:
        client.close()
        pre.close()
