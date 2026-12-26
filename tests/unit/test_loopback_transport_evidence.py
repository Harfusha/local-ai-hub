"""Exercise transport evidence against isolated loopback sockets, without a Hub."""

import socket
import socketserver
import threading

from local_ai_hub.client import HubClient


def _client_at(port):
    client = HubClient(auto_start=False)
    client.base_url = f"http://127.0.0.1:{port}"
    client._http_host = "127.0.0.1"
    client._http_port = port
    return client


def test_refused_connection_proves_request_was_not_sent():
    # Keep the port reserved without listening so no other process can acquire it.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        client = _client_at(reserved.getsockname()[1])
        try:
            result = client.post("/api/command", {"command": "echo safe"}, timeout=2)
            assert result["request_not_sent"] is True
            assert result["outcome_unknown"] is False
            assert result["terminal"] is True
            assert result["retryable"] is False
        finally:
            client.close()


def test_connection_lost_after_dispatch_preserves_unknown_outcome():
    received = []

    class DropResponse(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(2)
            request_line = self.rfile.readline()
            headers = {}
            while line := self.rfile.readline():
                if line == b"\r\n":
                    break
                key, value = line.split(b":", 1)
                headers[key.lower()] = value.strip()
            body = self.rfile.read(int(headers.get(b"content-length", b"0")))
            received.append((request_line, body))
            # Closing without a response leaves the client unable to know the outcome.

    with socketserver.TCPServer(("127.0.0.1", 0), DropResponse) as server:
        worker = threading.Thread(target=server.handle_request, daemon=True)
        worker.start()
        client = _client_at(server.server_address[1])
        try:
            result = client.post("/api/command", {"command": "echo safe"}, timeout=2)
            assert result["outcome_unknown"] is True
            assert result.get("request_not_sent") is not True
            assert result["retryable"] is False
        finally:
            client.close()
            worker.join(timeout=3)
        assert not worker.is_alive()
    assert len(received) == 1
    assert received[0][0].startswith(b"POST /api/command ")
    assert b"echo safe" in received[0][1]
