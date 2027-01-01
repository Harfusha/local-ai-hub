"""Shared loopback MCP streamable HTTP application."""

from __future__ import annotations

import ipaddress
import asyncio
import json
import logging
import socket
import threading
import time
from urllib.parse import urlsplit

from starlette.responses import JSONResponse


class _LoopbackOnly:
    def __init__(self, app):
        self.app = app

    @staticmethod
    def _local_authority(value: str, *, origin: bool = False) -> bool:
        try:
            parsed = urlsplit(value if origin else "//" + value)
            port = parsed.port
            return (bool(value) and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                    and parsed.username is None and parsed.password is None
                    and (port is None or 0 < port <= 65535)
                    and not parsed.path and not parsed.query and not parsed.fragment
                    and (parsed.scheme in {"http", "https"} if origin else not parsed.scheme))
        except ValueError:
            return False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            peer = scope.get("client")
            loopback = bool(peer) and ipaddress.ip_address(peer[0]).is_loopback
        except ValueError:
            loopback = False
        headers = scope.get("headers", [])
        hosts = [v for k, v in headers if k.lower() == b"host"]
        origins = [v for k, v in headers if k.lower() == b"origin"]
        try:
            valid_host = len(hosts) == 1 and self._local_authority(hosts[0].decode("ascii"))
            valid_origin = not origins or (len(origins) == 1 and self._local_authority(origins[0].decode("ascii"), origin=True))
        except UnicodeDecodeError:
            valid_host = valid_origin = False
        if not loopback or not valid_host or not valid_origin:
            await JSONResponse({"error": "forbidden"}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


class _DisconnectCancellation:
    """Bound MCP POST bodies, guard active stream IDs and relay tool disconnects."""

    _MAX_BODY_BYTES = 4 * 1024 * 1024

    def __init__(self, app):
        self.app = app
        # The SDK's streamable HTTP transport indexes its response streams
        # by str(request_id) within each MCP session. A second request with
        # that active key must never replace the first stream.
        self._active_requests: set[tuple[bytes, str]] = set()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/mcp":
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers", [])
        sessions = [v for k, v in headers if k.lower() == b"mcp-session-id"]
        if len(sessions) > 1:
            await JSONResponse({"error": "ambiguous MCP session header"}, status_code=400)(scope, receive, send)
            return
        if not any(sessions):
            # Initialization has no existing response-stream namespace.
            # The required SDK already bounds its body; forward the original
            # receive channel without a second copy or JSON parse.
            await self.app(scope, receive, send)
            return

        # Sessioned requests already need bounded inspection for the active
        # ID fence and disconnect cancellation. Keep the same 4 MiB limit.
        buffer = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if len(buffer) + len(chunk) > self._MAX_BODY_BYTES:
                await JSONResponse({"error": "request too large"}, status_code=413)(scope, receive, send)
                return
            buffer.extend(chunk)
            if not event.get("more_body", False):
                break
        body = bytes(buffer)
        del buffer
        try:
            message = json.loads(body)
        except RecursionError:
            # The bounded byte size does not bound JSON nesting. This parser
            # has not established a request ID or a valid message to replay.
            await JSONResponse({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": "JSON request exceeds supported nesting"},
            }, status_code=400)(scope, receive, send)
            return
        except (ValueError, UnicodeError):
            message = None
        method = message.get("method") if isinstance(message, dict) and message.get("jsonrpc") == "2.0" else None
        request_id = message.get("id") if isinstance(method, str) else None
        valid_request_id = isinstance(request_id, (str, int)) and not isinstance(request_id, bool)
        active_key = (sessions[0], str(request_id)) if len(sessions) == 1 and sessions[0] and valid_request_id else None
        if active_key is not None:
            if active_key in self._active_requests:
                # A conflict is local to this active session/key. Do not send
                # a cancellation or a second message into the SDK, and do
                # not disturb the original call's response stream.
                await JSONResponse({
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32600, "message": "request ID already active in this MCP session"},
                }, status_code=409)(scope, receive, send)
                return
            self._active_requests.add(active_key)

        delivered = False
        watch_disconnect = active_key is not None and method == "tools/call"

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            if not watch_disconnect:
                return await receive()
            # The separate watcher is the only reader of the real receive
            # channel while a tool call is in progress.
            await asyncio.Future()

        try:
            if not watch_disconnect:
                await self.app(scope, replay, send)
                return

            cancel_notified = False

            async def notify_cancel(reason):
                nonlocal cancel_notified
                if cancel_notified:
                    return
                cancel_notified = True
                cancel_body = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/cancelled",
                        "params": {"requestId": request_id, "reason": reason},
                    },
                    separators=(",", ":"),
                ).encode()
                cancel_scope = dict(scope)
                cancel_scope["headers"] = [(k, v) for k, v in headers if k.lower() != b"content-length"] + [
                    (b"content-length", str(len(cancel_body)).encode())]
                sent = False

                async def cancel_receive():
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": cancel_body, "more_body": False}
                    await asyncio.Future()

                async def discard(_message):
                    pass

                try:
                    await asyncio.wait_for(self.app(cancel_scope, cancel_receive, discard), timeout=2)
                except Exception:
                    # Notification is best effort. Preserve the request's original
                    # cancellation or disconnect and always run local cleanup.
                    logging.getLogger(__name__).warning("MCP cancellation notification failed", exc_info=True)

            # ASGI callables return Awaitable, which may be a Future rather than
            # a coroutine. ensure_future accepts both forms.
            task = None
            disconnected = None
            try:
                task = asyncio.ensure_future(self.app(scope, replay, send))
                disconnected = asyncio.ensure_future(receive())
                done, _ = await asyncio.wait((task, disconnected), return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    await task
                    return
                if disconnected.result()["type"] != "http.disconnect":
                    await task
                    return
                await notify_cancel("HTTP client disconnected")
            except asyncio.CancelledError:
                if task is not None and not task.done():
                    await notify_cancel("HTTP request cancelled")
                raise
            finally:
                if disconnected is not None:
                    disconnected.cancel()
                if task is not None and not task.done():
                    task.cancel()
                pending = [future for future in (task, disconnected) if future is not None]
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
        finally:
            if active_key is not None:
                self._active_requests.discard(active_key)


class HTTPMCPDependencyError(RuntimeError):
    """The installed SDK cannot enforce the HTTP transport contract."""


def create_app(*, server=None):
    """Expose the same MCP tools without creating a server for every client."""
    prepare_transport = None
    if server is None:
        from .mcp_transport_identity import shared_http_bootstrap

        with shared_http_bootstrap():
            from . import mcp_server

        server = mcp_server.mcp
        prepare_transport = mcp_server.prepare_shared_http_transport

    # An import-safe placeholder can exist when a transitive SDK dependency
    # failed to load. Do not switch a client to HTTP before checking it.
    if getattr(server, "settings", None) is None or not callable(getattr(server, "streamable_http_app", None)):
        raise HTTPMCPDependencyError("HTTP MCP requires mcp>=1.29.0 and its runtime dependencies")
    if prepare_transport is not None:
        prepare_transport()
    server.settings.stateless_http = False
    server.settings.json_response = True
    app = server.streamable_http_app()
    try:
        sdk_limit = getattr(server.session_manager, "max_request_body_size", None)
    except (AttributeError, RuntimeError):
        sdk_limit = None
    if type(sdk_limit) is not int or not 0 < sdk_limit <= _DisconnectCancellation._MAX_BODY_BYTES:
        # Do not expose a listener using an old or misconfigured runtime that
        # lacks the required SDK's sessionless body bound.
        raise HTTPMCPDependencyError("HTTP MCP requires mcp>=1.29.0 with a bounded Streamable HTTP request body")
    app.add_middleware(_DisconnectCancellation)
    app.add_middleware(_LoopbackOnly)
    return app


class HTTPMCPService:
    """Own one loopback listener and its bounded server thread."""

    def __init__(self, *, port: int, server=None):
        if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
            raise ValueError("port must be an integer between 0 and 65535")
        self.app = create_app(server=server)
        self.port = port
        self._runner = None
        self._thread = None
        self._listener = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, *, timeout: float = 5.0) -> None:
        import uvicorn

        if self._thread is not None:
            raise RuntimeError("HTTP MCP service has already been started")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", self.port))
            listener.listen(128)
            self.port = listener.getsockname()[1]
            self._listener = listener
            # Long-lived MCP streams must not hold service shutdown indefinitely.
            runner = uvicorn.Server(uvicorn.Config(self.app, log_config=None, log_level="warning",
                                                   lifespan="on", timeout_graceful_shutdown=2))
            self._runner = runner
            thread = threading.Thread(target=runner.run, kwargs={"sockets": [listener]},
                                      name="local-ai-mcp-http", daemon=True)
            self._thread = thread
            thread.start()
            deadline = time.monotonic() + max(0.0, timeout)
            while thread.is_alive() and not runner.started and time.monotonic() < deadline:
                thread.join(timeout=min(0.02, max(0.0, deadline - time.monotonic())))
            if not runner.started:
                self.stop(timeout=timeout)
                raise RuntimeError("HTTP MCP service did not start")
        except BaseException:
            listener.close()
            raise

    def stop(self, *, timeout: float = 5.0) -> None:
        if self._runner is not None:
            self._runner.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, timeout))
            if self._thread.is_alive():
                raise TimeoutError("HTTP MCP service did not stop")
        if self._listener is not None:
            self._listener.close()
