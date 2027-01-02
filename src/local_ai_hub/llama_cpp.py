"""Optional loopback llama.cpp SYCL adapter for Ollama-shaped Hub calls.

This adapter translates inference requests for explicitly mapped models when a
configured loopback llama.cpp server is healthy. Managed server installation
and process lifecycle live in :mod:`llama_cpp_runtime`.
"""

from __future__ import annotations

from .managed_routes import loopback_url, managed_model_names, managed_model_scope, managed_cuda_admission, require_non_vulkan_model_backend

import base64
import binascii
import ipaddress
import json
import math
import queue
import select
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from http.client import HTTPConnection, HTTPResponse
from io import BytesIO
from typing import Any, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, getproxies, proxy_bypass, urlopen
from .json_utils import dumps as json_dumps
from .inference_route import required_inference_device
from .llm_context_recovery import fit_recovered_context, memory_allocation_error
from .execution_admission import admit_transport, capability_rejection, installed_policy, measured_usage, model_input_tokens
from .monotonic_deadline import current_deadline
from .request_budget import BudgetExceededError, current_execution_budget

_ORIGINAL_URLOPEN = urlopen

# Connection and upload are short transport phases. Model loading and inference
# retain the caller's separate overall response deadline.
_HTTP_CONNECT_TIMEOUT_SECONDS = 10.0
_HTTP_WRITE_TIMEOUT_SECONDS = 30.0


class _TransportPhaseTimeout(TimeoutError):
    def __init__(self, phase: str):
        self.phase = phase
        super().__init__(f"HTTP {phase} phase timed out")

_MODEL_LOAD_FAILED: ContextVar[bool] = ContextVar("llama_model_load_failed", default=False)
_MODEL_PREPARATION_DEFER: ContextVar[str | None] = ContextVar("llama_model_preparation_defer", default=None)
_MANAGED_ROUTE_SEND_STATE: ContextVar[dict[str, bool] | None] = ContextVar(
    "lah_managed_route_send_state", default=None,
)


_MANAGED_VISION_PROOF: ContextVar[dict[str, Any] | None] = ContextVar("lah_managed_vision_proof", default=None)


def current_managed_vision_proof() -> dict[str, Any] | None:
    return _MANAGED_VISION_PROOF.get()


@contextmanager
def scoped_managed_vision_proof(proof: dict[str, Any] | None) -> Iterator[None]:
    token = _MANAGED_VISION_PROOF.set(proof)
    try:
        yield
    finally:
        _MANAGED_VISION_PROOF.reset(token)


def _response_socket(response: Any) -> Any | None:
    fp = getattr(response, "fp", None)
    raw = getattr(fp, "raw", None)
    return getattr(raw, "_sock", None) or getattr(fp, "_sock", None)


def _set_response_timeout(response: Any, timeout: float) -> None:
    """Clamp the next blocking stream read to the request's remaining budget."""
    sock = _response_socket(response)
    set_timeout = getattr(sock, "settimeout", None)
    if callable(set_timeout):
        try:
            set_timeout(max(0.001, float(timeout)))
        except (OSError, TypeError, ValueError):
            pass


class _InterruptibleSocketReader:
    """File-like socket reader that checks cancellation during response reads."""

    _POLL_SECONDS = 0.05

    def __init__(self, sock: Any, deadline: float, should_stop: Any | None):
        self._sock = sock
        self._deadline = float(deadline)
        self._should_stop = should_stop
        self._buffer = bytearray()
        self._eof = False
        self._closed = False

    def _receive(self) -> None:
        while not self._eof:
            if self._closed:
                raise ValueError("read from closed response")
            if _stop_requested(self._should_stop):
                raise InterruptedError("request cancelled")
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("request deadline expired")
            exceptional: list[Any]
            try:
                pending = getattr(self._sock, "pending", None)
                if pending is not None and pending() > 0:
                    readable, exceptional = [self._sock], []
                else:
                    readable, _, exceptional = select.select(
                        [self._sock], [], [self._sock], min(self._POLL_SECONDS, remaining),
                    )
            except (OSError, ValueError):
                if _stop_requested(self._should_stop):
                    raise InterruptedError("request cancelled")
                if time.monotonic() >= self._deadline:
                    raise TimeoutError("request deadline expired")
                raise
            if exceptional:
                if _stop_requested(self._should_stop):
                    raise InterruptedError("request cancelled")
                raise OSError("response socket became exceptional")
            if not readable:
                continue
            try:
                self._sock.settimeout(min(self._POLL_SECONDS, remaining))
                chunk = self._sock.recv(65_536)
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                if _stop_requested(self._should_stop):
                    raise InterruptedError("request cancelled")
                raise
            if not chunk:
                self._eof = True
                break
            self._buffer.extend(chunk)
            return

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        if size is None or size < 0:
            while not self._eof:
                self._receive()
            size = len(self._buffer)
        while len(self._buffer) < size and not self._eof:
            self._receive()
        take = min(size, len(self._buffer))
        value = bytes(self._buffer[:take])
        del self._buffer[:take]
        return value

    def read1(self, size: int = -1) -> bytes:
        """Return buffered bytes or at most one socket read, like HTTPResponse expects."""
        if size == 0:
            return b""
        if self._closed:
            raise ValueError("read from closed response")
        if not self._buffer and not self._eof:
            self._receive()
        if size is None or size < 0:
            size = len(self._buffer)
        take = min(size, len(self._buffer))
        value = bytes(self._buffer[:take])
        del self._buffer[:take]
        return value

    def peek(self, size: int = -1) -> bytes:
        """Return buffered response bytes without consuming them."""
        if self._closed:
            raise ValueError("peek from closed response")
        if not self._buffer and not self._eof:
            self._receive()
        if size is None or size < 0:
            return bytes(self._buffer)
        return bytes(self._buffer[:size])
    def readline(self, size: int = -1) -> bytes:
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                take = newline + 1
                if size >= 0:
                    take = min(take, size)
                break
            if size >= 0 and len(self._buffer) >= size:
                take = size
                break
            if self._eof:
                take = len(self._buffer)
                break
            self._receive()
        value = bytes(self._buffer[:take])
        del self._buffer[:take]
        return value

    def flush(self) -> None:
        """Satisfy HTTPResponse's file-like cleanup contract; reads are unbuffered."""

    def close(self) -> None:
        self._closed = True
        self._buffer.clear()


def _stop_requested(should_stop: Any | None) -> bool:
    if should_stop is None:
        return False
    try:
        return bool(should_stop())
    except Exception:
        # Cancellation authority is unavailable; fail closed instead of
        # continuing model lifecycle or request work.
        return True


_DNS_RESOLUTION_SLOTS = threading.BoundedSemaphore(4)


def _is_ip_literal(host: str) -> bool:
    clean = host.strip("[]")
    try:
        ipaddress.ip_address(clean)
        return True
    except (ValueError, TypeError):
        return False


def _resolve_interruptibly(host: str, port: int, remaining: Any) -> list[tuple[Any, ...]]:
    """Resolve a host without letting a stalled system resolver hold the request."""
    if _is_ip_literal(host):
        try:
            return socket.getaddrinfo(
                host, port, 0, socket.SOCK_STREAM, 0, socket.AI_NUMERICHOST,
            )
        except socket.gaierror:
            pass

    while not _DNS_RESOLUTION_SLOTS.acquire(timeout=min(0.025, remaining())):
        remaining()

    result: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def resolve() -> None:
        try:
            result.put((True, socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)))
        except Exception as exc:
            result.put((False, exc))
        finally:
            _DNS_RESOLUTION_SLOTS.release()

    resolver = threading.Thread(target=resolve, name="lah-dns", daemon=True)
    try:
        resolver.start()
    except Exception:
        _DNS_RESOLUTION_SLOTS.release()
        raise

    while True:
        try:
            resolved, value = result.get(timeout=min(0.025, remaining()))
        except queue.Empty:
            continue
        if resolved:
            if not isinstance(value, list):
                raise OSError("invalid DNS resolution result")
            return value
        if not isinstance(value, BaseException):
            raise OSError("invalid DNS resolution failure")
        raise value

def _tls_handshake_interruptibly(sock: ssl.SSLSocket, remaining: Any) -> None:
    """Complete TLS setup while honoring the request's cancellation and deadline."""
    sock.setblocking(False)
    while True:
        timeout = remaining()
        try:
            sock.do_handshake()
        except ssl.SSLWantReadError:
            _, _, exceptional = select.select([sock], [], [sock], min(0.025, timeout))
        except ssl.SSLWantWriteError:
            _, _, exceptional = select.select([], [sock], [sock], min(0.025, timeout))
        except (OSError, ValueError):
            remaining()
            raise
        else:
            sock.settimeout(remaining())
            return
        if exceptional:
            remaining()
            raise OSError("TLS handshake socket became exceptional")



def _http_proxy_for_url(parsed: Any) -> tuple[str, int, str | None] | None:
    """Return configured HTTP proxy host, port and optional Basic credentials."""
    host = parsed.hostname
    if proxy_bypass(host):
        return None
    if parsed.port is not None:
        authority = f"[{host}]:{parsed.port}" if ":" in host and not host.startswith("[") else f"{host}:{parsed.port}"
        if proxy_bypass(authority):
            return None
    configured = getproxies().get(parsed.scheme.lower())
    if not configured:
        return None
    proxy = urlsplit(configured if "://" in configured else f"http://{configured}")
    if proxy.scheme.lower() != "http" or not proxy.hostname:
        raise ValueError("interruptible transport requires an HTTP proxy URL")
    authorization = None
    if proxy.username is not None:
        credentials = f"{unquote(proxy.username)}:{unquote(proxy.password or '')}".encode("utf-8")
        authorization = "Basic " + base64.b64encode(credentials).decode("ascii")
    return proxy.hostname, proxy.port or 80, authorization


def _read_response_body(response: Any, deadline: float, should_stop: Any | None = None, *, max_bytes: int = 8 * 1024 * 1024) -> bytes:
    """Read metadata bodies in chunks while honoring cancellation and deadline."""
    read_chunk = getattr(response, "read1", None)
    if not callable(read_chunk):
        if _stop_requested(should_stop):
            raise InterruptedError("request cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request deadline expired")
        _set_response_timeout(response, remaining)
        raw = response.read(max_bytes + 1)
        if not isinstance(raw, bytes):
            raise ValueError("metadata response is not bytes")
        if len(raw) > max_bytes:
            raise ValueError("metadata response exceeds byte limit")
        if time.monotonic() >= deadline:
            raise TimeoutError("request deadline expired")
        return raw

    chunks: list[bytes] = []
    total = 0
    while True:
        if _stop_requested(should_stop):
            raise InterruptedError("request cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request deadline expired")
        _set_response_timeout(response, remaining)
        chunk = read_chunk(min(65536, max_bytes - total + 1))
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("metadata response exceeds byte limit")
        chunks.append(chunk)


@contextmanager
def _cancel_response_on_stop(response: Any, should_stop: Any | None, deadline: float | None = None) -> Iterator[None]:
    """Close a blocked response socket when cancelled or its deadline expires."""
    sock = _response_socket(response)
    if (should_stop is None and deadline is None) or sock is None or not (callable(getattr(sock, "shutdown", None)) or callable(getattr(sock, "close", None))):
        yield
        return

    done = threading.Event()

    def close_when_stopped() -> None:
        while not done.wait(0.05):
            if not _stop_requested(should_stop) and (deadline is None or time.monotonic() < deadline):
                continue
            try:
                shutdown = getattr(sock, "shutdown", None)
                if callable(shutdown):
                    shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                close = getattr(sock, "close", None)
                if callable(close):
                    close()
            except Exception:
                pass
            return

    monitor = threading.Thread(target=close_when_stopped, name="lah-stream-cancel", daemon=True)
    monitor.start()
    try:
        yield
    finally:
        done.set()
        monitor.join(timeout=0.2)


@contextmanager
def _open_interruptible_response(
    request: Request, deadline: float, should_stop: Any | None,
    before_send: Any | None = None, on_dispatch: Any | None = None,
    allow_redirects: bool = True,
) -> Iterator[Any]:
    """Open HTTP request with absolute-deadline and cancellation enforcement."""
    import urllib.request
    active_urlopen = urlopen if urlopen is not _ORIGINAL_URLOPEN else urllib.request.urlopen
    if active_urlopen is not _ORIGINAL_URLOPEN:
        if before_send is not None:
            raise _ManagedInferenceRouteViolation(request_sent=False)
        remaining_time = max(0.001, float(deadline) - time.monotonic())
        if callable(on_dispatch):
            on_dispatch(time.time())
        resp = active_urlopen(request, timeout=remaining_time)
        try:
            yield resp
        finally:
            if hasattr(resp, "close"):
                try:
                    resp.close()
                except Exception:
                    pass
        return

    current_url = request.full_url
    method = request.get_method()
    body = request.data
    headers = dict(request.header_items())

    def remaining() -> float:
        if _stop_requested(should_stop):
            raise InterruptedError("request cancelled")
        value = float(deadline) - time.monotonic()
        if value <= 0:
            raise TimeoutError("request deadline expired")
        return value

    for redirect_count in range(11):
        parsed = urlsplit(current_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("interruptible request requires an HTTP URL")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        proxy_info = _http_proxy_for_url(parsed)
        if before_send is not None and proxy_info is not None:
            raise _ManagedInferenceRouteViolation(request_sent=False)
        connect_host, connect_port = (proxy_info[0], proxy_info[1]) if proxy_info else (parsed.hostname, port)
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        connect_deadline = min(float(deadline), time.monotonic() + _HTTP_CONNECT_TIMEOUT_SECONDS)

        def connect_remaining() -> float:
            available = remaining()
            value = min(available, connect_deadline - time.monotonic())
            if value <= 0:
                raise _TransportPhaseTimeout("connect")
            return value

        connection = HTTPConnection(connect_host, connect_port, timeout=max(0.001, connect_remaining()))
        if proxy_info is not None and parsed.scheme == "https":
            tunnel_headers = {}
            if proxy_info[2]:
                tunnel_headers["Proxy-Authorization"] = proxy_info[2]
            connection.set_tunnel(parsed.hostname, port, headers=tunnel_headers)
        finished = threading.Event()
        monitor = threading.Thread(
            target=lambda: _interrupt_connection_when_stopped(connection, should_stop, deadline, finished),
            name="lah-open-cancel",
            daemon=True,
        )
        response = None
        opened = False
        phase = "connect"
        redirect_url = None
        monitor.start()
        try:
            connection.timeout = connect_remaining()
            _connect_interruptibly(connection, connect_remaining)
            if proxy_info is not None and parsed.scheme == "https":
                connection.sock.settimeout(connect_remaining())
                getattr(connection, "_tunnel")()
            if parsed.username is not None and not any(name.lower() == "authorization" for name in headers):
                credentials = f"{unquote(parsed.username)}:{unquote(parsed.password or '')}".encode("utf-8")
                headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode("ascii")
            if parsed.scheme == "https":
                connection.sock.settimeout(connect_remaining())
                tls_sock = ssl.create_default_context().wrap_socket(
                    connection.sock, server_hostname=parsed.hostname,
                    do_handshake_on_connect=False,
                )
                connection.sock = tls_sock
                _tls_handshake_interruptibly(tls_sock, connect_remaining)
            request_headers = dict(headers)
            request_target = target
            if proxy_info is not None and parsed.scheme == "http":
                host = parsed.hostname
                if ":" in host and not host.startswith("["):
                    host = f"[{host}]"
                authority = f"{host}:{parsed.port}" if parsed.port is not None else host
                request_headers.setdefault("Host", authority)
                if proxy_info[2]:
                    request_headers["Proxy-Authorization"] = proxy_info[2]
                request_target = urlunsplit((parsed.scheme, authority, parsed.path or "/", parsed.query, ""))
            elif proxy_info is not None:
                request_headers = {
                    key: value for key, value in request_headers.items()
                    if key.lower() != "proxy-authorization"
                }
            connection.sock.settimeout(min(remaining(), _HTTP_WRITE_TIMEOUT_SECONDS))
            if before_send is not None:
                before_send(current_url, connection.sock.getpeername())
            if callable(on_dispatch):
                on_dispatch(time.time())
            from .monotonic_deadline import current_resident_relevance_deadline
            relevance_deadline = current_resident_relevance_deadline()
            if relevance_deadline is not None:
                relevance_deadline.check("resident relevance HTTP write")
                connection.sock.settimeout(min(remaining(), relevance_deadline.remaining_seconds, _HTTP_WRITE_TIMEOUT_SECONDS))
            phase = "write"
            connection.request(method, request_target, body=body, headers=request_headers)
            phase = "response"
            connection.sock.settimeout(remaining())
            response = HTTPResponse(connection.sock, method=method)
            response.fp.close()
            setattr(response, "fp", _InterruptibleSocketReader(connection.sock, deadline, should_stop))
            response.begin()
            remaining()
            if response.status in {301, 302, 303, 307, 308} and response.getheader("Location"):
                if not allow_redirects:
                    raise HTTPError(current_url, response.status, "redirect refused", response.headers, BytesIO())
                redirect_url = urljoin(current_url, response.getheader("Location"))
            elif response.status >= 400:
                error_body = response.read(65_537)[:65_536]
                raise HTTPError(current_url, response.status, response.reason, response.headers, BytesIO(error_body))
            else:
                opened = True
        except Exception as exc:
            if _stop_requested(should_stop):
                raise InterruptedError("request cancelled") from exc
            if isinstance(exc, TimeoutError) and phase in {"connect", "write"}:
                if isinstance(exc, _TransportPhaseTimeout):
                    raise
                raise _TransportPhaseTimeout(phase) from exc
            try:
                remaining()
            except InterruptedError as cancelled:
                raise cancelled from exc
            except TimeoutError as expired:
                raise expired from exc
            raise
        finally:
            finished.set()
            monitor.join(timeout=0.2)
            if not opened:
                if response is not None:
                    response.close()
                connection.close()

        if redirect_url is not None:
            if redirect_count >= 10:
                raise HTTPError(current_url, response.status, "redirect limit exceeded", response.headers, BytesIO())
            next_origin = urlsplit(redirect_url)
            if (parsed.scheme.lower(), parsed.hostname.lower(), port) != (
                next_origin.scheme.lower(), (next_origin.hostname or "").lower(),
                next_origin.port or (443 if next_origin.scheme == "https" else 80),
            ):
                headers = {key: value for key, value in headers.items() if key.lower() not in {"authorization", "cookie"}}
            headers = {key: value for key, value in headers.items() if key.lower() != "host"}
            if (response.status in {301, 302} and method.upper() == "POST") or (
                response.status == 303 and method.upper() != "HEAD"
            ):
                method = "GET"
                body = None
                headers = {key: value for key, value in headers.items() if key.lower() not in {"content-length", "content-type", "transfer-encoding"}}
            current_url = redirect_url
            continue

        try:
            remaining()
            yield response
        finally:
            try:
                response.close()
            except Exception:
                pass
            connection.close()
        return


class _ManagedInferenceRouteViolation(RuntimeError):
    def __init__(self, *, request_sent: bool):
        super().__init__("managed CPU inference route identity changed")
        self.request_sent = bool(request_sent)


@contextmanager
def _open_managed_route_response(
    runtime: Any, request: Request, deadline: float, should_stop: Any | None,
    on_dispatch: Any | None = None,
) -> Iterator[Any]:
    """Keep the managed lifecycle locked and pin the connected socket to its owner."""
    required_device = required_inference_device()
    vision = current_managed_vision_proof()
    if vision is not None:
        # Never borrow CPU admission/kill authority. The scheduler has already
        # selected this exact native route; attest the connected peer before bytes.
        sent = False
        attempted = False
        def verified() -> bool:
            try:
                return (required_device is None and runtime is vision["runtime"]
                        and bool(vision["verify"]()))
            except Exception:
                return False
        def before_send(url: str, peer: Any) -> None:
            nonlocal sent, attempted
            if attempted:
                # Never resend image bytes after a redirect, even to the same URL.
                raise _ManagedInferenceRouteViolation(request_sent=sent)
            try:
                parsed = urlsplit(url)
                base = urlsplit(vision["url"])
                valid = (url == request.full_url and parsed.scheme == base.scheme == "http"
                         and parsed.hostname == base.hostname == "127.0.0.1"
                         and parsed.port == base.port and isinstance(peer, tuple)
                         and len(peer) >= 2 and peer[0] == "127.0.0.1" and int(peer[1]) == base.port
                         and verified())
            except (TypeError, ValueError, KeyError):
                valid = False
            if not valid or _stop_requested(should_stop) or time.monotonic() >= deadline:
                raise _ManagedInferenceRouteViolation(request_sent=sent)
            attempted = True
            if request.data is not None:
                sent = True
        if not verified():
            raise _ManagedInferenceRouteViolation(request_sent=False)
        try:
            with _open_interruptible_response(request, deadline, should_stop, before_send=before_send,
                                              **({"on_dispatch": on_dispatch} if callable(on_dispatch) else {})) as response:
                yield response
        except Exception as exc:
            if sent and not verified():
                raise _ManagedInferenceRouteViolation(request_sent=True) from exc
            raise
        if not verified():
            raise _ManagedInferenceRouteViolation(request_sent=sent)
        return
    if required_device is None:
        with _open_interruptible_response(
            request, deadline, should_stop,
            **({"on_dispatch": on_dispatch} if callable(on_dispatch) else {}),
        ) as response:
            yield response
        return
    shared_send_state = _MANAGED_ROUTE_SEND_STATE.get()
    send_state = shared_send_state if isinstance(shared_send_state, dict) else {"request_sent": False}
    guard_factory = getattr(runtime, "inference_route_guard", None)
    verify_endpoint = getattr(runtime, "verify_inference_endpoint", None)
    if required_device != "none" or not callable(guard_factory) or not callable(verify_endpoint):
        raise _ManagedInferenceRouteViolation(request_sent=bool(send_state.get("request_sent")))
    session: dict[str, Any] | None = None
    try:
        with guard_factory(required_device, deadline=deadline, should_stop=should_stop) as session:
            if not isinstance(session, dict):
                raise _ManagedInferenceRouteViolation(request_sent=False)

            def verify_before_send(url: str, peer: Any) -> None:
                identity = session.get("identity")
                if (not isinstance(identity, tuple)
                        or not verify_endpoint(identity, required_device, url, peer)):
                    raise _ManagedInferenceRouteViolation(
                        request_sent=bool(send_state.get("request_sent")),
                    )
                send_state["request_sent"] = True

            with _open_interruptible_response(
                request, deadline, should_stop, before_send=verify_before_send,
                **({"on_dispatch": on_dispatch} if callable(on_dispatch) else {}),
            ) as response:
                yield response
    except _ManagedInferenceRouteViolation as exc:
        if send_state.get("request_sent"):
            exc.request_sent = True
        raise
    except Exception as exc:
        if isinstance(session, dict) and send_state.get("request_sent") and not session.get("stable"):
            raise _ManagedInferenceRouteViolation(request_sent=True) from exc
        raise
    if not isinstance(session, dict) or not session.get("stable"):
        raise _ManagedInferenceRouteViolation(request_sent=bool(send_state.get("request_sent")))


def _connect_interruptibly(connection: HTTPConnection, remaining: Any) -> None:
    """Publish the socket before connect so the monitor can close it on stop."""
    last_error: OSError | None = None
    addresses = _resolve_interruptibly(connection.host, connection.port, remaining)
    for family, socktype, proto, _canonname, sockaddr in addresses:
        timeout = remaining()
        sock = socket.socket(family, socktype, proto)
        connection.sock = sock
        try:
            sock.settimeout(timeout)
            sock.connect(sockaddr)
            return
        except OSError as exc:
            last_error = exc
            connection.sock = None
            sock.close()
            remaining()
    if last_error is not None:
        raise last_error
    raise OSError("no address returned for HTTP host")


def _interrupt_connection_when_stopped(connection: Any, should_stop: Any, deadline: float, finished: threading.Event) -> None:
    while not finished.wait(0.025):
        cancelled = _stop_requested(should_stop)
        expired = time.monotonic() >= float(deadline)
        if not cancelled and not expired:
            continue
        sock = getattr(connection, "sock", None)
        if sock is None:
            # connect() may not have published its socket yet; keep watching so
            # a just-created socket cannot proceed to request headers unchecked.
            continue
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass
        return


def _loopback_url(value: Any) -> str:
    return loopback_url(value)


def _runner_memory_fields(detail: Any) -> dict[str, Any]:
    """Project b13584's measured per-device weight placement and allocation."""
    unknown = {
        "runner_memory_status": "unavailable",
        "runner_memory_effective_state": "unknown",
        "runner_memory_effective": None,
        "placement_observed": False,
        "placement_source": "unknown",
        "size_bytes": None,
        "vram_bytes": None,
        "cpu_bytes": None,
        "gpu_fraction": None,
        "cpu_offload_fraction": None,
        "context_length": None,
    }
    if not isinstance(detail, dict) or not isinstance(detail.get("memory"), dict):
        return unknown
    memory = detail["memory"]
    status = memory.get("status")
    if not isinstance(status, str) or status not in {"unmeasured", "measuring", "measured", "failed"}:
        status = "unknown"
    result: dict[str, Any] = {
        "runner_memory_status": status,
        "runner_memory_effective_state": "unknown",
        "runner_memory_effective": None,
        **{key: value for key, value in unknown.items() if key != "runner_memory_status"},
    }
    runner_status = detail.get("status")
    runner_status = runner_status.get("value") if isinstance(runner_status, dict) else None
    if runner_status != "loaded":
        result["runner_memory_effective_state"] = (
            "not_loaded" if isinstance(runner_status, str)
            and runner_status in {"loading", "unloaded", "sleeping"} else "invalid"
        )
        return result
    effective = memory.get("effective")
    if effective is None:
        return result
    if status != "measured" or not isinstance(effective, dict):
        result["runner_memory_effective_state"] = "invalid"
        return result
    context_length = effective.get("n_ctx")
    devices = effective.get("devices")
    if type(context_length) is not int or context_length <= 0 or not isinstance(devices, list) or not devices:
        result["runner_memory_effective_state"] = "invalid"
        return result
    projected: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in devices:
        if not isinstance(row, dict):
            result["runner_memory_effective_state"] = "invalid"
            return result
        kind, name = row.get("kind"), row.get("name")
        if not isinstance(kind, str) or kind not in {"device", "host"} or not isinstance(name, str) or not name.strip():
            result["runner_memory_effective_state"] = "invalid"
            return result
        name = name.strip()
        identity = (kind, name)
        if identity in seen:
            result["runner_memory_effective_state"] = "invalid"
            return result
        seen.add(identity)
        values: dict[str, int | None] = {}
        for key in ("model", "context", "compute"):
            value = row.get(key)
            if type(value) is not int or value < 0:
                result["runner_memory_effective_state"] = "invalid"
                return result
            values[key] = value
        total, free = row.get("total"), row.get("free")
        if kind == "device":
            if type(total) is not int or total <= 0 or type(free) is not int or not 0 <= free <= total:
                result["runner_memory_effective_state"] = "invalid"
                return result
        elif total is not None or free is not None:
            if ((total is not None and (type(total) is not int or total <= 0))
                    or (free is not None and (type(free) is not int or free < 0))
                    or (total is not None and free is not None and free > total)):
                result["runner_memory_effective_state"] = "invalid"
                return result
        projected.append({
            "kind": kind,
            "name": name,
            "total_bytes": total,
            "free_bytes": free,
            "model_bytes": values["model"],
            "context_bytes": values["context"],
            "compute_bytes": values["compute"],
        })
    result["runner_memory_effective_state"] = "observed"
    result["runner_memory_effective"] = {"context_length": context_length, "devices": projected}
    size_bytes = sum(row["model_bytes"] for row in projected)
    vram_bytes = sum(row["model_bytes"] for row in projected if row["kind"] == "device")
    cpu_bytes = sum(row["model_bytes"] for row in projected if row["kind"] == "host")
    if size_bytes > 0 and vram_bytes + cpu_bytes == size_bytes:
        result.update({
            "placement_observed": True,
            "placement_source": "runner_memory_effective",
            "size_bytes": size_bytes,
            "vram_bytes": vram_bytes,
            "cpu_bytes": cpu_bytes,
            "gpu_fraction": vram_bytes / size_bytes,
            "cpu_offload_fraction": cpu_bytes / size_bytes,
            "context_length": context_length,
        })
    return result


def measured_cuda_resident_bytes(row: dict[str, Any], context: int) -> int | None:
    """Only a complete observed allocation for one fixed CUDA0 context."""
    memory = row.get("runner_memory_effective")
    if (row.get("runner_memory_effective_state") != "observed" or row.get("placement_observed") is not True
            or type(context) is not int or row.get("context_length") != context
            or not isinstance(memory, dict) or memory.get("context_length") != context
            or not isinstance(memory.get("devices"), list)):
        return None
    devices = [item for item in memory["devices"] if isinstance(item, dict) and item.get("kind") == "device"]
    if len(devices) != 1 or devices[0].get("name") != "CUDA0":
        return None
    device = devices[0]
    raw_components = [device.get(key) for key in ("model_bytes", "context_bytes", "compute_bytes")]
    if any(type(value) is not int or value < 0 for value in raw_components):
        return None
    components = [value for value in raw_components if isinstance(value, int)]
    total, free = device.get("total_bytes"), device.get("free_bytes")
    if (len(components) != 3 or components[0] <= 0
            or type(total) is not int or type(free) is not int or not 0 <= free <= total
            or sum(components) > total - free):
        return None
    return sum(components)


class LlamaCppRouter:
    """Translate mapped Ollama chat/generate calls to local OpenAI-compatible APIs."""

    def __init__(self, config: dict[str, Any], managed_runtime: Any | None = None):
        require_non_vulkan_model_backend(config)
        self.config = config
        self.managed_runtime = managed_runtime
        self._generation_lock = threading.RLock()
        self._active_recoveries: dict[str, dict[str, Any]] = {}
        self._preprocessing_resident_bound: tuple[Any, ...] | None = None
        self.settings = config.get("llama_cpp", {}) if isinstance(config.get("llama_cpp", {}), dict) else {}
        self._health_lock = threading.Lock()
        self._health: dict[str, tuple[float, bool]] = {}
        self._models: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
        self._managed_cache_generation: dict[str, tuple[int, int]] = {}

    def _fixed_cuda_preprocessing(self) -> bool:
        # The trusted startup flag is a cheap immutable handle property, not a
        # runtime probe. A pinned credit continues to forbid reload on owner loss.
        return bool(self.config.get("_preprocessing_cuda") and (
            getattr(self, "_preprocessing_resident_bound", None) is not None
            or getattr(self.managed_runtime, "preprocessing_explicit_load_selected", lambda: False)()))

    def pin_preprocessing_residency(self, model: str, resident_bytes: int) -> bool:
        """Bind the once-measured allocation to the exact owned native generation."""
        selected = self._entry(model)
        managed = self.managed_runtime
        if (not self.config.get("_preprocessing_cuda") or selected is None or managed is None
                or type(resident_bytes) is not int or resident_bytes <= 0
                or not managed.preprocessing_explicit_load() or self.settings.get("parallel") != 1):
            return False
        entry, url = selected
        identity = managed.process_identity()
        if identity is None or type(entry.get("context_length")) is not int:
            return False
        self._preprocessing_resident_bound = (model, url, str(entry.get("served_model") or model),
                                              entry["context_length"], identity, resident_bytes)
        return True

    def clear_preprocessing_residency(self) -> None:
        self._preprocessing_resident_bound = None

    def refresh_owned_startup_cache(self) -> bool:
        """A newly verified managed listener cannot inherit its predecessor's URL cache."""
        read = getattr(self.managed_runtime, "owned_startup_generation", None)
        generation = read() if callable(read) else None
        if (not isinstance(generation, tuple) or len(generation) != 3
                or not isinstance(generation[0], str)
                or any(type(value) is not int or value <= 0 for value in generation[1:])):
            return False
        url, pid, birth = generation
        models = self.settings.get("models", {})
        if not isinstance(models, dict) or not any(isinstance(entry, dict)
                and isinstance(entry.get("url"), str) and entry["url"].rstrip("/") == url
                for entry in models.values()):
            return False
        with self._health_lock:
            if self._managed_cache_generation.get(url) == (pid, birth):
                return False
            self._managed_cache_generation[url] = (pid, birth)
            self._health.pop(url, None)
            self._models.pop(url, None)
            self._models.pop("__loaded_details__", None)
        return True

    def _hardware_allows(self) -> bool:
        mode = str(self.settings.get("mode", "auto")).strip().lower()
        if mode == "off":
            return False
        if mode == "on":
            return True
        # Auto mode is external-only, not hardware-gated: a loopback endpoint
        # explicitly present in config is the operator's provider choice.
        return mode == "auto"

    def hardware_enabled(self) -> bool:
        """Expose whether this adapter can serve routes on the current host."""
        return self._hardware_allows()

    def _entry(self, model: str) -> tuple[dict[str, Any], str] | None:
        if not self._hardware_allows():
            return None
        if managed_model_scope(self.settings) and model not in managed_model_names(self.settings):
            return None
        models = self.settings.get("models", {})
        raw = models.get(str(model or "").strip()) if isinstance(models, dict) else None
        if not isinstance(raw, dict):
            return None
        url = _loopback_url(raw.get("url"))
        if not url:
            return None
        recovery = None if self._fixed_cuda_preprocessing() else self._valid_recovery_entry(str(model).strip())
        return dict(recovery or raw), url

    def _valid_recovery_entry(self, model: str) -> dict[str, Any] | None:
        configured_models = self.settings.get("models", {})
        configured = configured_models.get(model) if isinstance(configured_models, dict) else None
        if not isinstance(configured, dict):
            return None
        alias = str(configured.get("served_model") or model)
        entry = self._active_recoveries.get(model)
        if entry is not None and entry.get("recovery_original_alias") != alias:
            return None
        if entry is None:
            entry = next((candidate for candidate in self._active_recoveries.copy().values()
                          if candidate.get("recovery_original_alias") == alias), None)
        if entry is None or self.managed_runtime is None:
            return None
        prepared = self.managed_runtime.recovery_entry(model)
        if prepared is None or prepared.get("served_model") != entry.get("served_model"):
            return None
        return entry

    def recovery_alias_for_model(self, model: str) -> str | None:
        direct = self._valid_recovery_entry(model)
        if direct is not None:
            return str(direct["served_model"])
        for logical, entry in self._active_recoveries.copy().items():
            if model in {logical, entry.get("recovery_original_alias")} and self._valid_recovery_entry(logical) is not None:
                return str(entry["served_model"])
        return None

    def inventory_route_matches(self, name: str, served: str, url: str) -> bool:
        """Bind an inventory alias to its configured endpoint and active preset."""
        models = self.settings.get("models", {})
        if not isinstance(models, dict):
            return False
        matches = []
        for logical, entry in models.items():
            if not isinstance(entry, dict) or name not in {logical, str(entry.get("served_model") or logical)}:
                continue
            if managed_model_scope(self.settings) and logical not in managed_model_names(self.settings):
                continue
            # Unloading a configured resident does not require the hardware to
            # remain eligible for a new load.
            active = self._valid_recovery_entry(str(logical)) or entry
            if _loopback_url(entry.get("url")) == url and str(active.get("served_model") or logical) == served:
                matches.append(logical)
        return bool(matches)

    @contextmanager
    def _managed_slot(self, deadline: float, should_stop: Any | None) -> Iterator[bool]:
        if self.managed_runtime is None:
            yield time.monotonic() < deadline and not _stop_requested(should_stop)
            return
        acquired = False
        try:
            while time.monotonic() < deadline and not _stop_requested(should_stop):
                if self._generation_lock.acquire(timeout=min(0.05, max(0.001, deadline - time.monotonic()))):
                    acquired = True
                    break
            yield acquired
        finally:
            if acquired:
                self._generation_lock.release()

    def supports_model(self, model: str) -> bool:
        if managed_model_scope(self.settings) and model not in managed_model_names(self.settings):
            return False
        models = self.settings.get("models", {})
        return isinstance(models, dict) and isinstance(models.get(str(model or "").strip()), dict)

    def cpu_route_device_for_model(self, model: str) -> str | None:
        """Return CPU only for an explicitly selected managed route with CPU-only starts."""
        ollama = self.config.get("ollama", {})
        if (not isinstance(ollama, dict) or ollama.get("enabled") is True
                or str(self.settings.get("mode", "auto")).strip().lower() != "on"
                or self.settings.get("managed_with_ollama") is True
                or self.managed_runtime is None):
            return None
        selected = self._entry(model)
        port_and_url = getattr(self.managed_runtime, "_port_and_url", None)
        if selected is None or not callable(port_and_url):
            return None
        try:
            route_url = urlsplit(selected[1])
            managed_port, _managed_url = port_and_url()
            if (route_url.scheme != "http" or route_url.hostname != "127.0.0.1"
                    or (route_url.port or 80) != int(managed_port)):
                return None
        except (TypeError, ValueError, OSError):
            return None
        resolver = getattr(self.managed_runtime, "guaranteed_cpu_device", None)
        return "none" if callable(resolver) and resolver() == "none" else None

    def _required_route_matches_device(self, model: str, required_device: str | None) -> bool:
        """Match a scheduler device requirement against the exact configured route."""
        if required_device is None:
            return True
        if required_device == "none":
            return self.cpu_route_device_for_model(model) == "none"
        if required_device not in {"CUDA0", "SYCL0"}:
            return False
        selected = self._entry(model)
        managed = self.managed_runtime
        port_and_url = getattr(managed, "_port_and_url", None)
        current_device = getattr(managed, "current_device", None)
        if selected is None or not callable(port_and_url) or not callable(current_device):
            return False
        try:
            _port, managed_url = port_and_url()
            route_url = str(selected[1]).rstrip("/")
            if route_url != str(managed_url).rstrip("/"):
                return False
            return bool(current_device() == required_device)
        except (OSError, ValueError, TypeError, RuntimeError):
            return False

    def cpu_memory_estimate_for_model(
        self, model: str, context_tokens: int, *, deadline: float | None = None,
    ) -> dict[str, int] | None:
        if self.cpu_route_device_for_model(model) != "none":
            return None
        estimate = getattr(self.managed_runtime, "cpu_memory_estimate", None)
        return estimate(model, context_tokens, deadline=deadline) if callable(estimate) else None

    def adaptive_moe_fit_for_model(self, model: str, *, task_strategy: str | None = None) -> bool:
        """Expose fit only for this exact managed CUDA route and model entry."""
        ollama = self.config.get("ollama", {})
        if (not isinstance(ollama, dict) or ollama.get("enabled") is True
                or str(self.settings.get("mode", "auto")).strip().lower() != "on"
                or self.settings.get("managed_with_ollama") is True or self.managed_runtime is None):
            return False
        selected = self._entry(model)
        resolver = getattr(self.managed_runtime, "adaptive_moe_fit_for_model", None)
        port_and_url = getattr(self.managed_runtime, "_port_and_url", None)
        if selected is None or not callable(resolver) or not callable(port_and_url):
            return False
        try:
            route_url = urlsplit(selected[1])
            managed_port, _managed_url = port_and_url()
            if (route_url.scheme != "http" or route_url.hostname != "127.0.0.1"
                    or (route_url.port or 80) != int(managed_port)):
                return False
        except (TypeError, ValueError, OSError):
            return False
        try:
            return resolver(model) is True
        except Exception:
            return False

    def moe_replan_reserve_mib(self, model: str) -> int | None:
        """Allow owned CUDA fit or an explicitly enabled managed RAM cache."""
        automatic = self.adaptive_moe_fit_for_model(model)
        cache_plan = self._owned_moe_cache_plan(model)
        if not automatic and cache_plan is None:
            return None
        selected = self._entry(model)
        if selected is None:
            return None
        entry = selected[0]
        reserve = entry.get("moe_vram_reserve_mib", 2048)
        if ((entry.get("fit") == "off" and cache_plan is None) or type(reserve) is not int or reserve <= 0
                or type(entry.get("context_length")) is not int or entry["context_length"] <= 0
                or (entry.get("n_cpu_moe") is not None and entry.get("moe_cache_mib") is not None
                    and cache_plan is None)):
            return None
        return reserve

    def _owned_moe_cache_plan(self, model: str) -> dict[str, Any] | None:
        if (self.managed_runtime is None or self.settings.get("mode") != "on"
                or not managed_cuda_admission(self.settings)
                or self.settings.get("managed_with_ollama") is True
                or self.config.get("ollama", {}).get("enabled") is True):
            return None
        selected = self._entry(model)
        if selected is None or not self._owned_exclusive_inventory_route(selected[1]):
            return None
        plan = getattr(self.managed_runtime, "_moe_ram_cache_plan", None)
        if (not isinstance(plan, dict) or plan.get("capability_status") != "supported"
                or type(plan.get("effective_mib")) is not int
                or type(plan.get("requested_mib")) is not int or plan["requested_mib"] <= 0):
            return None
        return dict(plan) if plan["effective_mib"] >= 0 else None

    def moe_ram_replan_budget(self, model: str) -> dict[str, Any] | None:
        return self._owned_moe_cache_plan(model)

    def moe_gpu_replan_enabled(self, model: str) -> bool:
        return self.adaptive_moe_fit_for_model(model)

    def _healthy(
        self,
        url: str,
        timeout: float,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> bool:
        now = time.monotonic()
        request_deadline = now + max(0.001, float(timeout))
        if deadline is not None:
            request_deadline = min(request_deadline, float(deadline))
        if request_deadline <= now or _stop_requested(should_stop):
            return False
        with self._health_lock:
            generation = self._managed_cache_generation.get(url)
            cached = self._health.get(url)
            if cached and now - cached[0] < 1.0:
                return cached[1]
        healthy = False
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        host = parsed.hostname or "127.0.0.1"
        try:
            with socket.create_connection((host, port), timeout=0.04):
                pass
        except OSError:
            if _stop_requested(should_stop) or time.monotonic() >= request_deadline:
                return False
            with self._health_lock:
                if self._managed_cache_generation.get(url) == generation:
                    self._health[url] = (time.monotonic(), False)
            return False
        try:
            req = Request(f"{url}/health", headers={"Accept": "application/json"})
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                return False
            with _open_managed_route_response(self.managed_runtime, req, request_deadline, should_stop) as response, _cancel_response_on_stop(response, should_stop, request_deadline):
                healthy = 200 <= int(getattr(response, "status", 200)) < 300
        except Exception:
            healthy = False
        # A timed-out or cancelled probe says nothing about endpoint health.
        # Do not cache it: the next bounded caller must be able to retry.
        if _stop_requested(should_stop) or time.monotonic() >= request_deadline:
            return False
        with self._health_lock:
            if self._managed_cache_generation.get(url) != generation:
                return False
            self._health[url] = (time.monotonic(), healthy)
        return healthy

    def _model_info(
        self,
        url: str,
        timeout: float = 0.8,
        should_stop: Any | None = None,
        deadline: float | None = None,
        *,
        force_refresh: bool = False,
        strict: bool = False,
    ) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        request_deadline = now + min(max(0.001, float(timeout)), 1.0)
        if deadline is not None:
            request_deadline = min(request_deadline, float(deadline))
        if request_deadline <= now or _stop_requested(should_stop):
            if strict:
                raise TimeoutError("llama.cpp model inventory deadline expired")
            return {}
        with self._health_lock:
            generation = self._managed_cache_generation.get(url)
            cached = self._models.get(url)
            if not force_refresh and cached and now - cached[0] < 1.0:
                return cached[1]
        result: dict[str, dict[str, Any]] = {}
        try:
            req = Request(f"{url}/models", headers={"Accept": "application/json"})
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                if strict:
                    raise TimeoutError("llama.cpp model inventory deadline expired")
                return {}
            with _open_managed_route_response(self.managed_runtime, req, request_deadline, should_stop) as response, _cancel_response_on_stop(response, should_stop, request_deadline):
                body = json.loads(_read_response_body(response, request_deadline, should_stop).decode("utf-8", errors="replace") or "{}")
            rows = body.get("data") if isinstance(body, dict) else None
            if not isinstance(rows, list):
                if strict:
                    raise ValueError("llama.cpp model inventory response is incomplete")
                return {}
            else:
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
                        if strict:
                            raise ValueError("llama.cpp model inventory contains an invalid model row")
                        return {}
                    identity = row["id"].strip()
                    if identity in result:
                        if strict:
                            raise ValueError("llama.cpp model inventory contains a duplicate model identity")
                        return {}
                    result[identity] = row
        except TimeoutError:
            if strict:
                raise
            return {}
        except Exception as exc:
            if strict:
                raise RuntimeError("llama.cpp model inventory unavailable") from exc
            # An unsuccessful probe is not a complete empty inventory. In
            # particular, strict ownership checks must never reuse it.
            return {}
        if _stop_requested(should_stop) or time.monotonic() >= request_deadline:
            if strict:
                raise TimeoutError("llama.cpp model inventory deadline expired")
            return {}
        with self._health_lock:
            if self._managed_cache_generation.get(url) != generation:
                if strict:
                    raise RuntimeError("llama.cpp model inventory generation changed")
                return {}
            self._models[url] = (time.monotonic(), result)
        return result

    def ready_for_model(
        self,
        model: str,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> bool:
        selected = self._entry(model)
        if not selected:
            return False
        entry, url = selected
        if not self._healthy(url, 0.6, should_stop=should_stop, deadline=deadline):
            return False
        alias = str(entry.get("served_model") or model)
        return alias in self._model_info(url, should_stop=should_stop, deadline=deadline)

    @staticmethod
    def model_preparation_defer_reason() -> str | None:
        return _MODEL_PREPARATION_DEFER.get()

    def ensure_model(
        self, model: str, timeout: float | None = None, should_stop: Any | None = None,
        *, deadline: float | None = None, resident_only: bool = False,
    ) -> bool:
        _MODEL_PREPARATION_DEFER.set(None)
        required_device = required_inference_device()
        if not self._required_route_matches_device(model, required_device):
            _MODEL_PREPARATION_DEFER.set("route_identity_pending")
            return False
        # Model loading has its own configured budget. The caller's deadline
        # still bounds it, including time spent waiting for the managed slot.
        duration = float(timeout if timeout is not None else self.settings.get("model_load_timeout_seconds", 60.0))
        if not math.isfinite(duration) or (deadline is not None and not math.isfinite(float(deadline))):
            raise ValueError("model load timeout and deadline must be finite")
        limit = time.monotonic() + max(0.05, duration)
        if deadline is not None:
            limit = min(limit, float(deadline))
        with self._managed_slot(limit, should_stop) as acquired:
            if not acquired:
                _MODEL_PREPARATION_DEFER.set("route_admission_pending")
                return False
            return self._ensure_model_once(model, duration, should_stop, deadline=limit,
                                            **({"resident_only": True} if resident_only else {}))

    def _ensure_model_once(
        self,
        model: str,
        timeout: float | None = None,
        should_stop: Any | None = None,
        *,
        deadline: float | None = None, resident_only: bool = False,
    ) -> bool:
        def stopped() -> bool:
            return _stop_requested(should_stop)

        if stopped():
            _MODEL_PREPARATION_DEFER.set("route_admission_pending")
            return False
        selected = self._entry(model)
        if not selected:
            return False
        required_device = required_inference_device()
        if not self._required_route_matches_device(model, required_device):
            return False
        entry, url = selected
        total_timeout = max(0.05, float(timeout if timeout is not None else self.settings.get("model_load_timeout_seconds", 60.0)))
        if not math.isfinite(total_timeout):
            raise ValueError("model load timeout must be finite")
        started = time.monotonic()
        deadline = min(started + total_timeout, float(deadline)) if deadline is not None else started + total_timeout

        def remaining() -> float:
            return max(0.0, deadline - time.monotonic())

        budget = remaining()
        if budget <= 0 or not self._healthy(url, min(budget, 0.6), should_stop=should_stop, deadline=deadline):
            _MODEL_PREPARATION_DEFER.set("route_health_pending")
            return False
        alias = str(entry.get("served_model") or model)
        budget = remaining()
        if budget <= 0:
            _MODEL_PREPARATION_DEFER.set("route_admission_pending")
            return False
        # Reuse the existing short generation-bound inventory cache; a fixed
        # router cannot auto-load even if eviction races this readiness check.
        models = self._model_info(url, timeout=min(budget, 0.8), should_stop=should_stop, deadline=deadline)
        if alias not in models:
            _MODEL_PREPARATION_DEFER.set("route_inventory_pending")
            return False
        row = models[alias]
        status = row.get("status", {}) if isinstance(row.get("status"), dict) else {}
        state = str(status.get("value", "")).lower()
        if state == "loaded":
            proof = getattr(self, "_preprocessing_resident_bound", None) if resident_only else None
            context = entry.get("context_length")
            managed = self.managed_runtime
            if proof is not None and (managed is None or type(context) is not int or proof != (model, url, alias, context,
                    managed.process_identity(), measured_cuda_resident_bytes(
                        _runner_memory_fields(row), context))
                    or self.settings.get("parallel") != 1):
                _MODEL_PREPARATION_DEFER.set("resident_preprocessing_unavailable")
                return False
            return True
        if resident_only:
            _MODEL_PREPARATION_DEFER.set("resident_preprocessing_unavailable")
            return False
        if state != "loading":
            try:
                budget = remaining()
                if budget <= 0 or stopped():
                    _MODEL_PREPARATION_DEFER.set("route_admission_pending")
                    return False
                body = json_dumps({"model": alias}).encode("utf-8")
                req = Request(f"{url}/models/load", data=body, headers={"Content-Type": "application/json"})
                with _open_managed_route_response(self.managed_runtime, req, deadline, should_stop) as response, _cancel_response_on_stop(response, should_stop, deadline):
                    loaded = json.loads(_read_response_body(response, deadline, should_stop).decode("utf-8", errors="replace") or "{}")
                if isinstance(loaded, dict) and loaded.get("success") is False:
                    _MODEL_LOAD_FAILED.set(True)
                    return False
            except Exception:
                return False
        while remaining() > 0:
            if stopped():
                return False
            budget = remaining()
            if budget <= 0:
                break
            self._models.pop(url, None)
            current = self._model_info(
                url, timeout=min(budget, 0.8), should_stop=should_stop, deadline=deadline,
            ).get(alias, {})
            current_status = current.get("status", {}) if isinstance(current.get("status"), dict) else {}
            value = str(current_status.get("value", "")).lower()
            if value == "loaded":
                return True
            if current_status.get("failed"):
                _MODEL_LOAD_FAILED.set(True)
                return False
            time.sleep(min(0.25, remaining()))
        return False

    def available_models(
        self,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> list[str]:
        models = self.settings.get("models", {})
        if not isinstance(models, dict) or not self._hardware_allows():
            return []
        available: list[str] = []
        for model, entry in models.items():
            if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
                break
            if not isinstance(entry, dict):
                continue
            selected = self._entry(str(model))
            if selected and self._healthy(selected[1], 0.6, should_stop=should_stop, deadline=deadline):
                alias = str(selected[0].get("served_model") or model)
                if alias in self._model_info(selected[1], should_stop=should_stop, deadline=deadline):
                    available.append(str(model))
        return available

    def is_online(self) -> bool:
        return bool(self.available_models())

    def loaded_model_details(
        self,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        if not force_refresh:
            now = time.monotonic()
            if now - self._models.get("__loaded_details__", (0.0, {}))[0] < 1.0:
                cached = self._models.get("__loaded_details__", (0.0, {}))[1]
                if isinstance(cached, list):
                    return list(cached)
        inventory = self.loaded_model_inventory(
            should_stop=should_stop, deadline=deadline, force_refresh=force_refresh,
        )
        if inventory["complete"] is not True:
            raise RuntimeError("llama.cpp loaded-model inventory is incomplete")
        rows = inventory["models"]
        if inventory.get("dormant_endpoints"):
            # Never carry a not-started witness over to the next inventory
            # request; the listener may start immediately after observation.
            self._models.pop("__loaded_details__", None)
        else:
            self._models["__loaded_details__"] = (time.monotonic(), rows)
        return list(rows)

    def _owned_exclusive_inventory_route(self, url: str) -> tuple[tuple[int, int], tuple[tuple[str, str], ...]] | None:
        """Only attest the exact owned managed listener and its configured preset pairs."""
        managed = self.managed_runtime
        if managed is None:
            return None
        try:
            port, pairs = managed._configured_routes()
            if type(port) is not int or url != f"http://127.0.0.1:{port}":
                return None
            identity = managed.process_identity()
            if identity is None:
                sibling_identity = getattr(managed, "supervisor_inventory_identity", None)
                identity = sibling_identity(url) if callable(sibling_identity) else None
            if (not isinstance(identity, tuple) or len(identity) != 2
                    or any(type(value) is not int or value <= 0 for value in identity)):
                return None
            return identity, tuple(pairs)
        except (AttributeError, OSError, TypeError, ValueError, RuntimeError):
            return None

    def model_digest(self, model: str, *, force_refresh: bool = False) -> str | None:
        """Read the verified installed preset identity without starting a runner."""
        reader = getattr(self.managed_runtime, "verified_preset_model_digest", None)
        return reader(model) if callable(reader) else None

    def _launched_inventory_digest(self, url: str, served: str, logical: str) -> str | None:
        owner = self._owned_exclusive_inventory_route(url)
        reader = getattr(self.managed_runtime, "launched_model_digest", None)
        if owner is None or (served, logical) not in owner[1] or not callable(reader):
            return None
        digest = reader(logical)
        return digest if self._owned_exclusive_inventory_route(url) == owner else None

    def loaded_model_inventory(
        self,
        *,
        should_stop: Any | None = None,
        deadline: float | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        models = self.settings.get("models", {})
        mode = str(self.settings.get("mode", "auto")).strip().lower()
        if mode == "off" or not models:
            return {"complete": True, "backend_available": False, "backends": {}, "models": [],
                    "errors": {}, "endpoint_status": {}, "endpoints": {}}
        if not isinstance(models, dict):
            return {"complete": False, "models": [], "errors": {"configuration": "invalid model map"}, "endpoint_status": {}, "endpoints": {}}
        if managed_model_scope(self.settings):
            names = managed_model_names(self.settings)
            if not names or any(name not in models for name in names):
                return {"complete": False, "models": [], "errors": {"configuration": "invalid managed model"}, "endpoint_status": {}, "endpoints": {}}
            models = {name: models[name] for name in names}

        by_endpoint: dict[str, list[str]] = {}
        errors: dict[str, str] = {}
        endpoint_status: dict[str, str] = {}
        endpoint_status_by_url: dict[str, str] = {}
        for model, entry in models.items():
            selected = self._entry(str(model))
            if selected is None:
                errors[str(model)] = "configured endpoint unavailable"
                endpoint_status[str(model)] = "unknown"
                continue
            by_endpoint.setdefault(selected[1], []).append(str(model))
            endpoint_status_by_url[selected[1]] = "unknown"

        rows: list[dict[str, Any]] = []
        dormant_endpoints: dict[str, float] = {}
        lazy_managed = self.settings.get("lazy_load_models") is True
        backend = "llama.cpp-sycl"
        if self.managed_runtime is not None and not lazy_managed:
            try:
                device = str(self.managed_runtime.status().get("mode", ""))
            except Exception:
                device = ""
            backend = ("llama.cpp-openvino-npu" if device == "OPENVINO2" else
                       "llama.cpp-cuda" if device.startswith("CUDA") else
                       "llama.cpp-vulkan" if device.startswith("Vulkan") or self.settings.get("backend") == "vulkan" else
                       "llama.cpp-cpu" if device == "none" else "llama.cpp-sycl")
        runner_resize_capabilities = None if lazy_managed else self._managed_runner_resize_capabilities()
        managed_cuda = managed_cuda_admission(self.settings)
        ollama = self.config.get("ollama", {})
        exclusive_managed = (not managed_cuda and mode == "on" and self.managed_runtime is not None
                             and isinstance(ollama, dict) and ollama.get("enabled") is not True
                             and self.settings.get("managed_with_ollama") is not True)
        for url, configured_names in by_endpoint.items():
            if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
                for name in configured_names:
                    errors[name] = "inventory cancelled or deadline exceeded"
                    endpoint_status[name] = "unknown"
                continue
            try:
                if lazy_managed:
                    managed = self.managed_runtime
                    check_route = getattr(managed, "lazy_inventory_endpoint", None)
                    observe_dormant = getattr(managed, "dormant_inventory_observed_at", None)
                    names = tuple(configured_names)
                    if (managed is None or not callable(check_route) or not check_route(url, names)
                            or not callable(observe_dormant)):
                        raise ValueError("lazy managed inventory route is not exact")
                    # A pending router transition must not be reported as
                    # dormant. Use a nonblocking, request-local observation.
                    if not self._generation_lock.acquire(blocking=False):
                        raise RuntimeError("lazy managed inventory transition in progress")
                    try:
                        dormant_at = observe_dormant(url, names, deadline=deadline, should_stop=should_stop)
                        if dormant_at is not None:
                            if (type(dormant_at) not in (int, float) or not math.isfinite(dormant_at)
                                    or dormant_at < 0 or dormant_at > time.monotonic()):
                                raise ValueError("lazy managed inventory observation is malformed")
                            if (_stop_requested(should_stop)
                                    or (deadline is not None and time.monotonic() >= deadline)):
                                raise TimeoutError("lazy managed inventory observation deadline exceeded")
                            dormant_endpoints[url] = dormant_at
                            endpoint_status_by_url[url] = "complete"
                            for name in configured_names:
                                endpoint_status[name] = "complete"
                            continue
                    finally:
                        self._generation_lock.release()
                    # A busy/unverifiable socket or any ownership marker is
                    # not a dormant receipt. Only the exact existing live
                    # owner can now supply a native inventory.
                    owner_before = self._owned_exclusive_inventory_route(url)
                    if owner_before is None:
                        raise ValueError("lazy managed inventory owner is unverified")
                    status = managed.status()
                    if not isinstance(status, dict) or status.get("mode") != "CUDA0":
                        raise ValueError("lazy managed CUDA device is unverified")
                    backend = "llama.cpp-cuda"
                    runner_resize_capabilities = self._managed_runner_resize_capabilities()
                else:
                    owner_before = self._owned_exclusive_inventory_route(url) if exclusive_managed else None
                served = self._model_info(
                    url, should_stop=should_stop, deadline=deadline,
                    force_refresh=force_refresh or exclusive_managed or lazy_managed, strict=True,
                )
                owned_pairs = (owner_before[1] if owner_before is not None
                               and (lazy_managed or self._owned_exclusive_inventory_route(url) == owner_before) else ())
                if _stop_requested(should_stop) or (deadline is not None and time.monotonic() >= deadline):
                    raise TimeoutError("llama.cpp model inventory ownership check deadline exceeded")
                active_rows: list[dict[str, Any]] = []
                for served_id, detail in served.items():
                    status = detail.get("status") if isinstance(detail, dict) else None
                    state = str(status.get("value", "")).strip().lower() if isinstance(status, dict) else ""
                    if state not in {"loaded", "loading", "unloaded", "failed", "unavailable"}:
                        raise ValueError("llama.cpp model inventory omitted a usable load status")
                    if state in {"loaded", "loading"}:
                        logical_name = served_id
                        owned_alias = False
                        if managed_cuda:
                            for logical in configured_names:
                                entry = models.get(logical, {})
                                if isinstance(entry, dict) and str(entry.get("served_model") or logical).strip() == served_id:
                                    logical_name = logical
                                    if lazy_managed:
                                        owned_alias = (served_id, logical) in owned_pairs
                                    break
                        elif exclusive_managed:
                            matches = [logical for logical in configured_names
                                       if isinstance(entry := models.get(logical), dict)
                                       and str(entry.get("served_model") or logical).strip() == served_id]
                            if len(matches) == 1 and (served_id, matches[0]) in owned_pairs:
                                logical_name = matches[0]
                                owned_alias = True
                        for logical, recovery in self._active_recoveries.copy().items():
                            if recovery.get("served_model") == served_id and self._valid_recovery_entry(logical) is not None:
                                logical_name = str(recovery.get("recovery_original_alias") or logical)
                                owned_alias = True
                                break
                        if (exclusive_managed or lazy_managed) and not owned_alias:
                            # Raw IDs can collide with configured logical names; do not
                            # let an unverified/ambiguous resident reach an unload lease.
                            raise ValueError("unverified managed model inventory alias")
                        memory_fields = _runner_memory_fields(detail)
                        active_rows.append({
                            "name": logical_name,
                            "model": logical_name,
                            "served_model": served_id,
                            "status": state,
                            "parameter_size": None,
                            "quantization": None,
                            "size_bytes": None,
                            "vram_bytes": None,
                            "cpu_bytes": None,
                            "gpu_fraction": None,
                            "cpu_offload_fraction": None,
                            "context_length": None,
                            "placement_observed": False,
                            "backend": backend,
                            "runner_resize_capabilities": runner_resize_capabilities,
                            "endpoint_url": url,
                            "digest": (self._launched_inventory_digest(url, served_id, logical_name)
                                       if memory_fields.get("placement_observed") is True else None),
                            **memory_fields,
                        })
                if lazy_managed and (self._owned_exclusive_inventory_route(url) != owner_before
                                     or _stop_requested(should_stop)
                                     or (deadline is not None and time.monotonic() >= deadline)):
                    raise ValueError("lazy managed inventory owner or deadline changed")
                rows.extend(active_rows)
                endpoint_status_by_url[url] = "complete"
                for name in configured_names:
                    endpoint_status[name] = "complete"
            except Exception as exc:
                reason = "cancelled" if _stop_requested(should_stop) else (
                    "deadline exceeded" if isinstance(exc, TimeoutError) else type(exc).__name__
                )
                for name in configured_names:
                    errors[name] = reason
                    endpoint_status[name] = "unknown"
                endpoint_status_by_url[url] = "unknown"
        return {
            "complete": not errors and len(endpoint_status) == len(models),
            "models": rows,
            "errors": errors,
            "endpoint_status": endpoint_status,
            "endpoints": endpoint_status_by_url,
            **({"dormant_endpoints": dormant_endpoints} if dormant_endpoints else {}),
        }

    def model_capabilities(self, model: str) -> dict[str, Any] | None:
        """Expose Ollama-shaped capability metadata for a mapped model.

        The local llama.cpp router publishes model metadata through its
        OpenAI-compatible ``/models`` endpoint, not Ollama's ``/api/show``.
        Keep this adapter-specific so callers can run capability preflights
        without enabling or starting Ollama.
        """
        selected = self._entry(model)
        if not selected:
            return None
        entry, url = selected
        if not self._healthy(url, 0.6):
            return None
        alias = str(entry.get("served_model") or model)
        row = self._model_info(url).get(alias)
        if not isinstance(row, dict):
            return {"error": f"model not found: {model}"}
        architecture = row.get("architecture", {})
        architecture = architecture if isinstance(architecture, dict) else {}
        modalities = architecture.get("input_modalities", [])
        modalities = modalities if isinstance(modalities, list) else []
        lowered = {str(value).strip().lower() for value in modalities}
        capabilities = ["completion"]
        if lowered.intersection({"image", "video"}):
            capabilities.append("vision")
        if "audio" in lowered:
            capabilities.append("audio")
        # A fresh native loaded alias may expose actual context independently of
        # memory-placement reporting. Require matching runner argv, never the
        # configured or training-context value alone.
        status = row.get("status")
        context = row.get("context_length")
        argv = status.get("args") if isinstance(status, dict) else None
        exact_context = (self.settings.get("explicit_model_loads") is True and isinstance(status, dict) and status.get("value") == "loaded"
                         and type(context) is int and context > 0 and isinstance(argv, list)
                         and argv.count("--ctx-size") == 1 and argv.index("--ctx-size") + 1 < len(argv)
                         and argv[argv.index("--ctx-size") + 1] == str(context))
        return {
            "model": model,
            "capabilities": capabilities,
            "capabilities_complete": False,
            "details": {"architecture": architecture, **({"loaded_context_length": context} if exact_context else {})},
        }

    def unload_model(
        self, model: str, *, endpoint_url: str | None = None,
        should_stop: Any | None = None, deadline: float | None = None,
    ) -> bool:
        limit = min(time.monotonic() + 5.0, float(deadline)) if deadline is not None else time.monotonic() + 5.0
        with self._managed_slot(limit, should_stop) as acquired:
            if not acquired:
                return False
            recovery_alias = self.recovery_alias_for_model(model)
            stopped = self._unload_model_once(model, endpoint_url=endpoint_url, should_stop=should_stop, deadline=limit)
            if stopped:
                for logical, entry in list(self._active_recoveries.items()):
                    if logical == model or entry.get("served_model") in {model, recovery_alias} or entry.get("recovery_original_alias") == model:
                        self._active_recoveries.pop(logical, None)
                self._models.pop("__loaded_details__", None)
            return stopped

    def _unload_model_once(
        self,
        model: str,
        *,
        endpoint_url: str | None = None,
        should_stop: Any | None = None,
        deadline: float | None = None,
    ) -> bool:
        selected = self._entry(model)
        if selected is None:
            models = self.settings.get("models", {})
            if isinstance(models, dict):
                for configured_name, configured_entry in models.items():
                    if not isinstance(configured_entry, dict):
                        continue
                    if str(configured_entry.get("served_model") or "") == str(model):
                        selected = self._entry(str(configured_name))
                        if selected:
                            break
        if endpoint_url is not None:
            requested_url = _loopback_url(endpoint_url)
            configured_urls = {
                _loopback_url(entry.get("url"))
                for entry in self.settings.get("models", {}).values()
                if isinstance(entry, dict)
            } if isinstance(self.settings.get("models", {}), dict) else set()
            if not requested_url or requested_url not in configured_urls:
                return False
            selected = ({}, requested_url)
            alias = str(model or "").strip()
        elif selected:
            entry, _url = selected
            alias = str(model) if str(entry.get("served_model") or "") == str(model) else str(entry.get("served_model") or model)
        else:
            return False
        if not selected or not alias:
            return False
        _entry, url = selected
        try:
            body = json_dumps({"model": alias}).encode("utf-8")
            unload_url = f"{url}/models/unload"
            if (
                self.managed_runtime is not None
                and getattr(self.managed_runtime, "cuda_selected", False) is True
            ):
                # b13584 router returns before the child exits unless asked to
                # wait. A following request-boundary replan must not race the
                # old model against --models-max=1.
                unload_url += "?wait=1"
            req = Request(unload_url, data=body, headers={"Content-Type": "application/json"})
            if should_stop is not None or deadline is not None:
                request_deadline = time.monotonic() + 5.0
                if deadline is not None:
                    request_deadline = min(request_deadline, float(deadline))
                if _stop_requested(should_stop) or request_deadline <= time.monotonic():
                    return False
                with _open_managed_route_response(self.managed_runtime, req, request_deadline, should_stop) as response, _cancel_response_on_stop(
                    response, should_stop, request_deadline,
                ):
                    raw = _read_response_body(response, request_deadline, should_stop)
                result = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            else:
                with _open_managed_route_response(self.managed_runtime, req, time.monotonic() + 5.0, should_stop) as response:
                    result = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
            self._models.pop(url, None)
            return bool(isinstance(result, dict) and result.get("success", False))
        except Exception:
            return False

    @staticmethod
    def _messages(endpoint: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        def image_message(message: dict[str, Any]) -> dict[str, Any]:
            images = message.pop("images", None)
            if images is None or images == []:
                return message
            if not isinstance(images, list):
                raise ValueError("native image input must be a list of inline base64 images")
            content = message.get("content", "")
            parts = list(content) if isinstance(content, list) else [{"type": "text", "text": str(content)}]
            for value in images:
                if not isinstance(value, str) or not value:
                    raise ValueError("native image input must contain nonempty base64 strings")
                # Ollama-shaped image input is inline data, never a path/URL
                # that would give the backend an additional file/network task.
                try:
                    decoded = base64.b64decode(value, validate=True)
                except (ValueError, binascii.Error) as error:
                    raise ValueError("native image input is not valid inline base64") from error
                if not decoded:
                    raise ValueError("native image input is empty")
                parts.append({"type": "image_url", "image_url": {"url": "data:image/unknown;base64," + value}})
            return {**message, "content": parts}

        if endpoint == "/api/chat":
            messages = payload.get("messages", [])
            if not isinstance(messages, list):
                return []
            converted: list[dict[str, Any]] = []
            for item in messages:
                if not isinstance(item, dict):
                    continue
                message = dict(item)
                if message.get("role") == "tool" and message.get("tool_name") and not message.get("name"):
                    message["name"] = message.pop("tool_name")
                converted.append(image_message(message))
            return converted
        messages = []
        system = str(payload.get("system", "") or "")
        prompt = str(payload.get("prompt", "") or "")
        if system:
            messages.append({"role": "system", "content": system})
        messages.append(image_message({"role": "user", "content": prompt,
                                       **({"images": payload["images"]} if "images" in payload else {})}))
        return messages

    @staticmethod
    def _native_response_format(fmt: Any) -> Any:
        if not isinstance(fmt, dict) or fmt.get("type") != "json_schema":
            return fmt
        # b10964 silently ignores a flat schema and constrains only generic
        # JSON objects. The nested OpenAI wrapper works on b10964 and b13584.
        if "json_schema" in fmt:
            wrapper = fmt["json_schema"]
            if not isinstance(wrapper, dict) or not isinstance(wrapper.get("schema"), dict):
                raise ValueError("native json_schema requires a nested schema object")
            if "schema" in fmt and fmt["schema"] != wrapper["schema"]:
                raise ValueError("native response_format contains conflicting schemas")
            return {key: value for key, value in fmt.items() if key != "schema"}
        schema = fmt.get("schema")
        if not isinstance(schema, dict):
            raise ValueError("native json_schema requires a schema object")
        return {
            **{key: value for key, value in fmt.items() if key != "schema"},
            "json_schema": {"name": "hub_response", "strict": True, "schema": schema},
        }

    @staticmethod
    def _openai_payload(endpoint: str, payload: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
        options = payload.get("options", {})
        options = options if isinstance(options, dict) else {}
        raw = endpoint == "/api/generate" and payload.get("raw") is True
        if raw and any(payload.get(key) for key in ("system", "images", "tools", "tool_choice", "format", "response_format")):
            raise ValueError("raw completion cannot include chat or structured output fields")
        result: dict[str, Any] = {
            "model": str(entry.get("served_model") or payload.get("model") or ""),
            **({"prompt": str(payload.get("prompt") or "")} if raw else {"messages": LlamaCppRouter._messages(endpoint, payload)}),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        for source, target in (
            ("num_predict", "max_tokens"), ("temperature", "temperature"), ("top_p", "top_p"),
            ("top_k", "top_k"), ("seed", "seed"), ("stop", "stop"),
            ("repeat_penalty", "repeat_penalty"),
        ):
            if source in options:
                result[target] = options[source]
        if payload.get("think") is False and not raw:
            # The pinned llama.cpp server uses OpenAI's reasoning_effort="none"
            # to disable reasoning for templates that support it.
            result["reasoning_effort"] = "none"
        elif not raw and payload.get("think") in ("low", "medium", "high"):
            result["reasoning_effort"] = payload["think"]
        budget = payload.get("thinking_budget_tokens")
        if not raw and type(budget) is int and budget >= 0 and payload.get("think") is not False:
            result["thinking_budget_tokens"] = budget
        if isinstance(payload.get("tools"), list):
            result["tools"] = payload["tools"]
        if "tool_choice" in payload:
            result["tool_choice"] = payload["tool_choice"]
        fmt = payload.get("format")
        if fmt == "json":
            result["response_format"] = {"type": "json_object"}
        elif isinstance(fmt, dict):
            wrapper = fmt if fmt.get("type") in ("json_schema", "json_object") else {"type": "json_schema", "schema": fmt}
            result["response_format"] = LlamaCppRouter._native_response_format(wrapper)
        if "response_format" in payload:
            explicit = LlamaCppRouter._native_response_format(payload["response_format"])
            if "response_format" in result and result["response_format"] != explicit:
                raise ValueError("native response_format conflicts with format")
            result["response_format"] = explicit
        return result

    def _managed_runner_resize_capabilities(self) -> dict[str, bool] | None:
        """Report in-place resize only for a live, owned pinned CUDA runner."""
        managed = self.managed_runtime
        current_device = getattr(managed, "current_device", None)
        if managed is None or not callable(current_device):
            return None
        try:
            device = current_device()
        except Exception:
            return None
        if device != "CUDA0" or getattr(managed, "cuda_selected", False) is not True:
            return None
        from .llama_cpp_runtime import CUDA_VERSION
        if CUDA_VERSION != "b13584":
            return None
        return {
            "in_place_context_resize": False,
            "in_place_moe_placement_resize": False,
        }

    @staticmethod
    def _tool_calls(state: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []
        for index in sorted(state):
            item = state[index]
            function = item.get("function", {})
            raw_args = str(function.get("arguments", "") or "")
            try:
                arguments: Any = json.loads(raw_args) if raw_args else {}
            except json.JSONDecodeError:
                arguments = raw_args
            calls.append({
                "id": str(item.get("id", "")),
                "type": "function",
                "function": {"name": str(function.get("name", "")), "arguments": arguments},
            })
        return calls

    def _quiesce_for_recovery(self, model: str, url: str, deadline: float, should_stop: Any | None) -> bool:
        try:
            selected = self._entry(model)
            if selected is None:
                return False
            alias = str(selected[0].get("served_model") or model)

            def state() -> str:
                rows = self._model_info(url, deadline=deadline, should_stop=should_stop, force_refresh=True, strict=True)
                status = rows.get(alias, {}).get("status", {})
                return str(status.get("value", "")).lower() if isinstance(status, dict) else ""

            if state() in {"unloaded", "failed"}:
                return True
            if not self.unload_model(model, should_stop=should_stop, deadline=deadline):
                return False
            return state() in {"unloaded", "failed"}
        except Exception:
            return False

    def execution_identity(self, model: str, *, provider: str, payload: Any = None) -> dict[str, Any] | None:
        from types import SimpleNamespace
        from .backend_execution_identity import observe_llama_cpp_identity
        identity = observe_llama_cpp_identity(SimpleNamespace(llama_cpp=self), model,
                                              payload=payload, deadline=current_deadline())
        return identity if identity is not None and identity.get("provider") == provider else None

    def _transport_admission(self, endpoint: str, payload: dict[str, Any], deadline: float,
                             should_stop: Any) -> dict[str, Any] | None:
        if not installed_policy(self.config):
            return None
        from .execution_admission import qualification_transport_active
        identity = None
        if qualification_transport_active():
            from types import SimpleNamespace
            from .backend_execution_identity import observe_llama_cpp_identity
            identity = observe_llama_cpp_identity(SimpleNamespace(llama_cpp=self), str(payload.get("model", "")),
                                                  payload=payload, deadline=deadline, should_stop=should_stop)
        provider = str(identity["provider"]) if identity is not None else "llama.cpp"
        return admit_transport(self, endpoint, payload, provider=provider,
                               device_kind=str(identity["device_kind"]) if identity is not None else "")

    def request_stream(
        self, endpoint: str, payload: dict[str, Any] | None, on_chunk: Any,
        timeout: float | None = None, should_stop: Any | None = None,
        on_thinking: Any | None = None, deadline: float | None = None,
        work_attempt_admitted: bool = False,
        on_request_attempt: Any | None = None,
    ) -> dict[str, Any] | None:
        if endpoint not in {"/api/chat", "/api/generate"} or not isinstance(payload, dict):
            return None
        model = str(payload.get("model", "")).strip()
        selected = self._entry(model)
        if selected is None:
            return None
        from .model_retirement import is_model_unload, retired_inference_response
        if rejection := retired_inference_response(endpoint, payload):
            return rejection
        if is_model_unload(endpoint, payload):
            stopped = self.unload_model(model, should_stop=should_stop, deadline=deadline)
            return {"success": stopped, "done": stopped, "model": model,
                    **({"done_reason": "unload"} if stopped else {"error": "llama.cpp unload unconfirmed"})}
        from .work_contracts import claim_work_model_first_attempt

        first_attempt_admitted = True if work_attempt_admitted is True else claim_work_model_first_attempt()
        if first_attempt_admitted is False:
            return {"success": False, "error": "work model-call budget exhausted",
                    "error_code": "work_model_call_budget_exhausted", "terminal": True,
                    "retryable": False, "_lah_provider": "llama.cpp"}
        started = time.monotonic()
        limit = started + max(0.05, float(timeout if timeout is not None else self.config.get("server", {}).get("request_timeout_seconds", 300)))
        if deadline is not None:
            limit = min(limit, float(deadline))
        token = _MODEL_LOAD_FAILED.set(False)
        send_state_token = _MANAGED_ROUTE_SEND_STATE.set({"request_sent": False})
        try:
            with self._managed_slot(limit, should_stop) as acquired:
                if not acquired:
                    return {"success": False, "error": "llama.cpp generation admission cancelled or timed out",
                            "preempted": _stop_requested(should_stop), "timed_out": time.monotonic() >= limit}
                original_entry = self.settings.get("models", {}).get(model, {})
                original_context = int(original_entry.get("context_length", 0) or 0)
                vision = current_managed_vision_proof()
                fixed_preprocessing = self._fixed_cuda_preprocessing()
                active = self._valid_recovery_entry(model) if vision is None and not fixed_preprocessing else None
                recovery = None
                current_payload = payload
                if active is not None:
                    original_context = int(active.get("recovery_original_context", original_context))
                    recovered_payload, recovery = fit_recovered_context(payload, original_context, int(active["context_length"]))
                    if recovered_payload is None:
                        return {"success": False, "error": "input does not fit recovered llama.cpp context", "context_recovery": recovery, "retryable": False}
                    current_payload = recovered_payload
                dispatches: list[float] = []
                result = self._request_stream_once(
                    endpoint, current_payload, on_chunk, timeout, should_stop,
                    on_thinking, limit, started,
                    **({"on_dispatch": dispatches.append} if callable(on_request_attempt) else {}),
                )
                self._report_request_attempts(on_request_attempt, dispatches, result)
                if recovery is not None and isinstance(result, dict):
                    result["context_recovery"] = recovery
                if vision is not None or fixed_preprocessing or active is not None or self.managed_runtime is None or not isinstance(result, dict):
                    return result
                if result.get("_lah_partial_response") or any(result.get(key) for key in ("timed_out", "preempted", "cancelled", "outcome_unknown")):
                    return result
                if not (result.get("model_load_failed") or memory_allocation_error(result.get("error", ""))):
                    return result
                if installed_policy(self.config):
                    # A different native preset changes the measured process
                    # allocation. It needs fresh scheduler admission; it cannot
                    # silently inherit the current task's resource ownership.
                    return {**result, "retryable": False,
                            "context_recovery": {"reason": "qualified_resource_readmission_required"}}
                if time.monotonic() >= limit or _stop_requested(should_stop):
                    return result
                fallback = self.managed_runtime.recovery_entry(model)
                if fallback is None:
                    return result
                original_context = int(fallback.get("recovery_original_context", original_context))
                adjusted, recovery = fit_recovered_context(payload, original_context, int(fallback["context_length"]))
                if adjusted is None:
                    return {**result, "context_recovery": recovery, "retryable": False}
                retry_ticket = None
                budget = current_execution_budget()
                if budget is not None:
                    try:
                        retry_ticket = budget.reserve(model, model_input_tokens(adjusted),
                            max(0, int(adjusted.get("options", {}).get("num_predict", 0))), retry=True)
                    except BudgetExceededError as error:
                        return error.result()
                if not self._quiesce_for_recovery(model, selected[1], limit, should_stop):
                    return {"success": False, "error": "llama.cpp recovery cannot confirm original model unload",
                            "outcome_unknown": True, "cleanup_unconfirmed": True,
                            "context_recovery": recovery, "terminal": True, "retryable": False}
                from .work_contracts import reserve_work_model_attempt

                if reserve_work_model_attempt() is False:
                    return {"success": False, "error": "work model-call budget exhausted",
                            "error_code": "work_model_call_budget_exhausted", "terminal": True,
                            "retryable": False, "context_recovery": recovery,
                            "_lah_provider": "llama.cpp"}
                self._active_recoveries[model] = fallback
                self._models.pop(selected[1], None)
                self._models.pop("__loaded_details__", None)
                _MODEL_LOAD_FAILED.set(False)
                retry_dispatches: list[float] = []
                retried = self._request_stream_once(
                    endpoint, adjusted, on_chunk, timeout, should_stop,
                    on_thinking, limit, started,
                    **({"on_dispatch": retry_dispatches.append} if callable(on_request_attempt) else {}),
                )
                self._report_request_attempts(on_request_attempt, retry_dispatches, retried)
                if isinstance(retried, dict):
                    if retry_ticket is not None:
                        retry_ticket.complete(input_tokens=measured_usage(retried, "prompt_eval_count"),
                            output_tokens=measured_usage(retried, "eval_count"),
                            confirmed=retried.get("done") is True and not any(retried.get(key) for key in (
                                "error", "outcome_unknown", "in_progress", "cleanup_unconfirmed")))
                    if retried.get("_lah_backend_unavailable") or retried.get("model_load_failed"):
                        self._active_recoveries.pop(model, None)
                    retried.update({"context_recovery": recovery, "_lah_retry_count": 1})
                return retried
        finally:
            _MANAGED_ROUTE_SEND_STATE.reset(send_state_token)
            _MODEL_LOAD_FAILED.reset(token)

    @staticmethod
    def _report_request_attempts(
        callback: Any | None, dispatches: list[float], result: Any,
    ) -> None:
        outcome = result if isinstance(result, dict) else {}
        specific_error_type = outcome.pop("_lah_attempt_error_type", None)
        if not callable(callback) or not dispatches:
            return
        success = bool(outcome.get("success", "error" not in outcome)) and outcome.get("done_reason") != "length"
        if success:
            error_type = ""
        elif isinstance(specific_error_type, str) and specific_error_type.startswith("http_"):
            error_type = specific_error_type
        elif outcome.get("timed_out"):
            error_type = "timeout"
        elif outcome.get("done_reason") == "length":
            error_type = "model_output_truncated"
        elif outcome.get("_lah_repetition_loop_detected"):
            error_type = "model_output_repetition"
        else:
            error_type = "backend_attempt_failed"
        for index, started_at in enumerate(dispatches):
            is_final_dispatch = index == len(dispatches) - 1
            try:
                callback(
                    started_at,
                    success if is_final_dispatch else False,
                    error_type if is_final_dispatch else "http_redirect",
                )
            except Exception:
                continue

    def _request_stream_once(
        self,
        endpoint: str,
        payload: dict[str, Any] | None,
        on_chunk: Any,
        timeout: float | None = None,
        should_stop: Any | None = None,
        on_thinking: Any | None = None,
        deadline: float | None = None,
        started: float | None = None,
        on_dispatch: Any | None = None,
    ) -> dict[str, Any] | None:
        if endpoint not in {"/api/chat", "/api/generate"} or not isinstance(payload, dict):
            return None
        selected = self._entry(str(payload.get("model", "")))
        if not selected:
            return None
        entry, url = selected
        vision = current_managed_vision_proof()
        if vision is not None and (payload.get("model") != vision["model"] or url != vision["url"]
                or entry.get("served_model", payload.get("model")) != vision["alias"]
                or self.managed_runtime is not vision["runtime"] or not vision["verify"]()):
            return {"error": "Managed vision route changed before dispatch", "error_code": "managed_vision_not_resident",
                    "request_not_sent": True, "operation_not_started": True, "terminal": True, "retryable": False}
        options = payload.get("options", {})
        try:
            requested_ctx = int(options.get("num_ctx", 0) or 0) if isinstance(options, dict) else 0
        except (TypeError, ValueError):
            requested_ctx = 0
        configured_ctx = int(entry.get("context_length", 0) or 0)
        if requested_ctx and configured_ctx and requested_ctx > configured_ctx:
            return {"_lah_backend_unavailable": f"SYCL server context is {configured_ctx}, request needs {requested_ctx}"}
        if started is None:
            started = time.monotonic()
        timeout_budget = max(0.05, float(timeout if timeout is not None else self.config.get("server", {}).get("request_timeout_seconds", 300)))
        request_deadline = started + timeout_budget
        if deadline is not None:
            request_deadline = min(request_deadline, float(deadline))
        deadline = request_deadline
        total_timeout = max(0.0, deadline - started)

        def stopped() -> bool:
            return _stop_requested(should_stop)

        def timed_out() -> dict[str, Any]:
            return {
                "error": f"llama.cpp request timed out after {total_timeout:g}s",
                "timed_out": True,
                "_lah_provider": "llama.cpp-sycl",
            }

        if total_timeout <= 0:
            return timed_out()
        if stopped():
            return {"success": False, "preempted": True, "error": "background request preempted before model readiness", "_lah_provider": "llama.cpp-sycl"}
        rejection = self._transport_admission(endpoint, payload, deadline, should_stop)
        if rejection is not None:
            return rejection
        if installed_policy(self.config) and payload.get("raw"):
            return capability_rejection("The native chat adapter cannot execute a raw completion contract.")
        load_timeout = min(total_timeout, max(0.05, float(self.settings.get("model_load_timeout_seconds", 600))))
        load_deadline = min(deadline, time.monotonic() + load_timeout)
        fixed_preprocessing = self._fixed_cuda_preprocessing()
        if vision is None and not self.ensure_model(
            str(payload.get("model", "")), timeout=load_timeout, should_stop=should_stop,
            deadline=load_deadline, **({"resident_only": True} if fixed_preprocessing else {}),
        ):
            if time.monotonic() >= deadline:
                return timed_out()
            if stopped():
                return {"success": False, "preempted": True, "error": "background request preempted during model readiness", "_lah_provider": "llama.cpp-sycl"}
            if time.monotonic() >= load_deadline:
                return {
                    "error": "llama.cpp model readiness timed out",
                    "timed_out": True,
                    "_lah_provider": "llama.cpp-sycl",
                }
            if fixed_preprocessing:
                return {"success": False, "error": "Native preprocessing model is no longer ready.",
                        "error_code": "resident_preprocessing_unavailable", "request_not_sent": True,
                        "operation_not_started": True, "retryable": True}
            if _MODEL_LOAD_FAILED.get():
                return {"success": False, "error": "llama.cpp model load failed", "model_load_failed": True,
                        "_lah_provider": "llama.cpp-sycl", "retryable": False}
            return {"_lah_backend_unavailable": "local llama.cpp SYCL server is not ready"}
        required_device = required_inference_device()
        if required_device is not None:
            current_device = getattr(self.managed_runtime, "current_device", None)
            actual_device = current_device() if callable(current_device) else None
            if (required_device != "none"
                    or self.cpu_route_device_for_model(str(payload.get("model", ""))) != required_device
                    or actual_device != required_device):
                return {
                    "error": "admitted CPU inference route is no longer enforced",
                    "_lah_backend_unavailable": "required CPU backend/device changed",
                    "_lah_provider": "llama.cpp-cpu",
                    "request_not_sent": True,
                    "terminal": True,
                    "retryable": False,
                }
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return timed_out()
        rejection = self._transport_admission(endpoint, payload, deadline, should_stop)
        if rejection is not None:
            return rejection
        try:
            from .ollama import RepetitionWatchdog
        except Exception:
            return {"error": "repetition watchdog unavailable"}

        try:
            body = json_dumps(self._openai_payload(endpoint, payload, entry)).encode("utf-8")
        except ValueError as error:
            return {"success": False, "error": str(error), "error_code": "invalid_native_payload",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        raw_completion = endpoint == "/api/generate" and payload.get("raw") is True
        req = Request(
            urljoin(f"{url.rstrip('/')}/", "v1/completions" if raw_completion else "v1/chat/completions"), data=body,
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        )
        watchdog = RepetitionWatchdog(max_repeat=3)
        text_parts: list[str] = []
        tool_state: dict[int, dict[str, Any]] = {}
        prompt_tokens = output_tokens = 0
        finish_reason: str | None = None
        request_id: str | None = None
        terminal_usage_seen = False
        served_model = str(entry.get("served_model") or payload.get("model") or "")
        stream_complete = False
        thinking_seen = False

        def stream_failure(message: str, **metadata: Any) -> dict[str, Any]:
            return {"success": False, "error": message, "_lah_provider": "llama.cpp-sycl",
                    "_lah_partial_response": bool(text_parts or tool_state or thinking_seen),
                    "retryable": False, **metadata}

        def invalid_stream_receipt(message: str) -> dict[str, Any]:
            # We have received a physical response, but cannot attribute its
            # contents to this request. Never replay or report a completion.
            return stream_failure(message, outcome_unknown=True, terminal=True)

        try:
            with _open_managed_route_response(
                self.managed_runtime, req, deadline, should_stop,
                on_dispatch=on_dispatch,
            ) as response, _cancel_response_on_stop(response, should_stop, deadline):
                response_lines = iter(response)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return timed_out()
                    if stopped():
                        return {"success": False, "preempted": True, "error": "background request preempted by foreground work", "_lah_provider": "llama.cpp-sycl"}
                    _set_response_timeout(response, remaining)
                    try:
                        raw_line = next(response_lines)
                    except StopIteration:
                        break
                    except socket.timeout:
                        if stopped():
                            return {"success": False, "preempted": True, "error": "background request preempted by foreground work", "_lah_provider": "llama.cpp-sycl"}
                        return timed_out()
                    if time.monotonic() >= deadline:
                        return timed_out()
                    if stopped():
                        return {"success": False, "preempted": True, "error": "background request preempted by foreground work", "_lah_provider": "llama.cpp-sycl"}
                    line = (raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8", errors="replace")).strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        stream_complete = True
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        return stream_failure("llama.cpp returned malformed stream JSON")
                    if not isinstance(chunk, dict):
                        return stream_failure("llama.cpp returned a non-object stream event")
                    # The pinned native adapter emits its served alias and a
                    # single completion ID, including any terminal usage chunk.
                    # Older compatible endpoints can omit identity, but an
                    # observed identity cannot change or contradict this route.
                    if "model" in chunk and chunk["model"] != served_model:
                        return invalid_stream_receipt("llama.cpp stream model identity changed")
                    if "id" in chunk:
                        incoming_id = chunk["id"]
                        if (not isinstance(incoming_id, str) or not incoming_id
                                or (request_id is not None and incoming_id != request_id)):
                            return invalid_stream_receipt("llama.cpp stream request identity changed")
                        request_id = incoming_id
                    elif request_id is not None:
                        return invalid_stream_receipt("llama.cpp stream request identity missing")
                    if chunk.get("error"):
                        if finish_reason is not None:
                            return invalid_stream_receipt("llama.cpp stream data after terminal finish")
                        return stream_failure(f"llama.cpp: {chunk['error']}")
                    choices = chunk.get("choices", [])
                    if not isinstance(choices, list) or len(choices) > 1:
                        return invalid_stream_receipt("Unexpected llama.cpp stream choice")
                    choice = choices[0] if choices else None
                    if choices and (not isinstance(choice, dict) or type(choice.get("index", 0)) is not int
                                    or choice.get("index", 0) != 0):
                        return invalid_stream_receipt("Unexpected llama.cpp stream choice")
                    incoming_finish = choice.get("finish_reason") if choice is not None else None
                    if incoming_finish is not None and incoming_finish not in ("stop", "length", "tool_calls"):
                        return invalid_stream_receipt("Unknown llama.cpp stream finish reason")
                    usage = chunk.get("usage")
                    if usage is not None and not isinstance(usage, dict):
                        return invalid_stream_receipt("Malformed llama.cpp token usage")
                    if finish_reason is not None:
                        if choices or usage is None or terminal_usage_seen:
                            return invalid_stream_receipt("llama.cpp stream data after terminal finish")
                        terminal_usage_seen = True
                    elif incoming_finish is not None and usage is not None:
                        terminal_usage_seen = True
                    if isinstance(usage, dict):
                        for key in ("prompt_tokens", "completion_tokens"):
                            if key in usage and (type(usage[key]) is not int or usage[key] < 0):
                                return invalid_stream_receipt("Malformed llama.cpp token usage")
                        prompt_tokens = int(usage.get("prompt_tokens", prompt_tokens) or prompt_tokens)
                        output_tokens = int(usage.get("completion_tokens", output_tokens) or output_tokens)
                    if choice is None:
                        continue
                    delta = choice.get("delta", {}) if isinstance(choice.get("delta"), dict) else {}
                    thinking = delta.get("reasoning_content") or delta.get("reasoning")
                    if thinking:
                        thinking_seen = True
                        if callable(on_thinking):
                            try:
                                on_thinking(str(thinking))
                            except Exception:
                                pass
                    content = choice.get("text") if raw_completion else delta.get("content")
                    if content:
                        text = str(content)
                        text_parts.append(text)
                        try:
                            on_chunk(text)
                        except Exception:
                            pass
                        if watchdog.push(text):
                            return {"error": "model output repetition loop detected", "_lah_repetition_loop_detected": True, "_lah_provider": "llama.cpp-sycl"}
                    for tool in delta.get("tool_calls", []) if isinstance(delta.get("tool_calls"), list) else []:
                        if not isinstance(tool, dict):
                            continue
                        index = int(tool.get("index", 0) or 0)
                        accumulated = tool_state.setdefault(index, {"id": "", "function": {"name": "", "arguments": ""}})
                        if tool.get("id"):
                            accumulated["id"] = str(tool["id"])
                        fn = tool.get("function", {})
                        if isinstance(fn, dict):
                            if fn.get("name"):
                                accumulated["function"]["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                accumulated["function"]["arguments"] += str(fn["arguments"])
                    if incoming_finish is not None:
                        finish_reason = incoming_finish
                        stream_complete = True
        except _ManagedInferenceRouteViolation as exc:
            return {
                "success": False,
                "error": "managed vision inference route identity changed" if vision is not None else "managed CPU inference route identity changed",
                "_lah_provider": "llama.cpp-cuda" if vision is not None else "llama.cpp-cpu",
                "request_not_sent": not exc.request_sent,
                "outcome_unknown": exc.request_sent,
                **({"error_code": "managed_vision_not_resident", "operation_not_started": not exc.request_sent} if vision is not None else {}),
                "terminal": True,
                "retryable": False,
            }
        except HTTPError as exc:
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return stream_failure("llama.cpp HTTP error body deadline expired", timed_out=True)
                _set_response_timeout(exc, remaining)
                with _cancel_response_on_stop(exc, should_stop, deadline):
                    detail = exc.read(1000).decode("utf-8", errors="replace")
                result = stream_failure(f"llama.cpp HTTP {exc.code}: {detail}")
                try:
                    status_code = int(exc.code)
                except (TypeError, ValueError):
                    status_code = 0
                if 100 <= status_code <= 599:
                    result["_lah_attempt_error_type"] = f"http_{status_code}"
                return result
            except (OSError, TimeoutError):
                return stream_failure(f"llama.cpp HTTP {exc.code}: error body unavailable")
            finally:
                exc.close()
        except (URLError, socket.timeout, TimeoutError) as exc:
            if stopped():
                return {"success": False, "preempted": True, "error": "background request preempted by foreground work", "_lah_provider": "llama.cpp-sycl"}
            if time.monotonic() >= deadline:
                return timed_out()
            reason = getattr(exc, "reason", None)
            if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(reason, (socket.timeout, TimeoutError)):
                return timed_out()
            return stream_failure(f"llama.cpp request failed: {exc}")
        except Exception as exc:
            if stopped():
                return {"success": False, "preempted": True, "error": "background request preempted by foreground work", "_lah_provider": "llama.cpp-sycl"}
            if time.monotonic() >= deadline:
                return timed_out()
            return stream_failure(f"llama.cpp request failed: {type(exc).__name__}: {exc}")

        if not stream_complete:
            return stream_failure("llama.cpp stream ended before a completion marker", incomplete_stream=True)
        text = "".join(text_parts)
        result = {
            "done": True,
            "model": str(payload.get("model", "")).strip(),
            "response": text,
            "prompt_eval_count": prompt_tokens,
            "eval_count": output_tokens,
            "_lah_retry_count": 0,
            "_lah_provider": "llama.cpp-sycl",
        }
        if endpoint == "/api/chat":
            result["message"] = {"role": "assistant", "content": text}
            if tool_state:
                result["message"]["tool_calls"] = self._tool_calls(tool_state)
        if finish_reason:
            result["done_reason"] = finish_reason
        return result
