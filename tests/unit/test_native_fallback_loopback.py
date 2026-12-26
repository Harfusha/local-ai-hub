import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from local_ai_hub.client import HubClient


def _client(port):
    client = HubClient(auto_start=False)
    client._http_port = port
    client.base_url = f"http://127.0.0.1:{port}"
    return client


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
        finally:
            client.close()
            server.shutdown()
            worker.join(timeout=3)
        assert not worker.is_alive()
