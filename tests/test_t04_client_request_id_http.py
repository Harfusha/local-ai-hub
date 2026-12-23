from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from local_ai_hub.client import CURRENT_REQUEST_ATTEMPTS, HubClient


@pytest.mark.parametrize("running_vision", [False, True])
def test_in_progress_http_response_preserves_explicit_request_id_without_replay(tmp_path, running_vision) -> None:
    request_ids: list[str | None] = []
    request_bodies: list[dict[str, object]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            request_ids.append(self.headers.get("X-LocalAI-Request-ID"))
            request_bodies.append(json.loads(self.rfile.read(length).decode("utf-8")))
            request_id = self.headers.get("X-LocalAI-Request-ID")
            if len(request_ids) == 1 and running_vision:
                status = 504
                payload = {
                    "success": False, "timed_out": True, "in_progress": True,
                    "terminal": False, "retryable": False, "outcome_unknown": True,
                    "scheduler_state": "running", "error_code": "scheduler_caller_timeout",
                    "request_id": request_id,
                }
            elif len(request_ids) == 1:
                status = 503
                payload = {
                    "success": False,
                    "in_progress": True,
                    "retryable": True,
                    "retry_after_seconds": 0.01,
                    "request_id": request_id,
                }
            else:
                status = 200
                payload = {"success": True, "request_id": request_id}
            response = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config_path = tmp_path / "client.toml"
    config_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind="127.0.0.1"\nport={server.server_port}\n'
        f'state_dir="{(tmp_path / "state").as_posix()}"\n'
        "[client]\nmax_request_timeout_seconds=5\n",
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config_path), auto_start=False)
    request_id = "stable-http-retry-id"
    body = {"image_artifact_id": "fixture"} if running_vision else {"command": "safe"}
    attempts: list[tuple[str, int]] = []
    attempt_token = CURRENT_REQUEST_ATTEMPTS.set(attempts)
    try:
        result = client.request(
            "/api/task/vision" if running_vision else "/api/command",
            body,
            timeout=2,
            replay_safe=not running_vision,
            request_id=request_id,
        )
    finally:
        CURRENT_REQUEST_ATTEMPTS.reset(attempt_token)
        client._drop_connection()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert result["in_progress"] is True
    assert result["request_id"] == request_id
    assert request_ids == [request_id]
    assert request_bodies == [body]
    assert attempts == [(request_id, 1)]
    if running_vision:
        assert result["status_code"] == 504
        assert result["outcome_unknown"] is True
        assert result["retryable"] is False
        assert result["terminal"] is False


def test_coalesced_safe_request_does_not_add_transport_attempt(tmp_path, monkeypatch) -> None:
    import time
    from concurrent.futures import ThreadPoolExecutor

    client_config = tmp_path / "client.toml"
    client_config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind="127.0.0.1"\nport=11498\n'
        f'state_dir="{(tmp_path / "state").as_posix()}"\n',
        encoding="utf-8",
    )
    client = HubClient(config_path=str(client_config), auto_start=False)
    request_id = "synthetic-coalesced-id"
    body = {"command": "safe"}
    entered = threading.Event()
    release = threading.Event()
    wire_calls: list[tuple[str, str]] = []

    def fake_open(method, path, request_body, headers, timeout, **_kwargs):
        wire_calls.append((headers["X-LocalAI-Request-ID"], path))
        entered.set()
        assert release.wait(timeout=2)
        return json.dumps({"success": True, "request_id": request_id}).encode("utf-8")

    monkeypatch.setattr(client, "_open", fake_open)

    def request_with_trace():
        trace: list[tuple[str, int]] = []
        token = CURRENT_REQUEST_ATTEMPTS.set(trace)
        try:
            result = client.request("/api/command", body, timeout=2, replay_safe=True, request_id=request_id)
            return result, trace
        finally:
            CURRENT_REQUEST_ATTEMPTS.reset(token)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            owner = pool.submit(request_with_trace)
            assert entered.wait(timeout=2)
            follower = pool.submit(request_with_trace)

            deadline = time.monotonic() + 2
            shared = False
            while time.monotonic() < deadline:
                with client._flight_lock:
                    shared = any(flight.get("shared") is True for flight in client._flights.values())
                if shared:
                    break
                time.sleep(0.005)
            assert shared, "second caller did not join the in-flight request"
            release.set()
            owner_result, owner_trace = owner.result(timeout=2)
            follower_result, follower_trace = follower.result(timeout=2)
    finally:
        release.set()
        client._drop_connection()

    assert owner_result["success"] is True
    assert follower_result["coalesced"] is True
    assert owner_trace == [(request_id, 1)]
    assert follower_trace == []
    assert wire_calls == [(request_id, "/api/command")]
