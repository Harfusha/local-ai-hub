import json
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


def test_desktop_bridge_reads_registered_projects_over_http(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    config = {
        "server": {"state_dir": str(tmp_path / "pre-state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(app, "preprocessor", pre)
    monkeypatch.setattr(app.services, "preprocessor", pre)
    client_config = tmp_path / "bridge.toml"
    client_config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        f'port={urlsplit(base_url).port}\nstate_dir={json.dumps(str(tmp_path / "client-state"))}\n'
        '[security]\nallowed_roots=[' + json.dumps(str(tmp_path)) + ']\n',
        encoding="utf-8",
    )
    try:
        roots = [tmp_path / "project-one", tmp_path / "project-two"]
        for root in roots:
            root.mkdir()
            assert pre.register(str(root))["success"]
        bridge = Path(__file__).resolve().parents[2] / "tools/desktop.py"
        result = subprocess.run(
            [sys.executable, "-B", str(bridge), "--bridge", "--config", str(client_config)],
            input=json.dumps({"op": "read", "args": {"view": "Projects"}}),
            capture_output=True, text=True, timeout=40, check=True,
        )
        envelope = json.loads(result.stdout)
        assert envelope["ok"] is True, envelope
        inventory = envelope["result"]
        assert inventory["success"] is True
        assert inventory.get("snapshot_stale") is not True
        assert inventory["total_projects"] == 2
        assert {row["root"] for row in inventory["projects"]} == {str(root) for root in roots}

        # Reserve a port without a listener. Windows may time out on connect,
        # in which case the TCP listener table must independently confirm absence.
        with socket.socket() as absent:
            absent.bind(("127.0.0.1", 0))
            offline_config = tmp_path / "offline.toml"
            offline_config.write_text(
                '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
                f'port={absent.getsockname()[1]}\nstate_dir={json.dumps(str(tmp_path / "pre-state"))}\n'
                '[security]\nallowed_roots=[' + json.dumps(str(tmp_path)) + ']\n',
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, "-B", str(bridge), "--bridge", "--config", str(offline_config)],
                input=json.dumps({"op": "read", "args": {"view": "Projects"}}),
                capture_output=True, text=True, timeout=40, check=True,
            )
        envelope = json.loads(result.stdout)
        assert envelope["ok"] is True, envelope
        offline = envelope["result"]
        assert offline["snapshot_stale"] is True
        assert offline["desktop_read_source"] == "local_registry_hub_unavailable"
        assert {row["root"] for row in offline["projects"]} == {str(root) for root in roots}
        assert all(row["phase"] == "unknown" for row in offline["projects"])
    finally:
        pre.close()
