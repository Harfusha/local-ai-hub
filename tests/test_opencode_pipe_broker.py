import importlib.util
import json
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import local_ai_hub.opencode_pipe_broker as pipe_broker

from local_ai_hub.opencode_pipe_broker import (
    MAX_PIPE_FRAME_BYTES,
    build_pipe_sddl,
    dispatch_managed_mcp_request,
    encode_response_frame,
    parse_hub_mcp_request,
    parse_hub_chat_request,
    verify_client_identity,
    verify_session_secret,
)


def test_pipe_acl_preserves_owner_and_grants_only_minimum_package_rights():
    sid = "S-1-15-2-123-456"
    owner = "S-1-5-21-123-456-789-1001"

    assert build_pipe_sddl(sid, owner) == (
        f"D:P(A;;GA;;;SY)(A;;GA;;;{owner})(A;;0x12019B;;;{sid})"
    )
    with pytest.raises(ValueError, match="AppContainer SID"):
        build_pipe_sddl("S-1-5-21-123", owner)
    with pytest.raises(ValueError, match="owner SID"):
        build_pipe_sddl(sid, "Everyone")


def test_pipe_acl_sddl_is_accepted_by_windows_security_api():
    if importlib.util.find_spec("win32security") is None:
        pytest.skip("pywin32 is unavailable")
    import win32security

    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        build_pipe_sddl("S-1-15-2-123-456", "S-1-5-21-123-456-789-1001"), 1
    )

    assert descriptor is not None


def test_pipe_identity_requires_exact_appcontainer_and_session():
    sid = "S-1-15-2-123-456"

    logon = "S-1-5-5-0-12345"
    assert verify_client_identity(sid, sid, 7, 7, logon, logon)
    assert not verify_client_identity(sid, sid, 7, 8, logon, logon)
    assert not verify_client_identity("S-1-15-2-123-999", sid, 7, 7, logon, logon)
    assert not verify_client_identity(None, sid, 7, 7, logon, logon)
    assert not verify_client_identity(sid, sid, 7, 7, "S-1-5-5-0-9", logon)


def test_pipe_name_uses_unqualified_host_pipe():
    session_id = "0123456789abcdef0123456789abcdef"

    builder = getattr(pipe_broker, "build_pipe_name", None)
    assert callable(builder)
    expected = chr(92) * 2 + "." + chr(92) + chr(92).join(("pipe", f"lah-opencode-{session_id}"))
    assert builder(session_id) == expected
    with pytest.raises(ValueError, match="session ID"):
        builder("../pipe")


def test_session_secret_uses_constant_time_exact_32_byte_match():
    expected = bytes(range(32))

    assert verify_session_secret(expected, expected)
    assert not verify_session_secret(expected[:-1], expected)
    assert not verify_session_secret(expected[:-1] + b"!", expected)


def test_response_frames_are_bounded_and_zero_length_marks_end():
    assert encode_response_frame(b"data") == b"\x00\x00\x00\x04data"
    assert encode_response_frame(b"x" * MAX_PIPE_FRAME_BYTES)[:4] == MAX_PIPE_FRAME_BYTES.to_bytes(4, "big")
    assert encode_response_frame(b"", end=True) == b"\x00\x00\x00\x00"
    with pytest.raises(ValueError, match="frame"):
        encode_response_frame(b"x" * (MAX_PIPE_FRAME_BYTES + 1))


def test_hub_request_parser_accepts_only_fixed_origin_form_chat_route():
    raw = (
        b"POST /api/chat/completions HTTP/1.1\r\n"
        b"Host: attacker.invalid\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: 2\r\n\r\n{}"
    )

    request = parse_hub_chat_request(raw)

    assert request == b"{}"


@pytest.mark.parametrize("target", [
    b"http://127.0.0.1:11434/api/chat/completions",
    b"/api/chat/completions?next=http://127.0.0.1:11434/",
    b"/api/models",
    b"/api/opencode/mcp",
    b"//127.0.0.1:11434/api/chat/completions",
])
def test_hub_request_parser_rejects_other_targets(target):
    raw = b"POST " + target + b" HTTP/1.1\r\nContent-Length: 0\r\n\r\n"

    with pytest.raises(ValueError, match="route"):
        parse_hub_chat_request(raw)


def test_hub_request_parser_rejects_chunked_and_ambiguous_http():
    with pytest.raises(ValueError, match="transfer encoding"):
        parse_hub_chat_request(
            b"POST /api/chat/completions HTTP/1.1\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n"
        )


def test_managed_mcp_pipe_supports_initialize_tools_list_status_and_fixed_root_repo_status():
    calls = []
    repo_calls = []
    repository_root = r"C:\repo"
    session_state = {"initialized": False}
    status = {"success": True, "hub_online": True, "active_model": "qwen2.5-coder:7b"}
    repo_status = {"success": True, "branch": "master", "modified_count": 0}

    initialize = dispatch_managed_mcp_request({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "opencode", "version": "2.2.5"},
        },
    }, lambda args: calls.append(args) or status, session_state=session_state,
        repo_status_handler=lambda root: repo_calls.append(root) or repo_status,
        repository_root=repository_root)
    catalog = dispatch_managed_mcp_request({
        "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
    }, lambda args: calls.append(args) or status, session_state=session_state,
        repo_status_handler=lambda root: repo_calls.append(root) or repo_status,
        repository_root=repository_root)
    called = dispatch_managed_mcp_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "local_ai_status", "arguments": {"detail": "brief"}},
    }, lambda args: calls.append(args) or status, session_state=session_state)
    repo_called = dispatch_managed_mcp_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {
            "name": "local_ai_repo", "arguments": {"action": "git_status"},
            "_meta": {"ai.opencode/sessionID": "ses_opencode_123", "ai.opencode/clientInstanceID": "a" * 32},
        },
    }, lambda args: calls.append(args) or status, session_state=session_state,
        repo_status_handler=lambda root: repo_calls.append(root) or repo_status,
        repository_root=repository_root)

    assert initialize["id"] == 1
    assert initialize["result"]["protocolVersion"] == "2025-03-26"
    assert [tool["name"] for tool in catalog["result"]["tools"]] == ["local_ai_status", "local_ai_repo"]
    assert called["id"] == 3
    assert json.loads(called["result"]["content"][0]["text"]) == status
    assert repo_called["id"] == 4
    assert json.loads(repo_called["result"]["content"][0]["text"]) == repo_status
    assert calls == [{"detail": "brief", "response_profile": "minimal"}]
    assert repo_calls == [repository_root]


@pytest.mark.parametrize("metadata", [
    {"ai.opencode/sessionID": "managed", "ai.opencode/clientInstanceID": "a" * 32},
    {"ai.opencode/sessionID": "ses_managed", "ai.opencode/clientInstanceID": "invalid"},
])
def test_managed_mcp_pipe_rejects_noncanonical_plugin_metadata(metadata):
    response = dispatch_managed_mcp_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "local_ai_status", "arguments": {}, "_meta": metadata},
    }, lambda _args: pytest.fail("invalid plugin metadata reached the handler"),
        session_state={"initialized": True})

    assert response["error"]["code"] == -32602


def test_managed_mcp_pipe_rejects_unapproved_dispatch_and_bad_status_arguments():
    calls = []
    status = lambda args: calls.append(args) or {"success": True}

    for request in (
        {"jsonrpc": "2.0", "id": 1, "method": "resources/list", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "local_ai_repo", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "local_ai_repo", "arguments": {"action": "search", "query": "secret"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "local_ai_repo", "arguments": {"action": "git_status", "root": "C:\\other"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "local_ai_status", "arguments": {"unknown": True}}},
    ):
        response = dispatch_managed_mcp_request(request, status)
        assert "error" in response

    assert calls == []


def test_managed_mcp_pipe_requires_initialize_before_tools():
    response = dispatch_managed_mcp_request(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        lambda _args: {"success": True},
        session_state={"initialized": False},
    )

    assert response["error"]["code"] == -32002


def test_managed_mcp_pipe_accepts_only_fixed_bounded_http_route():
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode()
    raw = (
        b"POST /mcp HTTP/1.1\r\n"
        b"Content-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body
    )

    assert parse_hub_mcp_request(raw) == {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    with pytest.raises(ValueError, match="route"):
        parse_hub_mcp_request(raw.replace(b"POST /mcp", b"POST /other"))


def test_mcp_pipe_rejects_oversized_body_before_reading_it():
    header = (
        b"POST /mcp HTTP/1.1\r\n"
        b"Content-Length: 65537\r\n\r\n"
    )
    read_calls = 0

    def read_some(_limit):
        nonlocal read_calls
        read_calls += 1
        return header

    def read_exact(_length):
        pytest.fail("oversized MCP body must be rejected before reading payload bytes")

    with pytest.raises(ValueError, match="body length"):
        pipe_broker._read_pipe_http_request(read_some, read_exact)
    assert read_calls == 1
def test_hub_status_parser_accepts_only_the_fixed_light_status_read():
    parser = getattr(pipe_broker, "parse_hub_status_request", None)
    assert callable(parser)
    request = (
        b"GET /api/live/status?light=1 HTTP/1.1\r\n"
        b"Host: ignored.invalid\r\n"
        b"X-LocalAI-Agent: untrusted\r\n\r\n"
    )
    assert parser(request) is None


@pytest.mark.parametrize("raw_request", [
    b"GET /api/status HTTP/1.1\r\n\r\n",
    b"GET /api/live/status?light=0 HTTP/1.1\r\n\r\n",
    b"POST /api/live/status?light=1 HTTP/1.1\r\n\r\n",
    b"GET /api/live/status?light=1 HTTP/1.1\r\nContent-Length: 1\r\n\r\nx",
    b"GET /api/live/status?light=1 HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
])
def test_hub_status_parser_rejects_other_routes_and_request_bodies(raw_request):
    parser = getattr(pipe_broker, "parse_hub_status_request", None)
    assert callable(parser)
    with pytest.raises(ValueError):
        parser(raw_request)


def test_hub_status_forwarder_uses_only_fixed_loopback_route_and_host_credentials():
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            observed["path"] = self.path
            observed["host"] = self.headers.get("Host")
            observed["authorization"] = self.headers.get("Authorization")
            observed["agent"] = self.headers.get("X-LocalAI-Agent")
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        forward = getattr(pipe_broker, "forward_hub_status", None)
        assert callable(forward)
        result = forward(hub_port=server.server_port)
    finally:
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()

    assert observed == {
        "path": "/api/live/status?light=1",
        "host": f"127.0.0.1:{server.server_port}",
        "authorization": None,
        "agent": "opencode",
    }
    assert result == (200, "application/json", b'{"status":"ok"}')


def test_pipe_http_reader_accepts_header_only_fixed_status_get():
    request = b"GET /api/live/status?light=1 HTTP/1.1\r\n\r\n"
    remaining = [request]

    def read_some(limit):
        result = remaining[0][:limit]
        remaining[0] = remaining[0][len(result):]
        return result

    def read_exact(length):
        raise AssertionError(f"status GET must not read a body of {length} bytes")

    assert pipe_broker._read_pipe_http_request(read_some, read_exact) == request


def test_hub_forwarder_uses_fixed_tokenless_loopback_route():
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["path"] = self.path
            observed["host"] = self.headers.get("Host")
            observed["authorization"] = self.headers.get("Authorization")
            observed["agent"] = self.headers.get("X-LocalAI-Agent")
            observed["cancel_on_disconnect"] = self.headers.get("X-LocalAI-Cancel-On-Disconnect")
            observed["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            body = b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    payload = {"model": "gemma4:12b-128k", "messages": [{"role": "user", "content": "Hi"}]}
    body = json.dumps(payload, separators=(",", ":")).encode()
    try:
        forward = getattr(pipe_broker, "forward_hub_chat", None)
        assert callable(forward)
        result = forward(body, hub_port=server.server_port)
    finally:
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()

    assert observed == {
        "path": "/api/chat/completions",
        "host": f"127.0.0.1:{server.server_port}",
        "authorization": None,
        "agent": "opencode",
        "cancel_on_disconnect": "1",
        "body": body,
    }
    assert result == (200, "text/event-stream; charset=utf-8", b"data: [DONE]\n\n")


def test_hub_forwarder_injects_managed_repository_scope_over_client_value():
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["payload"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = b'{"success":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    body = json.dumps({"model": "auto", "root": "C:/attacker", "messages": [{"role": "user", "content": "scope"}]}).encode()
    # This Windows pipe broker forwards an opaque Windows root even when this
    # HTTP-only contract test runs on a Unix CI host.
    managed_root = r"C:\managed repository"
    try:
        result = pipe_broker.forward_hub_chat(
            body, hub_port=server.server_port, repository_root=managed_root,
        )
    finally:
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()

    assert result == (200, "application/json", b'{"success":true}')
    assert observed["payload"]["root"] == managed_root


@pytest.mark.parametrize("repository_root", [
    r"\\server\share\repo",
    r"\\?\C:\repo",
    r"\??\C:\repo",
    r"C:relative\repo",
    r"\rooted\repo",
    "é:\\repo",
])
def test_hub_forwarder_rejects_nonlocal_repository_roots(repository_root):
    with pytest.raises(ValueError, match="local absolute Windows path"):
        pipe_broker.forward_hub_chat(
            b"{}", hub_port=11435, repository_root=repository_root,
        )


def test_pipe_listener_rejects_unc_repository_root():
    with pytest.raises(ValueError, match="local absolute Windows path"):
        pipe_broker.WindowsOpenCodePipeListener(
            session_id=uuid.uuid4().hex,
            appcontainer_sid="S-1-15-2-123-456",
            windows_session_id=1,
            secret=b"x" * 32,
            hub_port=11435,
            repository_root=r"\\server\share\repo",
        )


def test_pipe_listener_rearms_after_client_disconnect():
    from types import SimpleNamespace

    listener = SimpleNamespace(_serve_error=None, _stop_event=threading.Event())
    calls = 0

    def serve_once(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise BrokenPipeError(109, "The pipe has been ended.")
        listener._stop_event.set()

    listener.serve_once = serve_once
    pipe_broker.WindowsOpenCodePipeListener.serve_forever(listener)

    assert calls == 2
    assert listener._serve_error is None


def _synthetic_windows_pipe_loop(mode):
    """Drive the production serve_once/forever with fake Win32 I/O only."""
    import ctypes
    import http.client
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    secret = b"s" * 32
    body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "synthetic", "version": "1"}},
    }).encode()
    route = "POST /mcp"
    if mode.startswith("backend_chat"):
        route, body = "POST /api/chat/completions", b"{}"
    elif mode.startswith("backend_status"):
        route, body = "GET /api/live/status?light=1", b""
    wire = bytearray(secret + (
        f"{route} HTTP/1.1\r\nHost: local-ai-hub\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode() + body)
    listener = SimpleNamespace(
        _serve_error=None, _stop_event=threading.Event(), _active_pipe_lock=threading.Lock(),
        _active_pipe_handle=None, pipe_ready=threading.Event(), pipe_name="synthetic",
        io_timeout=0.25, appcontainer_sid="S-1-15-2-123-456", windows_session_id=1,
        secret=secret, _mcp_session_state={"initialized": False}, repository_root=None,
        hub_port=1, hub_api_token=None,
        mcp_status_handler=lambda args: {}, mcp_repo_status_handler=None, mcp_goal_task_handler=None,
    )
    listener.serve_once = lambda **kwargs: pipe_broker.WindowsOpenCodePipeListener.serve_once(listener, **kwargs)
    accepted = []
    waits = []
    cancelled = []
    response_bytes = []
    last_error = 0

    def connect(*args):
        nonlocal last_error
        accepted.append(1)
        if len(accepted) > 1:
            listener._stop_event.set()
            return True
        if mode in {"idle", "idle_stop", "oneshot_timeout"}:
            last_error = 997  # ERROR_IO_PENDING
            return False
        if mode == "accept_disconnect":
            last_error = 233
            return False
        return True

    def read(_handle, buf, limit, transferred, _overlapped):
        nonlocal last_error
        if mode == "read_eof":
            return True
        if mode in {"read_disconnect", "read_disconnect_109"}:
            last_error = 109 if mode == "read_disconnect_109" else 232
            return False
        if mode == "unknown_winerror":
            last_error = 5
            return False
        if mode in {"read_timeout", "read_overlapped_disconnect"}:
            last_error = 997
            return False
        if wire:
            chunk = bytes(wire[:limit])
            del wire[:limit]
            ctypes.memmove(buf, chunk, len(chunk))
            transferred._obj.value = len(chunk)
            return True
        if mode == "ack_timeout":
            last_error = 997
            return False
        if mode == "ack_wrong":
            ctypes.memmove(buf, b"\x05", 1)
            transferred._obj.value = 1
        return True

    def write(_handle, buf, length, transferred, _overlapped):
        if mode == "write_eof":
            return True
        response_bytes.append(ctypes.string_at(buf, length))
        transferred._obj.value = length
        return True

    def cancel(*args):
        cancelled.append(1)
        return True

    def wait(_event, timeout_ms):
        nonlocal last_error
        waits.append(timeout_ms)
        if timeout_ms == 0xFFFFFFFF:
            if mode == "idle" and len(waits) == 1:
                listener._stop_event.set()
            elif mode == "idle_stop" and len(waits) == 1:
                pipe_broker.WindowsOpenCodePipeListener.stop(listener)
                last_error = 995  # ERROR_OPERATION_ABORTED
            return 0
        if mode == "read_overlapped_disconnect":
            return 0
        return 258  # WAIT_TIMEOUT

    def result(*args):
        nonlocal last_error
        if mode == "read_overlapped_disconnect":
            last_error = 109
            return False
        return not (mode == "idle_stop" and listener._stop_event.is_set())

    def winerror(code):
        error = OSError(code, "synthetic Win32 pipe failure")
        error.winerror = code
        return error

    kernel = SimpleNamespace(
        CreateEventW=Mock(return_value=4), ConnectNamedPipe=Mock(side_effect=connect),
        ReadFile=Mock(side_effect=read), WriteFile=Mock(side_effect=write),
        GetOverlappedResult=Mock(side_effect=result), CancelIoEx=Mock(side_effect=cancel),
        WaitForSingleObject=Mock(side_effect=wait),
    )
    api = SimpleNamespace(GetCurrentProcess=lambda: 1, GetCurrentThread=lambda: 2, CloseHandle=lambda handle: None)
    security = SimpleNamespace(
        TOKEN_QUERY=8, TokenSessionId=1, OpenProcessToken=lambda *args: 1,
        OpenThreadToken=lambda *args: 2, GetTokenInformation=lambda *args: 1,
        ImpersonateNamedPipeClient=lambda *args: None, RevertToSelf=lambda: None,
    )
    pipe = SimpleNamespace(DisconnectNamedPipe=lambda handle: None)
    observed_sid = "S-1-15-2-999-888" if mode == "auth_wrong" else listener.appcontainer_sid
    backend_failure = {
        "backend_chat_refused": ConnectionRefusedError("synthetic backend refused"),
        "backend_chat_timeout": TimeoutError("synthetic backend deadline"),
        "backend_chat_protocol": http.client.HTTPException("synthetic upstream protocol"),
        "backend_status_refused": ConnectionRefusedError("synthetic backend refused"),
        "backend_status_timeout": TimeoutError("synthetic backend deadline"),
        "backend_chat_unknown": ValueError("synthetic unexpected forwarding error"),
    }.get(mode)
    with patch.object(sys, "platform", "win32"), \
         patch.dict(sys.modules, {"win32api": api, "win32pipe": pipe, "win32security": security}), \
         patch.object(ctypes, "WinDLL", lambda *args, **kwargs: kernel, create=True), \
         patch.object(ctypes, "get_last_error", lambda: last_error, create=True), \
         patch.object(ctypes, "WinError", winerror, create=True), \
         patch.object(pipe_broker, "_create_windows_opencode_pipe", return_value=3), \
         patch.object(pipe_broker, "_token_logon_sid", return_value="S-1-5-5-1-2"), \
         patch.object(pipe_broker, "_token_appcontainer_sid", return_value=observed_sid), \
         patch.object(pipe_broker, "dispatch_managed_mcp_request",
                      wraps=pipe_broker.dispatch_managed_mcp_request) as dispatch, \
         patch.object(pipe_broker, "forward_hub_chat", side_effect=backend_failure) as chat, \
         patch.object(pipe_broker, "forward_hub_status", side_effect=backend_failure) as status:
        error = None
        try:
            if mode == "oneshot_timeout":
                pipe_broker.WindowsOpenCodePipeListener.serve_once(listener)
            else:
                pipe_broker.WindowsOpenCodePipeListener.serve_forever(listener)
        except Exception as caught:
            error = caught
        return {
            "error": error, "serve_error": listener._serve_error, "accepts": len(accepted),
            "waits": waits, "cancels": len(cancelled), "dispatches": dispatch.call_count,
            "response_bytes": len(response_bytes), "active": listener._active_pipe_handle,
            "chat_calls": chat.call_count, "status_calls": status.call_count,
        }


@pytest.mark.parametrize("mode", ["idle", "idle_stop"])
def test_idle_pipe_wait_is_unbounded_and_stop_interrupts_accept(mode):
    outcome = _synthetic_windows_pipe_loop(mode)
    assert outcome["waits"] == [0xFFFFFFFF]
    assert outcome["cancels"] == (1 if mode == "idle_stop" else 0)
    assert outcome["error"] is outcome["serve_error"] is None
    assert outcome["accepts"] == 1
    assert outcome["dispatches"] == 0
    assert outcome["active"] is None


def test_explicit_one_shot_pipe_keeps_original_accept_timeout():
    outcome = _synthetic_windows_pipe_loop("oneshot_timeout")
    assert isinstance(outcome["error"], TimeoutError)
    assert outcome["serve_error"] is None
    assert outcome["waits"] == [250, 0xFFFFFFFF]
    assert outcome["cancels"] == 1
    assert outcome["accepts"] == 1
    assert outcome["dispatches"] == 0
    assert outcome["active"] is None


@pytest.mark.parametrize("mode", [
    "accept_disconnect", "read_eof", "read_disconnect", "read_disconnect_109",
    "read_overlapped_disconnect", "read_timeout", "write_eof", "ack_eof", "ack_timeout",
])
def test_pipe_client_disconnect_or_timeout_rearms_without_replaying(mode):
    outcome = _synthetic_windows_pipe_loop(mode)
    assert outcome["error"] is outcome["serve_error"] is None
    assert outcome["accepts"] == 2
    assert outcome["dispatches"] == (1 if mode in {"write_eof", "ack_eof", "ack_timeout"} else 0)
    assert outcome["active"] is None
    if mode in {"read_timeout", "ack_timeout"}:
        assert 0 <= outcome["waits"][0] <= 250
        assert outcome["waits"][1] == 0xFFFFFFFF
        assert outcome["cancels"] == 1


@pytest.mark.parametrize("mode", [
    "backend_chat_refused", "backend_chat_timeout", "backend_chat_protocol",
    "backend_status_refused", "backend_status_timeout",
])
def test_unavailable_fixed_hub_backend_rearms_without_replaying(mode):
    outcome = _synthetic_windows_pipe_loop(mode)
    assert outcome["error"] is outcome["serve_error"] is None
    assert outcome["accepts"] == 2
    assert outcome["chat_calls"] == (1 if mode.startswith("backend_chat") else 0)
    assert outcome["status_calls"] == (1 if mode.startswith("backend_status") else 0)
    assert outcome["dispatches"] == outcome["response_bytes"] == 0
    assert outcome["active"] is None


def test_unexpected_fixed_hub_forwarding_error_is_not_hidden():
    outcome = _synthetic_windows_pipe_loop("backend_chat_unknown")
    assert outcome["error"] is outcome["serve_error"]
    assert isinstance(outcome["error"], ValueError)
    assert outcome["accepts"] == outcome["chat_calls"] == 1
    assert outcome["response_bytes"] == 0
    assert outcome["active"] is None


@pytest.mark.parametrize("mode", ["unknown_winerror", "auth_wrong", "ack_wrong"])
def test_pipe_listener_does_not_hide_unclassified_or_authority_failures(mode):
    outcome = _synthetic_windows_pipe_loop(mode)
    assert outcome["error"] is outcome["serve_error"]
    assert isinstance(outcome["error"], OSError)
    assert outcome["accepts"] == 1
    assert outcome["dispatches"] == (1 if mode == "ack_wrong" else 0)
    assert outcome["active"] is None


def test_pipe_listener_stops_on_unknown_server_error():
    from types import SimpleNamespace

    listener = SimpleNamespace(_serve_error=None, _stop_event=threading.Event())
    error = ValueError("invalid pipe protocol")
    listener.serve_once = lambda **kwargs: (_ for _ in ()).throw(error)

    with pytest.raises(ValueError, match="invalid pipe protocol"):
        pipe_broker.WindowsOpenCodePipeListener.serve_forever(listener)

    assert listener._serve_error is error


@pytest.mark.parametrize("port", [0, -1, 65536, True, "1234"])
def test_hub_forwarder_rejects_invalid_ports_before_connecting(port):
    forward = getattr(pipe_broker, "forward_hub_chat", None)
    assert callable(forward)

    with pytest.raises(ValueError, match="port"):
        forward(b"{}", hub_port=port)


def test_pipe_response_builds_bounded_http_and_terminal_frames():
    build = getattr(pipe_broker, "frame_http_response", None)
    assert callable(build)

    frames = build(200, "text/event-stream; charset=utf-8", b"x" * (MAX_PIPE_FRAME_BYTES + 3))

    assert frames[-1] == b"\x00\x00\x00\x00"
    chunks = [frame[4:] for frame in frames[:-1]]
    assert all(1 <= len(chunk) <= MAX_PIPE_FRAME_BYTES for chunk in chunks)
    response = b"".join(chunks)
    assert response.startswith(b"HTTP/1.1 200 OK\r\n")
    assert b"Content-Type: text/event-stream; charset=utf-8\r\n" in response
    assert f"Content-Length: {MAX_PIPE_FRAME_BYTES + 3}\r\n".encode() in response
    assert response.endswith(b"x" * (MAX_PIPE_FRAME_BYTES + 3))


@pytest.mark.parametrize("content_type", ["text/plain", "application/json\r\nX-Evil: yes"])
def test_pipe_response_rejects_unsupported_or_injected_headers(content_type):
    build = getattr(pipe_broker, "frame_http_response", None)
    assert callable(build)

    with pytest.raises(ValueError, match="content type"):
        build(200, content_type, b"body")


def test_pipe_reader_collects_exact_http_message_from_fragmented_byte_pipe():
    reader = getattr(pipe_broker, "_read_pipe_http_request", None)
    assert callable(reader)
    message = (
        b"POST /api/chat/completions HTTP/1.1\r\n"
        b"Content-Type: application/json\r\nContent-Length: 7\r\n\r\n{\"x\":1}"
    )
    source = bytearray(message)

    def read_some(limit):
        count = min(limit, 3, len(source))
        result = bytes(source[:count])
        del source[:count]
        return result

    def read_exact(length):
        result = bytearray()
        while len(result) < length:
            result.extend(read_some(length - len(result)))
        return bytes(result)

    assert reader(read_some, read_exact) == message
    assert not source


def test_pipe_reader_rejects_unframed_or_extra_http_bytes():
    reader = getattr(pipe_broker, "_read_pipe_http_request", None)
    assert callable(reader)

    def make_reader(data):
        source = bytearray(data)

        def read_some(limit):
            count = min(limit, len(source))
            result = bytes(source[:count])
            del source[:count]
            return result

        def read_exact(length):
            result = bytearray()
            while len(result) < length:
                result.extend(read_some(length - len(result)))
            return bytes(result)

        return read_some, read_exact

    missing_length = make_reader(b"POST /api/chat/completions HTTP/1.1\r\n\r\n{}")
    with pytest.raises(ValueError, match="content length"):
        reader(*missing_length)
    extra = make_reader(
        b"POST /api/chat/completions HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}x"
    )
    with pytest.raises(ValueError, match="unexpected bytes"):
        reader(*extra)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named-pipe API required")
def test_windows_pipe_acl_allows_owner_to_connect_for_identity_rejection():
    import win32api
    import win32con
    import win32file

    name = pipe_broker.build_pipe_name(uuid.uuid4().hex)
    handle = pipe_broker._create_windows_opencode_pipe(name, "S-1-15-2-123-456")
    try:
        client = win32file.CreateFile(
            name,
            win32con.GENERIC_READ | win32con.GENERIC_WRITE,
            0,
            None,
            win32con.OPEN_EXISTING,
            0,
            None,
        )
        win32api.CloseHandle(client)
    finally:
        win32api.CloseHandle(handle)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows token API required")
def test_windows_token_appcontainer_lookup_fails_closed_for_desktop_token():
    import win32api
    import win32security

    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
    )
    try:
        assert pipe_broker._token_appcontainer_sid(int(token)) is None
    finally:
        win32api.CloseHandle(token)
