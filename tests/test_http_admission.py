from __future__ import annotations

from pathlib import Path

import pytest

from local_ai_hub.http_server import Handler, LocalAIHTTPServer


def test_handler_advertises_single_request_connection_lifetime():
    import http.client
    import threading

    class FixtureHandler(Handler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(b"ok")

    server = LocalAIHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(*server.server_address, timeout=3)
    try:
        for _ in range(2):
            connection.request("GET", "/")
            response = connection.getresponse()
            assert response.getheader("Connection") == "close"
            assert response.read() == b"ok"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


class _RejectSocket:
    def __init__(self):
        self.payload = bytearray()
        self.closed = False
        self.timeout = None

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def sendall(self, data: bytes) -> None:
        self.payload.extend(data)

    def shutdown(self, _how: int) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class _Telemetry:
    def __init__(self):
        self.events: list[dict] = []

    def record_http(self, **event):
        self.events.append(event)


def test_admission_rejection_has_retry_metadata_without_telemetry_work(monkeypatch):
    import local_ai_hub.http_server as http_server

    telemetry = _Telemetry()
    monkeypatch.setattr(http_server, "APP", type("App", (), {"telemetry": telemetry})())
    server = LocalAIHTTPServer(("127.0.0.1", 0), Handler, max_handlers=4, overload_wait_seconds=0)
    try:
        for _ in range(4):
            assert server._handler_slots.acquire(blocking=False)
        request = _RejectSocket()
        server.process_request(request, ("127.0.0.1", 1))
        assert request.timeout is not None and 0 < request.timeout <= 1.0
        assert Handler.protocol_version == "HTTP/1.1"
        assert b"Retry-After: 1" in bytes(request.payload)
        assert b'"retry_after_seconds":1' in bytes(request.payload)
        assert telemetry.events == []
        assert server.concurrency_stats()["rejected"] == 1
    finally:
        for _ in range(4):
            try:
                server._handler_slots.release()
            except ValueError:
                break
        server.server_close()


def test_overload_send_timeout_closes_socket_without_leaking_capacity(monkeypatch):
    import local_ai_hub.http_server as http_server

    class SlowReceiver(_RejectSocket):
        def sendall(self, data: bytes) -> None:
            assert self.timeout is not None and self.timeout <= 1.0
            raise TimeoutError("receiver does not drain overload response")

    monkeypatch.setattr(http_server, "APP", None)
    server = LocalAIHTTPServer(("127.0.0.1", 0), Handler, max_handlers=4, overload_wait_seconds=0)
    try:
        for _ in range(4):
            assert server._handler_slots.acquire(blocking=False)
        request = SlowReceiver()
        server.process_request(request, ("127.0.0.1", 1))
        assert request.closed
        assert server.concurrency_stats()["rejected"] == 1
        assert not server._handler_slots.acquire(blocking=False)
    finally:
        for _ in range(4):
            server._handler_slots.release()
        server.server_close()


def test_host_and_origin_validation(monkeypatch):
    import local_ai_hub.http_server as http_server

    app_mock = type("App", (), {
        "config": {
            "server": {"bind": "127.0.0.1"},
            "security": {"allowed_hosts": [], "allowed_origins": []},
        }
    })()
    monkeypatch.setattr(http_server, "APP", app_mock)

    sent = []
    handler = type("MockHandler", (), {
        "headers": {"Host": "127.0.0.1:11435", "Origin": "http://127.0.0.1:11435"},
        "_send": lambda self, status, data: sent.append((status, data)),
    })()

    # Valid loopback Host and Origin
    assert Handler._validate_host_and_origin(handler) is True
    assert not sent

    # Malicious Host (DNS rebinding)
    handler.headers = {"Host": "attacker.com:11435"}
    assert Handler._validate_host_and_origin(handler) is False
    assert sent[-1][0] == 403
    assert "invalid Host header" in sent[-1][1]["error"]

    # Malicious Origin (Cross-origin browser request)
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": "http://evil-site.com"}
    assert Handler._validate_host_and_origin(handler) is False
    assert sent[-1][0] == 403
    assert "cross-origin requests are not allowed" in sent[-1][1]["error"]

    # Reject malformed Host ports instead of trusting a split hostname.
    handler.headers = {"Host": "localhost:70000"}
    assert Handler._validate_host_and_origin(handler) is False
    assert "invalid Host header" in sent[-1][1]["error"]

    handler.headers = {"Host": "localhost:0"}
    assert Handler._validate_host_and_origin(handler) is False
    assert "invalid Host header" in sent[-1][1]["error"]

    # Same host with a different explicit port is a different browser origin.
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": "http://localhost:11436"}
    assert Handler._validate_host_and_origin(handler) is False
    assert "cross-origin requests are not allowed" in sent[-1][1]["error"]

    # Origin serializations cannot include credentials.
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": "http://attacker@localhost:11435"}
    assert Handler._validate_host_and_origin(handler) is False
    assert "cross-origin requests are not allowed" in sent[-1][1]["error"]


def test_allowed_root_fails_closed_when_symlink_appears_during_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    import local_ai_hub.http_server as http_server

    allowed = tmp_path / "allowed"
    candidate = allowed / "repo"
    outside = tmp_path / "outside"
    candidate.mkdir(parents=True)
    outside.mkdir()
    original_resolve = Path.resolve
    replaced = False

    def resolve_after_symlink_swap(path: Path, *, strict: bool = False) -> Path:
        nonlocal replaced
        if path == candidate and not replaced:
            replaced = True
            # Model the resolution observing an outside symlink swapped in
            # after is_symlink() but before resolve().
            return original_resolve(outside, strict=True)
        return original_resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_after_symlink_swap)
    with pytest.raises(ValueError, match="root target changed during validation"):
        http_server._strict_root_path(str(candidate))
