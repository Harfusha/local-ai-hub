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


def _mcp_pipe_request(payload):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return (
        b"POST /api/opencode/mcp HTTP/1.1\r\n"
        b"Host: ignored.invalid\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
    )


def test_mcp_pipe_dispatches_initialize_tools_list_and_only_status_call():
    dispatch = getattr(pipe_broker, "handle_hub_mcp_request", None)
    assert callable(dispatch)
    observed = []

    def status_handler():
        observed.append("local_ai_status")
        return {"success": True, "hub_online": True}

    initialize = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "pipe-test", "version": "1"},
        },
    })
    status, content_type, body = dispatch(initialize, status_handler=status_handler)
    assert status == 200 and content_type == "application/json"
    initialized = json.loads(body)
    assert initialized["id"] == 1
    assert initialized["result"]["protocolVersion"] == "2025-03-26"

    catalog_request = _mcp_pipe_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    _, _, body = dispatch(catalog_request, status_handler=status_handler)
    catalog = json.loads(body)
    assert [tool["name"] for tool in catalog["result"]["tools"]] == ["local_ai_status"]

    call_request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "local_ai_status", "arguments": {"detail": "brief"}},
    })
    _, _, body = dispatch(call_request, status_handler=status_handler)
    result = json.loads(body)
    assert result["id"] == 3
    assert result["result"]["structuredContent"] == {"success": True, "hub_online": True}
    assert observed == ["local_ai_status"]


def test_mcp_pipe_dispatches_bounded_repo_search_only_through_host_callback():
    observed = []

    def repo_search_handler(*, query, limit, metadata):
        observed.append((query, limit, metadata))
        return {"success": True, "results": [{"path": "src/main.py", "text": "match"}]}

    catalog = _mcp_pipe_request({"jsonrpc": "2.0", "id": 20, "method": "tools/list", "params": {}})
    _, _, body = pipe_broker.handle_hub_mcp_request(
        catalog, repo_search_handler=repo_search_handler,
    )
    tools = json.loads(body)["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["local_ai_status", "local_ai_repo"]
    repo_schema = tools[1]["inputSchema"]
    assert repo_schema["required"] == ["action", "query"]
    assert repo_schema["properties"]["action"] == {"type": "string", "const": "search"}
    assert "root" not in repo_schema["properties"]

    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 21, "method": "tools/call",
        "params": {
            "name": "local_ai_repo",
            "arguments": {"action": "search", "query": "bounded lookup", "limit": 4},
            "_meta": {"ai.opencode/sessionID": "ses_pipe", "ai.opencode/clientInstanceID": "a" * 32},
        },
    })
    _, _, body = pipe_broker.handle_hub_mcp_request(
        request, repo_search_handler=repo_search_handler,
    )
    result = json.loads(body)
    assert result["id"] == 21
    assert result["result"]["structuredContent"] == {
        "success": True, "results": [{"path": "src/main.py", "text": "match"}],
    }
    assert observed == [("bounded lookup", 4, {
        "ai.opencode/sessionID": "ses_pipe", "ai.opencode/clientInstanceID": "a" * 32,
    })]


def test_mcp_pipe_repo_search_accepts_native_opencode_session_metadata():
    observed = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 25, "method": "tools/call",
        "params": {
            "name": "local_ai_repo",
            "arguments": {"action": "search", "query": "bounded lookup", "limit": 3},
            "_meta": {"ai.opencode/sessionID": "ses_native", "progressToken": 2},
        },
    })

    _, _, body = pipe_broker.handle_hub_mcp_request(
        request,
        repo_search_handler=lambda **kwargs: observed.append(kwargs) or {"success": True},
    )

    result = json.loads(body)
    assert result["id"] == 25
    assert result["result"]["structuredContent"] == {"success": True}
    assert observed == [{
        "query": "bounded lookup", "limit": 3,
        "metadata": {"ai.opencode/sessionID": "ses_native", "progressToken": 2},
    }]


@pytest.mark.parametrize("metadata", [
    {"ai.opencode/sessionID": "ses_native", "progressToken": 2, "unexpected": True},
    {"ai.opencode/sessionID": "ses_native", "progressToken": -1},
    {"ai.opencode/sessionID": "ses_native", "progressToken": 1.5},
    {"ai.opencode/sessionID": "ses_native", "progressToken": "x" * 257},
])
def test_mcp_pipe_repo_search_rejects_unsupported_native_metadata(metadata):
    called = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 26, "method": "tools/call",
        "params": {
            "name": "local_ai_repo",
            "arguments": {"action": "search", "query": "bounded lookup", "limit": 3},
            "_meta": metadata,
        },
    })

    _, _, body = pipe_broker.handle_hub_mcp_request(
        request, repo_search_handler=lambda **_kwargs: called.append(True),
    )

    result = json.loads(body)
    assert result["id"] == 26
    assert result["error"]["code"] == -32602
    assert called == []


@pytest.mark.parametrize("arguments", [
    {"action": "context", "query": "x"},
    {"action": "search", "query": "x", "root": "C:/outside"},
    {"action": "search", "query": "x", "limit": 9},
    {"action": "search", "query": ""},
    {"action": "search", "query": "x", "include_code": True},
])
def test_mcp_pipe_repo_search_rejects_unbounded_or_unbound_arguments(arguments):
    called = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 22, "method": "tools/call",
        "params": {
            "name": "local_ai_repo", "arguments": arguments,
            "_meta": {"ai.opencode/sessionID": "ses_pipe", "ai.opencode/clientInstanceID": "a" * 32},
        },
    })
    _, _, body = pipe_broker.handle_hub_mcp_request(
        request, repo_search_handler=lambda **_kwargs: called.append(True),
    )
    result = json.loads(body)
    assert result["id"] == 22
    assert result["error"]["code"] == -32602
    assert called == []


def test_mcp_pipe_repo_search_rejects_malformed_client_instance_id():
    called = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 23, "method": "tools/call",
        "params": {
            "name": "local_ai_repo",
            "arguments": {"action": "search", "query": "x"},
            "_meta": {"ai.opencode/sessionID": "ses_pipe", "ai.opencode/clientInstanceID": []},
        },
    })

    _, _, body = pipe_broker.handle_hub_mcp_request(
        request, repo_search_handler=lambda **_kwargs: called.append(True),
    )

    result = json.loads(body)
    assert result["id"] == 23
    assert result["error"]["code"] == -32602
    assert called == []


def test_mcp_pipe_repo_search_oversized_result_returns_bounded_error():
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 24, "method": "tools/call",
        "params": {
            "name": "local_ai_repo", "arguments": {"action": "search", "query": "x"},
            "_meta": {"ai.opencode/sessionID": "ses_pipe", "ai.opencode/clientInstanceID": "a" * 32},
        },
    })

    status, content_type, body = pipe_broker.handle_hub_mcp_request(
        request, repo_search_handler=lambda **_kwargs: {"success": True, "text": "x" * 70_000},
    )

    result = json.loads(body)
    assert status == 200
    assert content_type == "application/json"
    assert len(body) <= pipe_broker.MAX_MCP_MESSAGE_BYTES
    assert result["id"] == 24
    assert result["error"]["code"] == -32603
    assert "result" not in result


def test_mcp_pipe_goal_lifecycle_is_root_and_session_bound(tmp_path):
    dispatch = getattr(pipe_broker, "handle_hub_mcp_request", None)
    assert callable(dispatch)
    calls = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 41, "method": "tools/call",
        "params": {
            "name": "local_ai_goal",
            "arguments": {
                "action": "get", "root": str(tmp_path / "repo"), "task_id": "task_123", "session_id": "ses_123",
            },
            "_meta": {
                "ai.opencode/sessionID": "ses_123",
                "ai.opencode/clientInstanceID": "a" * 32,
            },
        },
    })

    _, _, body = dispatch(
        request,
        goal_handler=lambda **kwargs: calls.append(kwargs) or {"success": True},
        goal_root=str(tmp_path / "repo"),
    )

    response = json.loads(body)
    assert response["result"]["structuredContent"] == {"success": True}
    assert calls == [{
        "action": "get",
        "arguments": {"action": "get", "root": str(tmp_path / "repo"), "task_id": "task_123", "session_id": "ses_123"},
        "metadata": {
            "ai.opencode/sessionID": "ses_123",
            "ai.opencode/clientInstanceID": "a" * 32,
        },
    }]


def test_mcp_pipe_goal_resume_requires_and_forwards_exact_session_cas(tmp_path):
    base = {
        "action": "resume", "root": str(tmp_path / "repo"), "task_id": "task_123",
        "session_id": "ses_123", "reason": "resume acceptance", "attempt_fence": {},
    }
    metadata = {
        "ai.opencode/sessionID": "ses_123",
        "ai.opencode/clientInstanceID": "a" * 32,
    }

    def dispatch(arguments):
        request = _mcp_pipe_request({
            "jsonrpc": "2.0", "id": 45, "method": "tools/call",
            "params": {"name": "local_ai_goal", "arguments": arguments, "_meta": metadata},
        })
        calls = []
        _, _, body = pipe_broker.handle_hub_mcp_request(
            request, goal_handler=lambda **kwargs: calls.append(kwargs) or {"success": True},
            goal_root=str(tmp_path / "repo"),
        )
        return json.loads(body), calls

    rejected, calls = dispatch(base)
    assert rejected["error"]["code"] == -32602
    assert calls == []

    fenced = {
        **base,
        "expected_binding": {"goal": "goal", "session_id": "ses_123"},
        "expected_root": str(tmp_path / "repo"),
        "expected_criteria": ["verified"],
        "idempotency_key": "resume-task_123-session-ses_123",
    }
    accepted, calls = dispatch(fenced)
    assert accepted["result"]["structuredContent"]["success"] is True
    assert len(calls) == 1 and calls[0]["arguments"] == fenced

    stale_root, calls = dispatch({**fenced, "expected_root": str(tmp_path / "other")})
    assert stale_root["error"]["code"] == -32602
    assert calls == []


def test_mcp_pipe_checkpoint_forwards_binding_and_rejects_partial_binding(tmp_path):
    metadata = {"ai.opencode/sessionID": "ses_123", "ai.opencode/clientInstanceID": "a" * 32}
    base = {"action": "checkpoint", "root": str(tmp_path / "repo"), "task_id": "task_123",
            "session_id": "ses_123", "checkpoint": {}, "expected_revision": "a" * 64,
            "idempotency_key": "checkpoint-key", "attempt_fence": {}}
    binding = {"expected_binding": {"goal": "goal", "session_id": "ses_123"},
               "expected_root": str(tmp_path / "repo"), "expected_criteria": ["verified"]}
    for fields, accepted in [(binding, True), ({"expected_binding": binding["expected_binding"]}, False),
                             ({**binding, "expected_root": str(tmp_path / "other")}, False)]:
        calls = []
        request = _mcp_pipe_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "local_ai_goal", "arguments": {**base, **fields}, "_meta": metadata}})
        _, _, body = pipe_broker.handle_hub_mcp_request(
            request, goal_handler=lambda **kwargs: calls.append(kwargs) or {"success": True}, goal_root=str(tmp_path / "repo"))
        response = json.loads(body)
        assert bool(calls) is accepted
        assert ("result" in response) is accepted
        if accepted:
            assert calls[0]["arguments"] == {**base, **fields}


@pytest.mark.parametrize("action,root,metadata", [
    ("admin", r"C:\repo", {
        "ai.opencode/sessionID": "ses_123",
        "ai.opencode/clientInstanceID": "a" * 32,
    }),
    ("get", r"C:\other", {
        "ai.opencode/sessionID": "ses_123",
        "ai.opencode/clientInstanceID": "a" * 32,
    }),
    ("get", r"C:\repo", {}),
])
def test_mcp_pipe_goal_lifecycle_rejects_unscoped_requests(action, root, metadata, tmp_path):
    root = str(tmp_path / ("repo" if root == r"C:\repo" else "other"))
    dispatch = getattr(pipe_broker, "handle_hub_mcp_request", None)
    assert callable(dispatch)
    calls = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 42, "method": "tools/call",
        "params": {
            "name": "local_ai_goal",
            "arguments": {"action": action, "root": root, "task_id": "task_123"},
            "_meta": metadata,
        },
    })

    _, _, body = dispatch(
        request,
        goal_handler=lambda **kwargs: calls.append(kwargs) or {"success": True},
        goal_root=str(tmp_path / "repo"),
    )

    response = json.loads(body)
    assert response["error"]["code"] == -32602
    assert calls == []


@pytest.mark.parametrize("arguments", [
    {
        "action": "checkpoint", "root": r"C:\repo", "task_id": "task_123",
        "session_id": "ses_123", "checkpoint": {}, "expected_revision": "stale",
        "idempotency_key": "key", "attempt_fence": {},
    },
    {
        "action": "complete", "root": r"C:\repo", "task_id": "task_123",
        "expected_criteria": ["verified"],
        "expected_binding": {"goal": "goal", "session_id": "ses_other"},
        "attempt_fence": {},
    },
])
def test_mcp_pipe_goal_lifecycle_rejects_invalid_fence_or_binding(arguments, tmp_path):
    arguments = {**arguments, "root": str(tmp_path / "repo")}
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 43, "method": "tools/call",
        "params": {
            "name": "local_ai_goal", "arguments": arguments,
            "_meta": {
                "ai.opencode/sessionID": "ses_123",
                "ai.opencode/clientInstanceID": "a" * 32,
            },
        },
    })
    calls = []

    _, _, body = pipe_broker.handle_hub_mcp_request(
        request,
        goal_handler=lambda **kwargs: calls.append(kwargs) or {"success": True},
        goal_root=str(tmp_path / "repo"),
    )

    assert json.loads(body)["error"]["code"] == -32602
    assert calls == []


def test_mcp_pipe_goal_tool_is_advertised_only_for_bound_handler(tmp_path):
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 44, "method": "tools/list", "params": {},
    })

    _, _, without_binding = pipe_broker.handle_hub_mcp_request(request, goal_handler=lambda **_kwargs: {})
    _, _, with_binding = pipe_broker.handle_hub_mcp_request(
        request, goal_handler=lambda **_kwargs: {}, goal_root=str(tmp_path / "repo"),
    )

    assert "local_ai_goal" not in [tool["name"] for tool in json.loads(without_binding)["result"]["tools"]]
    schema = next(tool["inputSchema"] for tool in json.loads(with_binding)["result"]["tools"]
                  if tool["name"] == "local_ai_goal")
    assert schema["additionalProperties"] is False
    assert schema["properties"]["expected_root"] == {"type": "string", "const": str(tmp_path / "repo")}
    assert set(schema["properties"]["action"]["enum"]) == set(pipe_broker._GOAL_ACTION_FIELDS)


def test_hub_goal_handler_uses_fixed_tokenless_routes(tmp_path):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, {key.lower(): value for key, value in self.headers.items()}, payload))
            data = json.dumps({"success": True, "task": {"task_id": payload.get("task_id")}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    metadata = {
        "ai.opencode/sessionID": "ses_123",
        "ai.opencode/clientInstanceID": "a" * 32,
    }
    try:
        handler = pipe_broker.make_hub_goal_handler(
            hub_port=server.server_port, goal_root=str(tmp_path / "repo"),
        )
        fence = {"fencing_token": 1}
        actions = [
            ("create", {"contract": {}, "idempotency_key": "create-key"}),
            ("get", {"session_id": "ses_123"}),
            ("claim", {}),
            ("checkpoint", {"session_id": "ses_123", "checkpoint": {},
                             "expected_revision": "a" * 64, "idempotency_key": "checkpoint-key",
                             "attempt_fence": fence}),
            ("resume", {"session_id": "ses_123", "reason": "resume", "attempt_fence": fence,
                        "expected_binding": {"goal": "goal", "session_id": "ses_123"},
                        "expected_root": str(tmp_path / "repo"), "expected_criteria": ["verified"],
                        "idempotency_key": "resume-host-route"}),
            ("transition", {"session_id": "ses_123", "status": "cancelled", "reason": "cancel",
                             "expected_binding": {"goal": "goal", "session_id": "ses_123"},
                             "attempt_fence": fence}),
            ("complete", {"expected_criteria": ["verified"],
                           "expected_binding": {"goal": "goal", "session_id": "ses_123"},
                           "attempt_fence": fence}),
            ("completion", {"session_id": "ses_123"}),
            ("project_command", {"session_id": "ses_123", "alias": "verify",
                                 "request_id": "b" * 32, "attempt_fence": fence}),
            ("native_receipt", {"criterion": "verified", "command_id": "command-1"}),
        ]
        for action, fields in actions:
            result = handler(action=action, arguments={
                "action": action, "root": str(tmp_path / "repo"), "task_id": "task_123", **fields,
            }, metadata=metadata)
            assert result["success"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert [item[0] for item in received] == [
        *(["/api/agent-state/tasks"] * 7),
        *(["/api/agent-state/verification"] * 3),
    ]
    assert received[0][2]["context"]["session_id"] == "ses_123"
    assert received[2][2]["owner"] == "opencode-local"
    assert received[2][2]["session_id"] == "ses_123"
    assert received[2][2]["client_instance_id"] == "a" * 32
    assert received[3][2]["session_id"] == "ses_123"
    assert received[4][2]["session_id"] == "ses_123"
    assert received[5][2]["session_id"] == "ses_123"
    assert received[7][2]["session_id"] == "ses_123"
    assert received[8][2]["session_id"] == "ses_123"
    assert "request_id" not in received[8][2]
    assert received[8][1]["x-localai-request-id"] == "b" * 32
    assert all("authorization" not in item[1] for item in received)


def test_hub_goal_handler_preserves_known_postcommit_mutation_on_http_500(tmp_path):
    response_body = json.dumps({
        "success": False,
        "error_code": "task_plan_checkpoint_sync_failed",
        "mutation_applied": True,
        "terminal": True,
        "retryable": False,
        "reconciliation_required": True,
    }).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response_body)))
            self.end_headers()
            self.wfile.write(response_body)

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        handler = pipe_broker.make_hub_goal_handler(
            hub_port=server.server_port, goal_root=str(tmp_path / "repo"), actor="opencode-local",
        )
        result = handler(
            action="resume",
            arguments={
                "action": "resume", "root": str(tmp_path / "repo"), "task_id": "task-123",
                "session_id": "ses_123", "reason": "recover", "attempt_fence": {"fencing_token": 1},
                "expected_binding": {"goal": "goal", "session_id": "ses_123"},
                "expected_root": str(tmp_path / "repo"), "expected_criteria": ["verified"],
                "idempotency_key": "resume-postcommit",
            },
            metadata={
                "ai.opencode/sessionID": "ses_123",
                "ai.opencode/clientInstanceID": "a" * 32,
            },
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert result["mutation_applied"] is True
    assert result["retryable"] is False
    assert result["reconciliation_required"] is True
    assert result["outcome_unknown"] is False


def test_mcp_pipe_answers_legacy_ping_without_tool_dispatch():
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 8, "method": "ping", "params": {},
    })
    status, content_type, body = pipe_broker.handle_hub_mcp_request(
        request, status_handler=lambda: pytest.fail("ping must not dispatch a Hub tool"),
    )

    assert status == 200
    assert content_type == "application/json"
    assert json.loads(body) == {"jsonrpc": "2.0", "id": 8, "result": {}}


def test_mcp_pipe_negotiates_current_opencode_protocol_version():
    dispatch = getattr(pipe_broker, "handle_hub_mcp_request", None)
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 19, "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "opencode", "version": "2.2.5"},
        },
    })
    status, _, body = dispatch(request)
    assert status == 200
    assert json.loads(body)["result"]["protocolVersion"] == "2025-11-25"


@pytest.mark.parametrize("raw_request", [
    b"GET /api/opencode/mcp HTTP/1.1\r\n\r\n",
    b"POST /api/opencode/mcp/other HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
    b"POST /api/opencode/mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
])
def test_mcp_pipe_dispatch_rejects_other_http_routes(raw_request):
    dispatch = getattr(pipe_broker, "handle_hub_mcp_request", None)
    assert callable(dispatch)
    with pytest.raises(ValueError):
        dispatch(raw_request, status_handler=lambda: pytest.fail("unexpected status dispatch"))


def test_mcp_pipe_dispatch_never_calls_status_for_other_tools():
    dispatch = getattr(pipe_broker, "handle_hub_mcp_request", None)
    assert callable(dispatch)
    called = []
    request = _mcp_pipe_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "local_ai_repo", "arguments": {"action": "search", "query": "private"}},
    })
    _, _, body = dispatch(request, status_handler=lambda: called.append(True))
    result = json.loads(body)
    assert result["id"] == 4
    assert result["result"]["isError"] is True
    assert called == []
    with pytest.raises(ValueError, match="duplicate"):
        parse_hub_chat_request(
            b"POST /api/chat/completions HTTP/1.1\r\n"
            b"Content-Length: 0\r\nContent-Length: 0\r\n\r\n"
        )
    with pytest.raises(ValueError, match="length"):
        parse_hub_chat_request(
            b"POST /api/chat/completions HTTP/1.1\r\n"
            b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}x"
        )


def test_hub_forwarder_uses_fixed_tokenless_loopback_route():
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["path"] = self.path
            observed["host"] = self.headers.get("Host")
            observed["authorization"] = self.headers.get("Authorization")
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

    def serve_once():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise BrokenPipeError(109, "The pipe has been ended.")
        listener._stop_event.set()

    listener.serve_once = serve_once
    pipe_broker.WindowsOpenCodePipeListener.serve_forever(listener)

    assert calls == 2
    assert listener._serve_error is None


def test_pipe_listener_stops_on_unknown_server_error():
    from types import SimpleNamespace

    listener = SimpleNamespace(_serve_error=None, _stop_event=threading.Event())
    error = ValueError("invalid pipe protocol")
    listener.serve_once = lambda: (_ for _ in ()).throw(error)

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
