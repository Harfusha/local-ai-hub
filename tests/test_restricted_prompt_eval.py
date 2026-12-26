import json
import logging
import threading
import urllib.request
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.service_eval import prompt_eval


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
def test_prompt_eval_over_http_in_restricted_modes(tmp_path, monkeypatch, mode):
    set_operational_mode(tmp_path, mode)
    services = SimpleNamespace()
    services.prompt_eval = lambda payload: prompt_eval(services, payload)
    app = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)}, "security": {}, "telemetry": {"mode": "off"}},
        services=services, logger=logging.getLogger(__name__),
    )
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps({"template": "Hello {name}", "variables": {"name": "Ada"}}).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/task/prompt_eval",
            data=body, headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.load(response)
        assert result["success"] is True
        assert result["rendered_prompt"] == "Hello Ada"
        assert result["token_estimate"] > 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert not thread.is_alive()
