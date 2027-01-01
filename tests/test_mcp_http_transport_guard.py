"""In-memory MCP SDK transport ownership; no live Hub or listener."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from local_ai_hub.mcp_http import _DisconnectCancellation, create_app


def test_disconnect_guard_accepts_asgi_futures():
    async def run():
        loop = asyncio.get_running_loop()
        body = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call"}).encode()
        response = loop.create_future()
        response.set_result(None)
        request = loop.create_future()
        request.set_result({"type": "http.request", "body": body, "more_body": False})
        disconnected = loop.create_future()
        def receive():
            nonlocal request
            if request is not None:
                current, request = request, None
                return current
            return disconnected

        def sdk(scope, receive, send):
            return response

        async def send(_message):
            pass

        scope = {"type": "http", "method": "POST", "path": "/mcp",
                 "headers": [(b"mcp-session-id", b"fixture")]}
        guard = _DisconnectCancellation(sdk)
        await asyncio.wait_for(guard(scope, receive, send), 1)
        assert not guard._active_requests
        assert disconnected.cancelled()

    asyncio.run(run())


def test_synchronous_receive_error_cleans_up_started_asgi_task():
    async def run():
        body = json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/call"}).encode()
        calls = 0
        request = asyncio.get_running_loop().create_future()
        request.set_result({"type": "http.request", "body": body, "more_body": False})

        def receive():
            nonlocal calls
            calls += 1
            if calls == 1:
                return request
            raise RuntimeError("receive failed")

        async def sdk(scope, receive, send):
            await asyncio.Future()

        async def send(_message):
            pass

        scope = {"type": "http", "method": "POST", "path": "/mcp",
                 "headers": [(b"mcp-session-id", b"fixture")]}
        guard = _DisconnectCancellation(sdk)
        with pytest.raises(RuntimeError, match="receive failed"):
            await guard(scope, receive, send)
        await asyncio.sleep(0)
        pending = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        assert not pending
        assert not guard._active_requests

    asyncio.run(run())


def test_excessively_nested_json_is_rejected_without_dispatch():
    async def run():
        async def sdk(scope, receive, send):
            pytest.fail("Malformed request reached SDK")

        body = b"[" * 10000 + b"]" * 10000
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {"type": "http", "method": "POST", "path": "/mcp",
                 "headers": [(b"mcp-session-id", b"fixture")]}
        guard = _DisconnectCancellation(sdk)
        await guard(scope, receive, send)
        assert messages[0]["status"] == 400
        assert json.loads(messages[1]["body"])["error"]["code"] == -32700
        assert not guard._active_requests

    asyncio.run(run())


def test_asgi_cancellation_notifies_sdk_for_active_tool():
    async def run():
        started, notified = asyncio.Event(), asyncio.Event()
        async def sdk(scope, receive, send):
            event = await receive()
            message = json.loads(event["body"])
            if message["method"] == "notifications/cancelled":
                assert message["params"]["requestId"] == 7
                notified.set()
                return
            started.set()
            await asyncio.Future()

        body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call"}).encode()
        first = True
        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.Future()

        async def send(_message):
            pass

        scope = {"type": "http", "method": "POST", "path": "/mcp",
                 "headers": [(b"mcp-session-id", b"fixture")]}
        guard = _DisconnectCancellation(sdk)
        request = asyncio.create_task(guard(scope, receive, send))
        await asyncio.wait_for(started.wait(), 1)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert notified.is_set()
        assert not guard._active_requests

    asyncio.run(run())


@pytest.mark.parametrize("disconnect", [False, True])
def test_cancel_notification_timeout_preserves_request_cleanup(monkeypatch, disconnect):
    async def run():
        started, disconnected, cleaned = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original_wait_for = asyncio.wait_for

        async def short_wait_for(awaitable, timeout):
            return await original_wait_for(awaitable, 0.02 if timeout == 2 else timeout)

        monkeypatch.setattr(asyncio, "wait_for", short_wait_for)

        async def sdk(scope, receive, send):
            event = await receive()
            message = json.loads(event["body"])
            if message["method"] == "notifications/cancelled":
                await asyncio.Future()
            started.set()
            try:
                await asyncio.Future()
            finally:
                cleaned.set()

        body = json.dumps({"jsonrpc": "2.0", "id": 8, "method": "tools/call"}).encode()
        first = True

        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(_message):
            pass

        scope = {"type": "http", "method": "POST", "path": "/mcp",
                 "headers": [(b"mcp-session-id", b"fixture")]}
        guard = _DisconnectCancellation(sdk)
        request = asyncio.create_task(guard(scope, receive, send))
        await started.wait()
        if disconnect:
            disconnected.set()
            await request
        else:
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
        assert cleaned.is_set()
        assert not guard._active_requests

    asyncio.run(run())


HEADERS = {"Accept": "application/json, text/event-stream"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-03-26", "capabilities": {},
    "clientInfo": {"name": "fixture", "version": "1"},
}}


@asynccontextmanager
async def _transport(server):
    app = create_app(server=server)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            yield client


async def _session(client):
    response = await client.post("/mcp", headers=HEADERS, json=INIT)
    assert response.status_code == 200
    return {**HEADERS, "Mcp-Session-Id": response.headers["mcp-session-id"]}


def _call(client, headers, request_id, key):
    return client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
        "params": {"name": "wait", "arguments": {"key": key}},
    })


def _result(response, expected_id, expected_key):
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == expected_id
    assert type(payload["id"]) is type(expected_id)
    assert payload["result"]["structuredContent"]["result"] == expected_key


async def _finish(tasks):
    done, pending = await asyncio.wait(tasks, timeout=1)
    for task in pending:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("duplicate", [7, "7"])
def test_same_session_duplicate_active_transport_key_cannot_replace_original(duplicate):
    async def run():
        server = FastMCP("fixture")
        started = {key: asyncio.Event() for key in ("first", "duplicate")}
        release = asyncio.Event()

        @server.tool()
        async def wait(key: str) -> str:
            started[key].set()
            await release.wait()
            return key

        async with _transport(server) as client:
            headers = await _session(client)
            first = asyncio.create_task(_call(client, headers, 7, "first"))
            other = None
            try:
                await asyncio.wait_for(started["first"].wait(), 1)
                other = asyncio.create_task(_call(client, headers, duplicate, "duplicate"))
                response = await asyncio.wait_for(asyncio.shield(other), 1)
                assert response.status_code == 409
                body = response.json()
                assert body["id"] == duplicate and type(body["id"]) is type(duplicate)
                assert body["error"]["code"] == -32600
                assert not started["duplicate"].is_set()
                assert not first.done()
                release.set()
                _result(await asyncio.wait_for(first, 1), 7, "first")
            finally:
                release.set()
                await _finish([task for task in (first, other) if task is not None])

    asyncio.run(run())


def test_independent_sessions_reuse_same_id_and_completed_slot_is_released():
    async def run():
        server = FastMCP("fixture")
        started = {key: asyncio.Event() for key in ("a", "b", "later")}
        release = asyncio.Event()

        @server.tool()
        async def wait(key: str) -> str:
            started[key].set()
            await release.wait()
            return key

        async with _transport(server) as client:
            session_a, session_b = await _session(client), await _session(client)
            assert session_a["Mcp-Session-Id"] != session_b["Mcp-Session-Id"]
            a = asyncio.create_task(_call(client, session_a, 7, "a"))
            b = asyncio.create_task(_call(client, session_b, 7, "b"))
            try:
                await asyncio.wait_for(started["a"].wait(), 1)
                await asyncio.wait_for(started["b"].wait(), 1)
                release.set()
                _result(await asyncio.wait_for(a, 1), 7, "a")
                _result(await asyncio.wait_for(b, 1), 7, "b")
                # Preserve the SDK's existing completed-ID reuse behavior.
                _result(await _call(client, session_a, 7, "later"), 7, "later")
            finally:
                release.set()
                await _finish([a, b])

    asyncio.run(run())


def test_cancel_notification_is_not_blocked_by_active_id_guard():
    async def run():
        server = FastMCP("fixture")
        started = {key: asyncio.Event() for key in ("a", "b")}
        cancelled = {key: asyncio.Event() for key in ("a", "b")}
        release = asyncio.Event()

        @server.tool()
        async def wait(key: str) -> str:
            started[key].set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled[key].set()
                raise
            return key

        async with _transport(server) as client:
            a_headers, b_headers = await _session(client), await _session(client)
            a = asyncio.create_task(_call(client, a_headers, 7, "a"))
            b = asyncio.create_task(_call(client, b_headers, 7, "b"))
            try:
                await asyncio.wait_for(started["a"].wait(), 1)
                await asyncio.wait_for(started["b"].wait(), 1)
                response = await client.post("/mcp", headers=a_headers, json={
                    "jsonrpc": "2.0", "method": "notifications/cancelled",
                    "params": {"requestId": 7, "reason": "fixture"},
                })
                assert response.status_code == 202
                await asyncio.wait_for(cancelled["a"].wait(), 1)
                assert not cancelled["b"].is_set() and not b.done()
                release.set()
                _result(await asyncio.wait_for(b, 1), 7, "b")
            finally:
                release.set()
                await _finish([a, b])

    asyncio.run(run())


def test_sessionless_initialize_over_limit_is_rejected_before_sdk_dispatch():
    async def run():
        server = FastMCP("fixture")
        async with _transport(server) as client:
            oversized = {**INIT, "params": {**INIT["params"], "clientInfo": {
                "name": "fixture", "version": "x" * (4 * 1024 * 1024),
            }}}
            response = await client.post("/mcp", headers=HEADERS, json=oversized)
            assert response.status_code == 413
            assert "mcp-session-id" not in response.headers
            # A normal subsequent initialize still works.
            await _session(client)

    asyncio.run(run())


def test_duplicate_session_header_is_rejected_without_using_either_identity():
    async def run():
        server = FastMCP("fixture")
        calls = []

        @server.tool()
        async def wait(key: str) -> str:
            calls.append(key)
            return key

        async with _transport(server) as client:
            a_headers, b_headers = await _session(client), await _session(client)
            response = await client.post("/mcp", headers=[
                *HEADERS.items(), ("Mcp-Session-Id", a_headers["Mcp-Session-Id"]),
                ("Mcp-Session-Id", b_headers["Mcp-Session-Id"]),
            ], json={
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "wait", "arguments": {"key": "fixture"}},
            })
            assert response.status_code == 400
            assert calls == []
            _result(await _call(client, a_headers, 7, "a"), 7, "a")
            assert calls == ["a"]

    asyncio.run(run())


def _scope(session=None):
    headers = [] if session is None else [(b"mcp-session-id", session)]
    return {"type": "http", "method": "POST", "path": "/mcp", "headers": headers}


def _body_events(chunks):
    pending = list(chunks)

    async def receive():
        if pending:
            return {"type": "http.request", "body": pending.pop(0), "more_body": bool(pending)}
        await asyncio.Future()

    return receive


async def _send_to(messages, message):
    messages.append(message)


def test_sessioned_body_limit_is_exact_across_chunks():
    async def run():
        bodies = []

        async def app(scope, receive, send):
            event = await receive()
            bodies.append(event["body"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}", "more_body": False})

        guard = _DisconnectCancellation(app)
        guard._MAX_BODY_BYTES = 8
        for session in (b"fixture-session",):
            sent = []
            await guard(_scope(session), _body_events([b"abc", b"defgh"]), lambda message: _send_to(sent, message))
            assert sent[0]["status"] == 200 and bodies[-1] == b"abcdefgh"
            sent.clear()
            before = len(bodies)
            await guard(_scope(session), _body_events([b"abc", b"defghi"]), lambda message: _send_to(sent, message))
            assert sent[0]["status"] == 413
            assert len(bodies) == before

    asyncio.run(run())


def test_active_non_tool_request_uses_same_transport_key_fence():
    async def run():
        calls = []
        started = asyncio.Event()
        release = asyncio.Event()

        async def app(scope, receive, send):
            event = await receive()
            calls.append(json.loads(event["body"]))
            if len(calls) == 1:
                started.set()
                await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}", "more_body": False})

        guard = _DisconnectCancellation(app)
        raw = json.dumps({"jsonrpc": "2.0", "id": 8, "method": "tools/list"}).encode()
        first_messages, second_messages = [], []
        first = asyncio.create_task(guard(_scope(b"fixture-session"), _body_events([raw]), lambda message: _send_to(first_messages, message)))
        try:
            await asyncio.wait_for(started.wait(), 1)
            await guard(_scope(b"fixture-session"), _body_events([raw]), lambda message: _send_to(second_messages, message))
            assert second_messages[0]["status"] == 409
            assert len(calls) == 1
            release.set()
            await asyncio.wait_for(first, 1)
            assert first_messages[0]["status"] == 200
        finally:
            release.set()
            await _finish([first])

    asyncio.run(run())


def test_disconnect_relay_preserves_exact_session_and_typed_request_id_and_cleans_slot():
    async def run():
        started = asyncio.Event()
        calls, cancelled = [], []

        async def app(scope, receive, send):
            event = await receive()
            payload = json.loads(event["body"])
            calls.append((scope["headers"], payload))
            if payload["method"] == "notifications/cancelled":
                return
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.append(payload["id"])
                raise

        guard = _DisconnectCancellation(app)
        raw = json.dumps({"jsonrpc": "2.0", "id": "7", "method": "tools/call", "params": {}}).encode()
        first = True

        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": raw, "more_body": False}
            await started.wait()
            return {"type": "http.disconnect"}

        sent = []
        await asyncio.wait_for(guard(_scope(b"fixture-session"), receive, lambda message: _send_to(sent, message)), 1)
        assert len(calls) == 2
        assert (b"mcp-session-id", b"fixture-session") in calls[1][0]
        assert calls[1][1]["params"]["requestId"] == "7"
        assert type(calls[1][1]["params"]["requestId"]) is str
        assert cancelled == ["7"]
        assert not getattr(guard, "_active_requests", set())

    asyncio.run(run())


def test_sdk_capped_sessionless_post_delegates_original_stream_without_copy():
    async def run():
        events = []

        async def app(scope, receive, send):
            events.append(await receive())
            events.append(await receive())
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}", "more_body": False})

        guard = _DisconnectCancellation(app)
        sent = []
        await guard(_scope(), _body_events([b"abc", b"def"]), lambda message: _send_to(sent, message))
        assert [event["body"] for event in events] == [b"abc", b"def"]
        assert [event["more_body"] for event in events] == [True, False]
        assert sent[0]["status"] == 200

    asyncio.run(run())


def test_http_app_refuses_unbounded_sdk_transport_instead_of_legacy_fallback():
    class FakeServer:
        settings = type("Settings", (), {})()
        session_manager = type("SessionManager", (), {"max_request_body_size": None})()

        def streamable_http_app(self):
            from starlette.applications import Starlette
            return Starlette()

    with pytest.raises(RuntimeError, match="mcp>=1.29.0"):
        create_app(server=FakeServer())
