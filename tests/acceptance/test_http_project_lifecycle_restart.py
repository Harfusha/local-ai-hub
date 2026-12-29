"""Recover an isolated registration after its writer exits without cleanup."""

import json
import logging
import subprocess
import sys
import threading
from types import SimpleNamespace
from urllib.parse import urlencode

from local_ai_hub import client as client_module, http_server, mcp_server
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def _preprocessor(config):
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False,
                                              foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    pre.enabled = True
    return pre


def test_registration_and_config_survive_writer_exit(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root)]},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    # Only this test's child exits abruptly. All state lives in tmp_path.
    child = '''
import json, os, sys
from types import SimpleNamespace
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
config = json.loads(sys.argv[1])
pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                          SimpleNamespace(background_allowed=lambda: False,
                                          foreground_busy=lambda: False),
                          None, RepositoryTools(config))
pre.enabled = True
pre._wake_all = lambda: None
result = pre.register(sys.argv[2])
if result.get("success") is not True:
    raise RuntimeError(str(result))
os._exit(0)
'''
    subprocess.run([sys.executable, "-c", child, json.dumps(config), str(root)],
                   check=True, timeout=30)

    pre = _preprocessor(config)
    try:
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
                for result in (
                    client.get("/api/preprocess/projects?page=1&offset=0&limit=8"),
                    mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=8),
                ):
                    assert result["success"] is True
                    assert [row["root"] for row in result["projects"]] == [str(root.resolve())]
                path = "/api/project/config?" + urlencode({"root": str(root)})
                initial = client.get(path)
                payload = {"root": str(root), "confirmed": True,
                           "expected_revision": initial["config_revision"], "patch": {"model_profile": "high"}}
                saved = client.post("/api/project/config", payload)
                assert saved["success"] is True, saved
                effective = client.get(path)
                assert effective["settings"]["model_profile"] == "high"
                assert effective["config_revision"] != initial["config_revision"]
                conflict = client.post("/api/project/config", payload)
                assert conflict["error_code"] == "revision_conflict"
                # Kill only test-owned writers on either side of atomic replacement.
                crash_writer = """
import os, sys
from pathlib import Path
from local_ai_hub.project_config import patch_project_config
root, revision, phase = sys.argv[1:]
original_replace = os.replace
def replace_at_boundary(source, destination):
    if Path(destination) == Path(root) / ".local-ai.toml":
        if phase == "before":
            os._exit(73)
        original_replace(source, destination)
        os._exit(73)
    return original_replace(source, destination)
os.replace = replace_at_boundary
patch_project_config(root, expected_revision=revision, patch={"model_profile": "low"})
"""
                for phase in ("before", "after"):
                    writer = subprocess.run(
                        [sys.executable, "-c", crash_writer, str(root), effective["config_revision"], phase],
                        timeout=30,
                    )
                    assert writer.returncode == 73
                    recovered = client.get(path)
                    assert recovered["settings"]["model_profile"] == ("high" if phase == "before" else "low")
                    if phase == "before":
                        assert recovered["config_revision"] == effective["config_revision"]
                    else:
                        assert recovered["config_revision"] != effective["config_revision"]
                        effective = recovered
                # Reopen the persisted registry, then read both surfaces again.
                pre.close()
                pre = _preprocessor(config)
                app.preprocessor = pre
                assert client.get(path)["config_revision"] == effective["config_revision"]
                for result in (
                    client.get("/api/preprocess/projects?page=1&offset=0&limit=8"),
                    mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=8),
                ):
                    assert result["success"] is True
                    assert [row["root"] for row in result["projects"]] == [str(root.resolve())]
            finally:
                client.close()
                server.shutdown()
                thread.join(timeout=3)
    finally:
        pre.close()
