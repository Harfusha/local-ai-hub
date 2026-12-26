from unittest.mock import Mock

import pytest

from local_ai_hub.http_server import _http_mode_policy
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.token_router import LosslessTokenRouter


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
@pytest.mark.parametrize("action", ["route", "compress"])
def test_restricted_mcp_allows_deterministic_task_dispatch(tmp_path, monkeypatch, mode, action):
    from local_ai_hub import mcp_server, mcp_tools_task

    snapshot = set_operational_mode(tmp_path, mode)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_args, **_kwargs: snapshot)
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda path, payload, **_kwargs:
                        calls.append((path, payload)) or {"success": True, "text": "evidence"})
    assert mcp_server._classify_mcp_operation("local_ai_task", {"action": action}) == (action, False)
    inputs = {"task": "needle", "context": "source needle"} if action == "route" else {"text": "source needle"}
    result = mcp_tools_task.local_ai_task(action=action, **inputs)
    assert result["success"] is True
    assert calls and calls[0][0] == f"/api/{action}"


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
def test_restricted_route_preserves_lexical_evidence_without_model(tmp_path, mode):
    set_operational_mode(tmp_path, mode)
    services = Mock()
    services._generate.side_effect = AssertionError("model must not run")
    router = LosslessTokenRouter({
        "server": {"state_dir": str(tmp_path)}, "models": {"fast_code": "fixture"},
    }, services)
    assert _http_mode_policy("POST", "/api/route") == "gaming_read"
    result = router.route_text("unrelated line\n" * 200 + "unique needle error\n",
                               "unique needle", force_local=True)
    assert result["success"] and "unique needle error" in result["context"]
    assert result["local_selector_used"] is False
    assert result["selector_unavailable"] == "operational_mode_blocked"
    services._generate.assert_not_called()


def test_restricted_route_over_http(tmp_path, monkeypatch):
    import json
    import logging
    import threading
    import urllib.request
    from types import SimpleNamespace

    from local_ai_hub import http_server
    from local_ai_hub.service_context import ServiceContextMixin

    set_operational_mode(tmp_path, "gaming")
    config = {"server": {"state_dir": str(tmp_path)}, "models": {"fast_code": "fixture"}}
    services = ServiceContextMixin()
    services._generate = Mock(side_effect=AssertionError("model must not run"))
    services.token_router = LosslessTokenRouter(config, services)
    app = SimpleNamespace(config={**config, "security": {}, "telemetry": {"mode": "off"}},
                          services=services, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps({"text": "ordinary line\nunique needle error", "query": "unique needle"}).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/api/route",
                                         data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.load(response)
        assert result["success"] and "unique needle error" in result["context"]
        services._generate.assert_not_called()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert not thread.is_alive()
