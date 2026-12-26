from types import SimpleNamespace

import pytest

from local_ai_hub.diagnostic_compression import compress_diagnostic_text
from local_ai_hub.http_server import _http_mode_policy
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.service_code_assist import compress


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
def test_restricted_compression_uses_only_deterministic_path(tmp_path, mode):
    set_operational_mode(tmp_path, mode)
    services = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)}, "deterministic": {"compression_confidence": 0.8},
                "models": {"general": "fixture"}},
        deterministic=SimpleNamespace(compress_text=compress_diagnostic_text),
    )
    assert _http_mode_policy("POST", "/api/compress") == "gaming_read"
    result = compress(services, {"text": "ERROR disk failed\nERROR disk failed"})
    assert result["compression"]["ollama_calls"] == 0
    for payload in ({"text": "A calm day in the garden."},
                    {"text": "ERROR disk failed", "model": "fixture"}):
        rejected = compress(services, payload)
        assert rejected["error_code"] == "operational_mode_blocked"
        assert rejected["model_operation_not_started"] is True


def test_restricted_compression_over_http(tmp_path, monkeypatch):
    import json
    import logging
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server

    set_operational_mode(tmp_path, "gaming")
    services = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)}, "deterministic": {"compression_confidence": 0.8}},
        deterministic=SimpleNamespace(compress_text=compress_diagnostic_text),
    )
    services.compress = lambda payload: compress(services, payload)
    app = SimpleNamespace(config={**services.config, "security": {}, "telemetry": {"mode": "off"}},
                          services=services, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(text):
        body = json.dumps({"text": text}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/api/compress",
                                     data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    try:
        status, result = request("ERROR disk failed\nERROR disk failed")
        assert status == 200 and result["compression"]["ollama_calls"] == 0
        status, result = request("A calm day in the garden.")
        assert status == 503 and result["model_operation_not_started"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert not thread.is_alive()
