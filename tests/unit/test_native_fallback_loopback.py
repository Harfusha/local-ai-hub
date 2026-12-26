import socket
import threading
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from local_ai_hub.client import HubClient


def _client(port):
    client = HubClient(auto_start=False)
    client._http_port = port
    client.base_url = f"http://127.0.0.1:{port}"
    return client


def test_cancelled_request_never_authorizes_native_fallback(monkeypatch):
    client = _client(1)
    cancelled = threading.Event()
    cancelled.set()
    monkeypatch.setattr(client, "_open", lambda *_a, **_kw: pytest.fail("cancelled request was sent"))
    try:
        for result in (client.get("/api/repo/state?root=fixture", cancel_event=cancelled),
                       client.post("/api/command", {"command": "echo fixture"}, cancel_event=cancelled),
                       HubClient._cancelled_response("sent", request_not_sent=False)):
            assert result["cancelled"] and result["terminal"] is False
            assert result["retryable"] is False
        assert not result.get("request_not_sent") and result["outcome_unknown"]
    finally:
        client.close()


def test_refused_connection_proves_request_not_sent():
    # Keep the port reserved without listening so no other process can take it.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        client = _client(reserved.getsockname()[1])
        try:
            result = client.post("/api/repo/search", {"query": "fixture"}, timeout=2)
            assert result["request_not_sent"] is True
            assert result["terminal"] is True and result["retryable"] is False
            assert not result.get("outcome_unknown")
        finally:
            client.close()


def test_refused_read_allows_separately_authorized_native_fallback():
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        client = _client(reserved.getsockname()[1])
        try:
            result = client.get("/api/repo/state?root=fixture", timeout=2)
            assert result["request_not_sent"] is True
            assert result["terminal"] is True and result["retryable"] is False
            assert result.get("outcome_unknown") is not True
        finally:
            client.close()


def test_disconnect_after_accept_keeps_outcome_unknown():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.close_connection = True

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        client = _client(server.server_address[1])
        try:
            result = client.post("/api/command", {"command": "echo fixture"}, timeout=2)
            assert len(received) == 1
            assert result["outcome_unknown"] is True
            assert result.get("request_not_sent") is not True
            assert result["retryable"] is False
            assert result["terminal"] is False
        finally:
            client.close()
            server.shutdown()
            worker.join(timeout=3)
        assert not worker.is_alive()


@pytest.mark.parametrize("receipt,authorized", [
    ({"success": False, "error": "failed"}, False),
    ({"success": False, "error": "failed", "terminal": True}, False),
    ({"success": False, "error": "failed", "retryable": False}, False),
    ({"success": False, "error": "failed", "terminal": True, "retryable": False}, True),
])
def test_http_error_cannot_invent_native_fallback_authorization(receipt, authorized):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps(receipt).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        client = _client(server.server_address[1])
        try:
            result = client.post("/api/command", {"command": "echo fixture"}, timeout=2)
            permitted = (result.get("terminal") is True and result.get("retryable") is False
                         and not result.get("outcome_unknown"))
            assert permitted is authorized
            assert len(received) == 1
        finally:
            client.close()
            server.shutdown()
            worker.join(timeout=3)
        assert not worker.is_alive()
