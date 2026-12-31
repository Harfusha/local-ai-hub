"""Loopback-only MCP verifier tests with an isolated, model-free listener."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools import verify_agent_handshake as verifier


@pytest.mark.parametrize("case", [
    "valid", "missing", "extra", "duplicate", "pagination", "bad_id", "wrong_server",
    "redirect", "no_session", "close_failed",
])
def test_shared_http_probe_requires_exact_catalog_and_session_cleanup(tmp_path, monkeypatch, case):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data=None, session=None):
            self.send_response(status)
            if session:
                self.send_header("Mcp-Session-Id", session)
            self.end_headers()
            if data is not None:
                self.wfile.write(json.dumps(data).encode())

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = request["method"]
            calls.append((self.path, method, self.headers.get("Mcp-Session-Id")))
            if method == "initialize":
                name = "other" if case == "wrong_server" else "Local AI Hub (compact)"
                self.reply(302 if case == "redirect" else 200, {
                    "jsonrpc": "2.0", "id": 1, "result": {
                        "serverInfo": {"name": name}, "protocolVersion": "2025-03-26",
                    },
                }, None if case == "no_session" else "owned")
            elif method == "notifications/initialized":
                self.reply(202)
            elif method == "tools/list":
                names = ["local_ai_status", "local_ai_recipe_candidates"]
                if case == "missing":
                    names.pop()
                if case == "extra":
                    names.append("unexpected-private-name")
                if case == "duplicate":
                    names.append(names[0])
                listing = {"tools": [{"name": name} for name in names]}
                if case == "pagination":
                    listing["nextCursor"] = "page2"
                self.reply(200, {"jsonrpc": "2.0", "id": 1 if case == "bad_id" else 2, "result": listing})
            else:
                self.reply(404)

        def do_DELETE(self):
            calls.append((self.path, "DELETE", self.headers.get("Mcp-Session-Id")))
            self.reply(500 if case == "close_failed" else 200)

    from local_ai_hub.features import FeatureSet
    from types import SimpleNamespace

    monkeypatch.setattr(FeatureSet, "from_config", lambda cfg: SimpleNamespace(
        enabled_tools=["local_ai_status", "local_ai_recipe_candidates"]))
    config = tmp_path / "hub.toml"
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        config.write_text("[local_ai_hub]\nconfig_schema_version=1\n"
                          f"[mcp_http]\nenabled=true\nport={server.server_port}\n", encoding="utf-8")
        worker = threading.Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            ok, detail = verifier.probe_mcp_http()
        finally:
            server.shutdown()
            worker.join()
    assert ok == (case == "valid"), detail
    assert "unexpected-private-name" not in detail
    if case == "missing":
        assert "local_ai_recipe_candidates" in detail
    expected = [("/mcp", "initialize", None)]
    if case not in {"redirect", "no_session", "wrong_server"}:
        expected.extend([("/mcp", "notifications/initialized", "owned"), ("/mcp", "tools/list", "owned")])
    if case not in {"redirect", "no_session"}:
        expected.append(("/mcp", "DELETE", "owned"))
    assert calls == expected


def test_shared_http_probe_opt_in_and_exit_status(tmp_path, monkeypatch):
    monkeypatch.setattr(verifier.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(verifier, "probe_mcp_stdio", lambda *args: pytest.fail("unexpected stdio"))
    calls = []
    monkeypatch.setattr(verifier, "probe_mcp_http", lambda: (calls.append(1) or False, "mismatch"))
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])
    assert verifier.main() == 0 and not calls
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py", "--probe-mcp-http"])
    assert verifier.main() == 1 and calls == [1]
