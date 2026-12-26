"""Exercise transport evidence on real loopback sockets without starting a Hub."""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from local_ai_hub.client import HubClient


def _client_at(port):
    client = HubClient(auto_start=False)
    client.base_url = f"http://127.0.0.1:{port}"
    client._http_port = port
    return client


def test_refused_connection_allows_independently_authorized_local_read(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("local evidence", encoding="utf-8")
    # Keep the port reserved without listening, preventing another service
    # from accepting the connection during this test.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        client = _client_at(reserved.getsockname()[1])
        try:
            result = client.post("/api/repo/search", {"root": str(tmp_path), "query": "local"}, timeout=2)
        finally:
            client.close()
    assert result["request_not_sent"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert result["outcome_unknown"] is False
    # This read is independently authorized by the test's local scope.
    assert source.read_text(encoding="utf-8") == "local evidence"


def test_lost_response_does_not_authorize_replay():
    received = []

    class DropResponse(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.close_connection = True

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), DropResponse) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = _client_at(server.server_port)
        try:
            result = client.post("/api/command", {"command": "echo test"}, timeout=2)
        finally:
            client.close()
            server.shutdown()
            thread.join(timeout=3)
    assert len(received) == 1
    assert result.get("outcome_unknown") is True
    assert result.get("request_not_sent") is not True
    assert result.get("retryable") is False
