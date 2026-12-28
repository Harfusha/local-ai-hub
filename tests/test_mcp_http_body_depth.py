"""Bounded sessioned MCP HTTP parser must not fail the ASGI request."""
from __future__ import annotations

import json
import sys

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from local_ai_hub.mcp_http import _DisconnectCancellation


@pytest.fixture
def transport():
    received = []

    async def endpoint(request):
        body = await request.body()
        received.append(body)
        return JSONResponse({"received_bytes": len(body)})

    sdk = Starlette(routes=[Route("/mcp", endpoint, methods=["POST"])])
    middleware = _DisconnectCancellation(sdk)
    client = TestClient(middleware, raise_server_exceptions=False)
    try:
        yield client, middleware, received
    finally:
        client.close()


def deep_message():
    # CPython 3.12 also has a separate C-stack recursion guard.
    depth = max(10_000, sys.getrecursionlimit() + 100)
    return (b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":' +
            b'[' * depth + b'0' + b']' * depth + b'}')


def test_sessioned_deep_json_returns_typed_parse_error_without_sdk_dispatch(transport):
    client, middleware, received = transport
    body = deep_message()
    assert len(body) < middleware._MAX_BODY_BYTES
    # Prove this fixture crosses the actual stdlib parser recursion boundary.
    with pytest.raises(RecursionError):
        json.loads(body)
    response = client.post("/mcp", content=body, headers={"Mcp-Session-Id": "fixture"})
    assert response.status_code == 400
    assert response.json() == {"jsonrpc": "2.0", "id": None,
                               "error": {"code": -32700, "message": "JSON request exceeds supported nesting"}}
    assert received == [] and middleware._active_requests == set()
    # The malformed request cannot poison subsequent active-ID handling.
    valid = b'{"jsonrpc":"2.0","id":7,"method":"tools/list","params":{}}'
    assert client.post("/mcp", content=valid, headers={"Mcp-Session-Id": "fixture"}).status_code == 200
    assert received == [valid] and middleware._active_requests == set()


@pytest.mark.parametrize("body", [
    b'{"jsonrpc":"2.0","id":7,"method":"tools/list","params":{}}',
    b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"fixture","arguments":{}}}',
    b'{"jsonrpc":',
])
def test_sessioned_shallow_json_keeps_original_sdk_parse_and_dispatch_boundary(transport, body):
    client, middleware, received = transport
    response = client.post("/mcp", content=body, headers={"Mcp-Session-Id": "fixture"})
    assert response.status_code == 200 and received == [body]
    assert response.json()["received_bytes"] == len(body)
    assert middleware._active_requests == set()


def test_sessionless_parse_remains_the_sdk_boundary(transport):
    client, middleware, received = transport
    body = deep_message()
    response = client.post("/mcp", content=body)
    assert response.status_code == 200 and received == [body]
    assert middleware._active_requests == set()


def test_sessioned_body_limit_still_rejects_before_sdk(transport):
    client, middleware, received = transport
    response = client.post("/mcp", content=b"a" * (middleware._MAX_BODY_BYTES + 1),
                           headers={"Mcp-Session-Id": "fixture"})
    assert response.status_code == 413 and received == []
    assert middleware._active_requests == set()


def test_real_sdk_session_survives_typed_deep_json_rejection():
    from mcp.server.fastmcp import FastMCP
    from local_ai_hub.mcp_http import create_app

    server = FastMCP("depth-fixture")

    @server.tool()
    def fixture_ping() -> str:
        raise AssertionError("no synthetic tool should be invoked")

    app = create_app(server=server)
    headers = {"Accept": "application/json, text/event-stream"}
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "depth-test", "version": "1"}}}
    with TestClient(app, raise_server_exceptions=False,
                    base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        response = client.post("/mcp", headers=headers, json=init)
        assert response.status_code == 200
        headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        response = client.post("/mcp", headers={**headers, "Content-Type": "application/json"},
                               content=deep_message())
        assert response.status_code == 400
        assert response.json()["error"]["code"] == -32700
        assert response.json()["id"] is None
        response = client.post("/mcp", headers=headers,
                               json={"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}})
        assert response.status_code == 200
        assert {tool["name"] for tool in response.json()["result"]["tools"]} == {"fixture_ping"}

