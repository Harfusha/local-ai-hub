import asyncio
import socket
import threading
import time

from local_ai_hub import mcp_http


def test_shutdown_bounds_open_stream(monkeypatch):
    streaming = threading.Event()

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                await send({"type": message["type"] + ".complete"})
                if message["type"] == "lifespan.shutdown":
                    return
        else:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ready", "more_body": True})
            streaming.set()
            await asyncio.sleep(60)

    monkeypatch.setattr(mcp_http, "create_app", lambda **kwargs: app)
    service = mcp_http.HTTPMCPService(port=0)
    service.start()
    try:
        with socket.create_connection(("127.0.0.1", service.port), timeout=3) as client:
            client.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            assert streaming.wait(3)
            started = time.monotonic()
            service.stop(timeout=5)
            assert not service.running
            assert time.monotonic() - started < 5
    finally:
        if service.running:
            service.stop(timeout=5)
