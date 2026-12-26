import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.mcp_server import _classify_mcp_operation
from local_ai_hub.operational_mode import set_operational_mode


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
def test_restricted_preprocess_status_over_http(tmp_path, monkeypatch, mode):
    set_operational_mode(tmp_path, mode)
    calls = []

    def status(root=None):
        calls.append(("get", root))
        return {"success": True, "projects": []}

    def preprocess(payload):
        calls.append(("post", payload))
        return {"success": True, "projects": []}

    app = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)}, "security": {}, "telemetry": {"mode": "off"}},
        preprocessor=SimpleNamespace(status=status), services=SimpleNamespace(preprocess=preprocess),
        logger=logging.getLogger(__name__),
    )
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        query = urllib.parse.urlencode({"root": str(tmp_path)})
        with urllib.request.urlopen(base + "/api/preprocess/status?" + query, timeout=5) as response:
            assert json.load(response)["success"]
        def post(payload):
            return urllib.request.urlopen(urllib.request.Request(
                base + "/api/preprocess", data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            ), timeout=5)

        with post({"action": "status", "root": str(tmp_path)}) as response:
            assert json.load(response)["success"]
        for payload in ({"action": "resume", "root": str(tmp_path)},
                        {"action": "status", "root": str(tmp_path), "include_vector_coverage": True}):
            with pytest.raises(urllib.error.HTTPError) as error:
                post(payload)
            assert error.value.code == 423
            error.value.close()
        assert [kind for kind, _ in calls] == ["get", "post"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert not thread.is_alive()


@pytest.mark.parametrize("mode,heavy", [(None, False), ("adaptive", False),
                                        ("all_projects", False), ("vector_coverage", True)])
def test_preprocess_status_mcp_classification(mode, heavy):
    assert _classify_mcp_operation("local_ai_repo", {
        "action": "preprocess_status", "mode": mode,
    }) == ("preprocess_status", heavy)


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
def test_registered_project_status_mcp_http_in_restricted_modes(tmp_path, monkeypatch, mode):
    from local_ai_hub import client as client_module, mcp_server
    from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.rag import RAGStore
    from local_ai_hub.repo_tools import RepositoryTools
    from local_ai_hub.service_review import ServiceReviewMixin

    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    config = {"server": {"state_dir": str(state), "auto_start_ollama": False},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}}
    rag = RAGStore(config)
    prep = ProjectPreprocessor(config, None, rag,
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(config))
    server = thread = client = None
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        set_operational_mode(state, mode)
        services = ServiceReviewMixin()
        services.config, services.preprocessor = config, prep
        app = SimpleNamespace(config={**config, "security": {}, "telemetry": {"mode": "off"}},
                              services=services, preprocessor=prep, logger=logging.getLogger(__name__))
        monkeypatch.setattr(http_server, "APP", app)
        server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        server.daemon_threads = True
        monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": server.server_address[1]}})
        client = client_module.HubClient(auto_start=False)
        monkeypatch.setattr(mcp_server, "CLIENT", _MCPHubClientAdapter(client))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        token = mcp_server._CURRENT_OPERATIONAL_CONTEXT.set(("preprocess_status", False))
        try:
            scoped = mcp_server.local_ai_repo(action="preprocess_status", root=str(root))
            inventory = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1)
            assert scoped["projects"][0]["root"] == str(root.resolve())
            assert inventory["scope"] == "all_projects"
            assert inventory["projects"][0]["root"] == str(root.resolve())
        finally:
            mcp_server._CURRENT_OPERATIONAL_CONTEXT.reset(token)
    finally:
        if client is not None:
            client.close()
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)
        prep.close()
