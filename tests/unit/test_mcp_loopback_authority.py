import asyncio

import pytest

from local_ai_hub.mcp_http import _LoopbackOnly


@pytest.mark.parametrize("peer,headers,allowed", [
    ("127.0.0.1", [(b"host", b"127.0.0.1:1234")], True),
    ("::1", [(b"host", b"[::1]:1234"), (b"origin", b"http://localhost:3000")], True),
    ("127.0.0.1", [(b"host", b"attacker.example:1234")], False),
    ("127.0.0.1", [(b"host", b"localhost:1234"), (b"origin", b"https://attacker.example")], False),
    ("127.0.0.1", [(b"host", b"localhost"), (b"origin", b"null")], False),
    ("127.0.0.1", [(b"host", b"localhost"), (b"host", b"attacker.example")], False),
    ("127.0.0.1", [(b"host", b"localhost@attacker.example")], False),
    ("127.0.0.1", [(b"host", b"localhost"), (b"origin", b"http://localhost/path")], False),
    ("192.0.2.1", [(b"host", b"localhost")], False),
])
def test_loopback_listener_rejects_rebinding(peer, headers, allowed):
    calls, messages = [], []

    async def app(scope, receive, send):
        calls.append(scope)

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "client": (peer, 1234), "headers": headers}
    asyncio.run(_LoopbackOnly(app)(scope, receive, send))
    assert bool(calls) is allowed
    if not allowed:
        assert messages[0]["status"] == 403
