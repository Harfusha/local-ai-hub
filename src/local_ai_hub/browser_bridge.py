"""Explicit, one-shot current-tab capture protocol.

The browser extension is deliberately a dumb transport.  This module owns the
capability, size, and credential-bearing payload checks before anything
is written to the artifact store.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import select
import shutil
import socket
import secrets
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from .artifacts import ArtifactBatchCancelled, ArtifactStore, ArtifactTransportError
from .process_utils import run_hidden
from .vision_contracts import VISION_MAX_BUNDLE_CHARS, VISION_MAX_IMAGE_BYTES


class _PageTitleParser:
    """Extract a bounded document title without retaining another DOM copy."""

    def __init__(self) -> None:
        from html.parser import HTMLParser

        class Parser(HTMLParser):
            def __init__(inner_self) -> None:
                super().__init__(convert_charrefs=True)
                inner_self.in_title = False
                inner_self.parts: list[str] = []

            def handle_starttag(inner_self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
                if tag.casefold() == "title":
                    inner_self.in_title = True

            def handle_endtag(inner_self, tag: str) -> None:
                if tag.casefold() == "title":
                    inner_self.in_title = False

            def handle_data(inner_self, data: str) -> None:
                if inner_self.in_title and sum(map(len, inner_self.parts)) < 512:
                    inner_self.parts.append(data[:512])

        self._parser = Parser()

    def title(self, html: str) -> str:
        self._parser.feed(html)
        return " ".join(" ".join(self._parser.parts).split())[:512]


class _LoopbackProxyHandler(BaseHTTPRequestHandler):
    """Forward browser traffic only to literal loopback destinations."""

    protocol_version = "HTTP/1.1"
    MAX_HEADER_BYTES = 32_768
    MAX_RESPONSE_BYTES = 16 * 1024 * 1024

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    @staticmethod
    def _target(host: str, port: int) -> tuple[str, int] | None:
        normalized = host.casefold().rstrip(".")
        if normalized == "localhost":
            return "127.0.0.1", port
        try:
            address = ipaddress.ip_address(normalized)
        except ValueError:
            return None
        if not address.is_loopback:
            return None
        return address.compressed, port

    def _authority(self, authority: str, default_port: int) -> tuple[str, int] | None:
        try:
            parsed = urlsplit("//" + authority)
            host = parsed.hostname or ""
            port = parsed.port if parsed.port is not None else default_port
        except ValueError:
            return None
        if parsed.username or parsed.password or not host or not 1 <= port <= 65535:
            return None
        return self._target(host, port)

    def _deny(self) -> None:
        self.close_connection = True
        with self.server._connections_lock:
            self.server.denied_requests += 1
        try:
            self.send_error(403, "browser proxy permits loopback destinations only")
        except OSError:
            pass

    def do_CONNECT(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        target = self._authority(self.path, 443)
        if target is None:
            self._deny()
            return
        try:
            upstream = socket.create_connection(target, timeout=3.0)
        except OSError:
            self._deny()
            return
        try:
            self.send_response(200, "Connection Established")
            self.end_headers()
            self.connection.settimeout(1.0)
            upstream.settimeout(1.0)
        except OSError:
            upstream.close()
            return
        last_activity = time.monotonic()
        deadline = last_activity + 60.0
        transferred = 0
        try:
            while (time.monotonic() - last_activity < 15.0 and time.monotonic() < deadline
                   and not self.server.stopping.is_set() and transferred < self.MAX_RESPONSE_BYTES):
                readable, _, _ = select.select([self.connection, upstream], [], [], 0.25)
                for source in readable:
                    try:
                        chunk = source.recv(16_384)
                    except OSError:
                        return
                    if not chunk:
                        return
                    destination = upstream if source is self.connection else self.connection
                    destination.sendall(chunk)
                    transferred += len(chunk)
                    last_activity = time.monotonic()
        except (OSError, ValueError):
            return
        finally:
            upstream.close()

    def _forward_http(self) -> None:
        if self.command not in {"GET", "HEAD", "OPTIONS"}:
            self._deny()
            return
        try:
            parsed = urlsplit(self.path)
            if not parsed.scheme:
                parsed = urlsplit("http://" + self.headers.get("Host", "") + self.path)
            if parsed.scheme.casefold() != "http":
                self._deny()
                return
            authority = parsed.netloc
            target = self._authority(authority, 80)
            body_length = int(self.headers.get("Content-Length", "0"))
        except (TypeError, ValueError):
            self._deny()
            return
        header_bytes = sum(len(name) + len(value) + 4 for name, value in self.headers.items())
        if (target is None or body_length != 0 or self.headers.get("Transfer-Encoding")
                or len(self.path) + header_bytes > self.MAX_HEADER_BYTES):
            self._deny()
            return
        path = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        upstream = None
        try:
            upstream = socket.create_connection(target, timeout=3.0)
            upstream.settimeout(3.0)
            request = [f"{self.command} {path} {self.request_version}\r\n"]
            for name, value in self.headers.items():
                if name.casefold() in {"connection", "proxy-connection", "proxy-authorization", "keep-alive"}:
                    continue
                request.append(f"{name}: {value}\r\n")
            request.extend(("Connection: close\r\n", "\r\n"))
            upstream.sendall("".join(request).encode("iso-8859-1"))
            sent = 0
            while sent < self.MAX_RESPONSE_BYTES and not self.server.stopping.is_set():
                chunk = upstream.recv(min(16_384, self.MAX_RESPONSE_BYTES - sent))
                if not chunk:
                    break
                self.connection.sendall(chunk)
                sent += len(chunk)
        except OSError:
            self._deny()
        finally:
            try:
                if upstream is not None:
                    upstream.close()
            except OSError:
                pass
            self.close_connection = True

    do_GET = _forward_http
    do_HEAD = _forward_http
    do_OPTIONS = _forward_http


class _LoopbackProxy(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 16

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.stopping = threading.Event()
        self.denied_requests = 0
        self._worker_slots = threading.BoundedSemaphore(16)
        self._connections: set[socket.socket] = set()
        self._connections_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def get_request(self) -> tuple[socket.socket, Any]:
        request, address = super().get_request()
        request.settimeout(3.0)
        with self._connections_lock:
            self._connections.add(request)
        return request, address

    def shutdown_request(self, request: socket.socket) -> None:
        with self._connections_lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def process_request(self, request: socket.socket, client_address: Any) -> None:
        if not self._worker_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()

    def server_close(self) -> None:
        self.stopping.set()
        with self._connections_lock:
            connections = list(self._connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        super().server_close()


def _is_windows_host() -> bool:
    """Allow Windows discovery to be tested without patching process-wide os.name."""
    return os.name == "nt"


class BrowserBridge:
    """Capture a bounded DOM snapshot from an explicitly local web page."""

    MAX_DOM_BYTES = 1_000_000
    MAX_SCREENSHOT_BYTES = 8 * 1024 * 1024
    _capture_slots = threading.BoundedSemaphore(2)

    def __init__(self, executable: str | None = None, *, timeout_seconds: float = 20.0,
                 scratch_dir: str | Path | None = None) -> None:
        self.executable = executable or os.environ.get("LOCAL_AI_CHROME")
        if not self.executable:
            for name in ("chrome", "chrome.exe", "chromium", "chromium.exe"):
                self.executable = shutil.which(name)
                if self.executable:
                    break
        if not self.executable and _is_windows_host():
            roots = (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA"))
            for root in roots:
                if root:
                    candidate = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
                    if candidate.is_file():
                        self.executable = str(candidate)
                        break
        self.timeout_seconds = max(1.0, min(float(timeout_seconds), 60.0))
        self.scratch_dir = scratch_dir

    @staticmethod
    def _validate_local_url(url: str) -> str | None:
        if not isinstance(url, str) or not url or len(url) > 4096 or any(ord(ch) < 0x20 for ch in url):
            return "url must be a non-empty absolute HTTP URL of at most 4096 characters"
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").casefold().rstrip(".")
            _ = parsed.port
        except ValueError:
            return "url is malformed"
        if parsed.scheme.casefold() not in {"http", "https"} or parsed.username or parsed.password:
            return "only credential-free HTTP or HTTPS URLs are supported"
        if host not in {"localhost", "127.0.0.1", "::1"}:
            return "headless browser inspection is restricted to loopback URLs"
        return None

    def capture_page(self, url: str, *, viewport: Mapping[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        invalid = self._validate_local_url(url)
        if invalid:
            return _result_error("invalid_browser_url", invalid, status=400)
        if viewport is not None and not isinstance(viewport, Mapping):
            return _result_error("invalid_browser_viewport", "viewport must be an object", status=400)
        if not self.executable:
            return _result_error("browser_unavailable", "Chrome or Chromium was not found", status=503)
        if not self._capture_slots.acquire(blocking=False):
            return _result_error("browser_busy", "browser capture capacity is full", status=429, retryable=True, terminal=False)

        proxy: _LoopbackProxy | None = None
        proxy_thread: threading.Thread | None = None
        temp_dir = None
        try:
            temp_dir = tempfile.mkdtemp(prefix="local-ai-browser-", dir=self.scratch_dir)
            screenshot_path = os.path.join(temp_dir, "screenshot.png")
            width, height = 1280, 800
            if isinstance(viewport, Mapping):
                try:
                    candidate_width = int(viewport.get("width", width))
                    candidate_height = int(viewport.get("height", height))
                except (TypeError, ValueError, OverflowError):
                    return _result_error("invalid_browser_viewport", "viewport width and height must be integers", status=400)
                if not (320 <= candidate_width <= 3840 and 240 <= candidate_height <= 2160):
                    return _result_error("invalid_browser_viewport", "viewport is outside supported bounds", status=400)
                width, height = candidate_width, candidate_height
            try:
                proxy = _LoopbackProxy(("127.0.0.1", 0), _LoopbackProxyHandler)
                proxy_thread = threading.Thread(target=proxy.serve_forever, name="local-ai-browser-proxy", daemon=True)
                proxy_thread.start()
            except OSError as exc:
                if proxy is not None:
                    proxy.server_close()
                return _result_error("browser_proxy_unavailable", f"loopback proxy could not start ({type(exc).__name__})", status=503)

            proxy_url = f"http://127.0.0.1:{proxy.server_address[1]}"
            argv = [
                self.executable,
                "--headless=new",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-sync",
                "--disable-quic",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                "--no-first-run",
                "--no-default-browser-check",
                f"--proxy-server={proxy_url}",
                "--proxy-bypass-list=<-loopback>",
                f"--window-size={width},{height}",
                f"--screenshot={screenshot_path}",
                f"--user-data-dir={os.path.join(temp_dir, 'profile')}",
                "--dump-dom",
                url,
            ]
            try:
                completed = run_hidden(
                    argv,
                    job_name="local-ai-browser-inspection",
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=self.timeout_seconds,
                    max_output_bytes=self.MAX_DOM_BYTES,
                )
            except subprocess.TimeoutExpired:
                return _result_error("browser_timeout", "headless browser exceeded its bounded timeout", status=504)
            except (OSError, ValueError) as exc:
                return _result_error("browser_start_failed", f"Chrome could not start ({type(exc).__name__})", status=503)
            raw_dom = completed.stdout or b""
            truncated = bool(getattr(completed, "stdout_truncated", False))
            dom = raw_dom.decode("utf-8", errors="replace")
            if completed.returncode != 0 or not dom.strip():
                return _result_error("browser_capture_failed", "headless browser did not return a DOM snapshot", status=502,
                                     exit_code=completed.returncode,
                                     stderr_present=bool(completed.stderr))
            try:
                screenshot_size = os.path.getsize(screenshot_path)
                if screenshot_size <= 0 or screenshot_size > self.MAX_SCREENSHOT_BYTES:
                    return _result_error("browser_screenshot_invalid", "screenshot is empty or exceeds the 8 MiB limit", status=502)
                with open(screenshot_path, "rb") as screenshot_file:
                    screenshot_bytes = screenshot_file.read(self.MAX_SCREENSHOT_BYTES + 1)
            except OSError:
                return _result_error("browser_screenshot_missing", "headless browser did not produce a screenshot", status=502)
            if (len(screenshot_bytes) != screenshot_size or len(screenshot_bytes) > self.MAX_SCREENSHOT_BYTES
                    or not screenshot_bytes.startswith(b"\x89PNG\r\n\x1a\n")):
                return _result_error("browser_screenshot_invalid", "screenshot changed or exceeded the 8 MiB limit", status=502)
            return {
                "success": True,
                "url": url,
                "title": _PageTitleParser().title(dom),
                "dom_snapshot": dom,
                "dom_truncated": truncated,
                "screenshot_bytes": screenshot_bytes,
                "screenshot_mime_type": "image/png",
                "screenshot_size_bytes": screenshot_size,
                "network_requests_denied": proxy.denied_requests,
                "warnings": (["Some page requests were blocked or unavailable; the capture may be incomplete."]
                             if proxy.denied_requests else []),
                "terminal": True,
                "retryable": False,
            }
        except OSError as exc:
            return _result_error("browser_capture_unavailable", f"capture resources unavailable ({type(exc).__name__})", status=503)
        finally:
            try:
                if proxy is not None:
                    proxy.stopping.set()
                    try:
                        if proxy_thread is not None and proxy_thread.is_alive():
                            proxy.shutdown()
                    finally:
                        proxy.server_close()
                if proxy_thread is not None:
                    proxy_thread.join(timeout=1.0)
            finally:
                try:
                    if temp_dir is not None:
                        shutil.rmtree(temp_dir)
                finally:
                    self._capture_slots.release()


def capture_browser_page(url: str, *, artifacts: ArtifactStore,
                         state_dir: str | Path, viewport: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run in the shared daemon and persist capture payloads outside the MCP envelope."""
    scratch_dir = Path(state_dir) / "browser-captures"
    try:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        result = BrowserBridge(scratch_dir=scratch_dir).capture_page(url, viewport=viewport)
        screenshot = result.pop("screenshot_bytes", None)
        # Browser diagnostics can contain URLs or page data. Never persist or
        # return their raw contents, even if a backend supplies them.
        diagnostic = result.pop("diagnostic", None)
        if not result.get("success"):
            if diagnostic:
                result["stderr_present"] = True
            return result
        if not isinstance(screenshot, bytes):
            return _result_error("browser_screenshot_missing", "capture returned no screenshot bytes", status=502)
        dom = str(result.get("dom_snapshot", ""))
        with artifacts.batch() as batch:
            dom_id = batch.put(dom, kind="browser:dom")
            screenshot_id = batch.put_bytes(screenshot, kind="browser:screenshot", mime_type="image/png")
        result.update(raw_dom_artifact_id=dom_id, screenshot_artifact_id=screenshot_id,
                      screenshot_mime_type="image/png", screenshot_size_bytes=len(screenshot),
                      dom_snapshot=dom[:6000], dom_preview_truncated=len(dom) > 6000)
        return result
    except (OSError, ArtifactTransportError) as exc:
        return _result_error("browser_artifact_failed", f"capture storage unavailable ({type(exc).__name__})", status=503)


CAPTURE_ERROR_STATUSES = {
    "unsupported": 501,
    "permission_denied": 403,
    "closed_tab": 410,
    "tab_mismatch": 409,
    "window_mismatch": 409,
    "target_changed": 409,
    "unverifiable": 409,
    "timeout": 408,
}
_SENSITIVE_KEYS = {
    "access_token",
    "api_key",
    "auth_headers",
    "authorization",
    "cookie",
    "cookies",
    "credentials",
    "form_values",
    "network_bodies",
    "password_values",
    "private_key",
    "refresh_token",
    "request_bodies",
    "response_bodies",
    "secret_key",
}

_NETWORK_BODY_KEYS = {"body", "headers", "request_body", "response_body"}
_DEFAULTS = {
    "capability_ttl_seconds": 60,
    "max_payload_bytes": 12 * 1024 * 1024,
    "max_screenshot_bytes": 8 * 1024 * 1024,
    "max_dom_chars": 2_000_000,
    "max_context_chars": 1_000_000,
    "max_elements": 256,
}
_MAX_STAGED_CAPTURES = 128
_STAGE_REQUEST_ID_MAX = 128
_MAX_TERMINAL_CAPTURES = 4096
_TERMINAL_CAPTURE_TTL_SECONDS = 3600.0


class CaptureProtocolError(ValueError):
    """A safe, stable protocol failure for HTTP and test callers."""

    def __init__(self, error_code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status = status


_capabilities: dict[str, dict[str, Any]] = {}
_staged_captures: dict[str, dict[str, Any]] = {}
_terminal_captures: dict[str, dict[str, Any]] = {}
_capability_lock = threading.RLock()


def _bridge_config(config: Any) -> Mapping[str, Any]:
    if isinstance(config, Mapping):
        value = config.get("browser_bridge", config)
    else:
        value = getattr(config, "browser_bridge", config)
    return value if isinstance(value, Mapping) else vars(value) if hasattr(value, "__dict__") else {}


def _setting(config: Any, key: str) -> Any:
    section = _bridge_config(config)
    value = section.get(key, _DEFAULTS.get(key))
    return value


def _allowed_origins(config: Any) -> list[str]:
    section = _bridge_config(config)
    value = section.get("allowed_origins", getattr(config, "allowed_origins", []))
    if isinstance(value, str):
        value = [value]
    return [str(item).strip() for item in value or [] if str(item).strip()]


def _enabled(config: Any) -> bool:
    if not isinstance(config, Mapping) and not hasattr(config, "__dict__"):
        return False
    if isinstance(config, Mapping) and "browser_bridge" in config:
        section = config["browser_bridge"]
        if not isinstance(section, Mapping) and not hasattr(section, "__dict__"):
            return False
    return (_setting(config, "enabled") if "enabled" in _bridge_config(config) else True) is True


def _origin_allowed(origin: str, config: Any) -> bool:
    if not _enabled(config):
        return False
    allowed = _allowed_origins(config)
    if not allowed:
        return False
    return any("*" not in item and origin == item for item in allowed)


def origin_allowed(config: Any, origin: str) -> bool:
    """Public origin check shared by the HTTP CORS guard and capability route."""
    return _origin_allowed(str(origin or "").strip(), config)


def _result_error(error_code: str, message: str, *, status: int = 400, **details: Any) -> dict[str, Any]:
    return {
        "success": False,
        "terminal": True,
        "retryable": False,
        "error": message,
        "error_code": error_code,
        "status_code": status,
        **details,
    }


def _safe_request_id(value: Any) -> str:
    request_id = str(value or "").strip()
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-")
    if not request_id or len(request_id) > _STAGE_REQUEST_ID_MAX or any(char not in allowed for char in request_id):
        return ""
    return request_id


def _retired_tenant_field(value: Any) -> str:
    if not isinstance(value, Mapping):
        return ""
    retired = {"tenant", "tenant_id", "tenant_key", "tenant_scope"}
    for key in value:
        normalized = str(key).strip().casefold()
        if normalized in retired:
            return normalized
    return ""


def _cleanup_staged_locked(now: float) -> None:
    for request_id, terminal in list(_terminal_captures.items()):
        if float(terminal.get("expires_at", 0)) <= now:
            _terminal_captures.pop(request_id, None)
    for request_id, stage in list(_staged_captures.items()):
        if float(stage.get("expires_at", 0)) > now:
            continue
        if stage.get("status") == "committing":
            stage["cancel_requested"] = True
            continue
        _staged_captures.pop(request_id, None)
        record = _capabilities.get(str(stage.get("capability", "")))
        if record and record.get("staged_request_id") == request_id:
            record["used"] = True
            record.pop("staged_request_id", None)
        _remember_terminal_locked(
            request_id,
            stage,
            _result_error("capture_expired", "capture stage expired before commit", status=408),
            now=now,
        )


def _remember_terminal_locked(request_id: str, stage: Mapping[str, Any], result: Mapping[str, Any], *, now: float) -> None:
    terminal = dict(result)
    terminal.setdefault("request_id", request_id)
    _terminal_captures[request_id] = {
        "capability": str(stage.get("capability", "")),
        "result": terminal,
        "created_at": now,
        "expires_at": now + _TERMINAL_CAPTURE_TTL_SECONDS,
    }
    while len(_terminal_captures) > _MAX_TERMINAL_CAPTURES:
        oldest = min(_terminal_captures, key=lambda item: float(_terminal_captures[item].get("created_at", 0)))
        _terminal_captures.pop(oldest, None)


def _terminal_result_locked(request_id: str, capability: str, *, now: float) -> dict[str, Any] | None:
    terminal = _terminal_captures.get(request_id)
    if not terminal:
        return None
    if float(terminal.get("expires_at", 0)) <= now:
        _terminal_captures.pop(request_id, None)
        return None
    if terminal.get("capability") != str(capability):
        return _result_error("request_id_conflict", "capture request_id is already terminal for another capability", status=409)
    return dict(terminal.get("result", {}))


def _stage_cancel_requested(request_id: str, capability: str) -> bool:
    with _capability_lock:
        stage = _staged_captures.get(request_id)
        return bool(
            stage
            and stage.get("capability") == str(capability)
            and stage.get("cancel_requested")
        )


def _expire_staged_capture(request_id: str, capability: str) -> None:
    with _capability_lock:
        now = time.monotonic()
        stage = _staged_captures.get(request_id)
        if not stage or stage.get("capability") != str(capability) or float(stage.get("expires_at", 0)) > now:
            return
        if stage.get("status") == "committing":
            stage["cancel_requested"] = True
            return
        _staged_captures.pop(request_id, None)
        record = _capabilities.get(str(capability))
        if record and record.get("staged_request_id") == request_id:
            record["used"] = True
            record.pop("staged_request_id", None)
        _remember_terminal_locked(
            request_id,
            stage,
            _result_error("capture_expired", "capture stage expired before commit", status=408),
            now=now,
        )


def issue_capture_capability(
    config: Any,
    *,
    origin: str,
    tab_id: int | str | None = None,
    window_id: int | str | None = None,
) -> str:
    """Issue a short-lived capability bound to one extension origin and tab."""
    if not _enabled(config):
        raise CaptureProtocolError("unsupported", "current-tab browser bridge is disabled", status=501)
    normalized_origin = str(origin or "").strip()
    if not normalized_origin or not _origin_allowed(normalized_origin, config):
        raise CaptureProtocolError("permission_denied", "browser bridge origin is not permitted", status=403)
    if tab_id is None or str(tab_id).strip() == "":
        raise CaptureProtocolError("missing_tab_id", "current-tab capability requires an explicit tab_id", status=400)
    if window_id is None or str(window_id).strip() == "":
        raise CaptureProtocolError("missing_window_id", "current-tab capability requires an explicit window_id", status=400)
    token = secrets.token_urlsafe(32)
    now = time.monotonic()
    record = {
        "origin": normalized_origin,
        "tab_id": str(tab_id),
        "window_id": str(window_id),
        "expires_at": now + max(1.0, float(_setting(config, "capability_ttl_seconds"))),
        "created_at": now,
        "used": False,
    }
    with _capability_lock:
        _cleanup_staged_locked(now)
        for stale_token, stale in list(_capabilities.items()):
            if stale.get("used") or float(stale.get("expires_at", 0)) <= now:
                _capabilities.pop(stale_token, None)
        if len(_capabilities) >= 1024:
            oldest = min(_capabilities, key=lambda item: float(_capabilities[item].get("created_at", 0)))
            _capabilities.pop(oldest, None)
        _capabilities[token] = record
    return token


def _validate_capture_request_locked(
    capability: str,
    request: Mapping[str, Any],
    *,
    consume: bool = True,
    request_id: str = "",
) -> dict[str, Any]:
    """Validate a capability while the capability lock is held."""
    retired = _retired_tenant_field(request)
    if retired:
        return _result_error("invalid_request", f"retired capture field: {retired}")
    token = str(capability or "").strip()
    record = _capabilities.get(token)
    if not record:
        return _result_error("invalid_capability", "capture capability is invalid or expired", status=403)
    if record["used"]:
        return _result_error("capability_replayed", "capture capability has already been consumed", status=403)
    if time.monotonic() >= float(record["expires_at"]):
        record["used"] = True
        return _result_error("capability_expired", "capture capability has expired", status=403)
    reserved_request_id = str(record.get("staged_request_id", ""))
    if reserved_request_id and reserved_request_id != request_id:
        return _result_error("capability_replayed", "capture capability already has an active staged request", status=403)
    if str(request.get("origin", "")) != record["origin"]:
        return _result_error("origin_mismatch", "capture origin does not match capability", status=403)
    requested_tab = request.get("tab_id")
    if requested_tab is None or str(requested_tab).strip() == "":
        return _result_error("missing_tab_id", "capture requires the explicitly requested tab_id")
    if str(requested_tab) != record["tab_id"]:
        return _result_error("tab_mismatch", "capture tab does not match the explicitly requested tab", status=409)
    if record.get("window_id") is not None and str(request.get("window_id", "")).strip() == "":
        return _result_error("missing_window_id", "capture requires the explicitly requested window_id")
    if record.get("window_id") is not None and str(request.get("window_id")) != record["window_id"]:
        return _result_error("window_mismatch", "capture window does not match the explicitly requested window", status=409)
    if consume:
        record["used"] = True
        record.pop("staged_request_id", None)
    elif request_id:
        record["staged_request_id"] = request_id
    return {"success": True, "tab_id": record["tab_id"], "window_id": record.get("window_id")}


def validate_capture_request(
    capability: str,
    request: Mapping[str, Any],
) -> dict[str, Any]:
    """Consume a capability only after origin and selected tab all match."""
    with _capability_lock:
        _cleanup_staged_locked(time.monotonic())
        return _validate_capture_request_locked(capability, request)


def stage_capture(capability: str, payload: Mapping[str, Any], *, config: Any) -> dict[str, Any]:
    """Validate and hold a bounded capture until an explicit commit request."""
    if not _enabled(config):
        return _result_error("unsupported", "current-tab browser bridge is disabled", status=501)
    retired = _retired_tenant_field(payload)
    if retired:
        return _result_error("invalid_request", f"retired capture field: {retired}")
    request_id = _safe_request_id(payload.get("request_id")) if isinstance(payload, Mapping) else ""
    if not request_id:
        return _result_error("invalid_request_id", "staged capture requires a bounded request_id")
    request = {
        "origin": payload.get("origin", ""),
        "tab_id": payload.get("tab_id"),
        "window_id": payload.get("window_id"),
    }
    with _capability_lock:
        now = time.monotonic()
        _cleanup_staged_locked(now)
        terminal = _terminal_result_locked(request_id, capability, now=now)
        if terminal is not None:
            return terminal
        existing = _staged_captures.get(request_id)
        if existing:
            if existing.get("capability") != str(capability):
                return _result_error("request_id_conflict", "staged capture request_id is already in use", status=409)
            if existing.get("status") == "committing":
                return _result_error("capture_in_progress", "staged capture is already committing", status=409)
            return {"success": True, "staged": True, "request_id": request_id}
        checked_request = _validate_capture_request_locked(capability, request, consume=False, request_id=request_id)
        if not checked_request.get("success"):
            return checked_request
        checked_payload = validate_capture_payload(payload, config=config)
        if not checked_payload.get("success"):
            _capabilities[str(capability)].pop("staged_request_id", None)
            return checked_payload
        if len(_staged_captures) >= _MAX_STAGED_CAPTURES:
            _capabilities[str(capability)].pop("staged_request_id", None)
            return _result_error("staging_capacity", "capture staging capacity is temporarily exhausted", status=429)
        ttl = max(1.0, float(_setting(config, "capability_ttl_seconds")))
        _staged_captures[request_id] = {
            "capability": str(capability),
            "payload": checked_payload["payload"],
            "created_at": now,
            "expires_at": min(float(_capabilities[str(capability)]["expires_at"]), now + ttl),
            "status": "staged",
            "cancel_requested": False,
        }
        expiry = max(1.0, float(_staged_captures[request_id]["expires_at"]) - now)
        timer = threading.Timer(expiry, _expire_staged_capture, args=(request_id, str(capability)))
        timer.daemon = True
        timer.start()
    return {"success": True, "staged": True, "request_id": request_id}


def commit_staged_capture(
    capability: str,
    request: Mapping[str, Any],
    *,
    artifacts: Any,
    config: Any,
) -> dict[str, Any]:
    """Commit one staged capture with cancellation and terminal idempotence."""
    if not _enabled(config):
        return _result_error("unsupported", "current-tab browser bridge is disabled", status=501)
    retired = _retired_tenant_field(request)
    if retired:
        return _result_error("invalid_request", f"retired capture field: {retired}")
    request_id = _safe_request_id(request.get("request_id"))
    if not request_id:
        return _result_error("invalid_request_id", "capture commit requires a bounded request_id")
    with _capability_lock:
        now = time.monotonic()
        _cleanup_staged_locked(now)
        terminal = _terminal_result_locked(request_id, capability, now=now)
        if terminal is not None:
            return terminal
        stage = _staged_captures.get(request_id)
        if not stage:
            return _result_error("capture_stage_missing", "capture stage is missing or expired", status=409)
        if stage.get("capability") != str(capability):
            return _result_error("request_id_conflict", "capture request_id is already in use", status=409)
        consistency = request.get("capture_consistency")
        if consistency is not None and consistency not in ("unchanged", "changed_but_safe"):
            return _result_error("invalid_capture_consistency", "capture consistency is invalid", status=400)
        checked = _validate_capture_request_locked(capability, request, consume=False, request_id=request_id)
        if not checked.get("success"):
            return checked
        if consistency == "changed_but_safe":
            staged_payload = stage.get("payload")
            if isinstance(staged_payload, dict):
                staged_identity = staged_payload.get("capture_identity")
                if isinstance(staged_identity, dict):
                    staged_identity["consistency"] = "changed_but_safe"
        if stage.get("status") == "committing":
            return _result_error("capture_in_progress", "capture commit is already in progress", status=409)
        if stage.get("cancel_requested"):
            result = _result_error("capture_cancelled", "capture was cancelled before commit", status=409)
            _staged_captures.pop(request_id, None)
            _capabilities[str(capability)]["used"] = True
            _capabilities[str(capability)].pop("staged_request_id", None)
            _remember_terminal_locked(request_id, stage, result, now=now)
            return result
        stage["status"] = "committing"
    result = capture_to_artifacts(
        stage["payload"],
        artifacts=artifacts,
        config=config,
        cancel_check=lambda: _stage_cancel_requested(request_id, capability),
    )
    with _capability_lock:
        now = time.monotonic()
        current = _staged_captures.get(request_id, stage)
        if result.get("success") or result.get("error_code") == "capture_cancelled" or not result.get("retryable", False):
            _staged_captures.pop(request_id, None)
            record = _capabilities.get(str(capability))
            if record:
                record["used"] = True
                record.pop("staged_request_id", None)
            _remember_terminal_locked(request_id, current, result, now=now)
        else:
            current["status"] = "staged"
    result = dict(result)
    result.setdefault("request_id", request_id)
    return result


def abandon_staged_capture(capability: str, request: Mapping[str, Any]) -> dict[str, Any]:
    """Burn the capability and discard a staged capture without writing artifacts."""
    retired = _retired_tenant_field(request)
    if retired:
        return _result_error("invalid_request", f"retired capture field: {retired}")
    request_id = _safe_request_id(request.get("request_id"))
    if not request_id:
        return _result_error("invalid_request_id", "capture abandon requires a bounded request_id")
    with _capability_lock:
        now = time.monotonic()
        _cleanup_staged_locked(now)
        terminal = _terminal_result_locked(request_id, capability, now=now)
        if terminal is not None:
            return terminal
        stage = _staged_captures.get(request_id)
        if not stage:
            return _result_error("capture_stage_missing", "capture stage is missing or expired", status=409)
        if stage.get("capability") != str(capability):
            return _result_error("request_id_conflict", "capture request_id is already in use", status=409)
        checked = _validate_capture_request_locked(capability, request, consume=False, request_id=request_id)
        if not checked.get("success"):
            return checked
        if stage.get("status") == "committing":
            stage["cancel_requested"] = True
            return {"success": True, "cancel_requested": True, "request_id": request_id}
        _staged_captures.pop(request_id, None)
        record = _capabilities.get(str(capability))
        if record:
            record["used"] = True
            record.pop("staged_request_id", None)
        result = {"success": True, "abandoned": True, "request_id": request_id}
        _remember_terminal_locked(request_id, stage, result, now=now)
        return result


def _json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _contains_forbidden_keys(value: Any) -> bool:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            normalized = str(key).strip().lower()
            if normalized in _SENSITIVE_KEYS:
                return True
            if _contains_forbidden_keys(nested):
                return True
    elif isinstance(value, list):
        return any(_contains_forbidden_keys(item) for item in value)
    return False


def _validate_network_refs(runtime: Mapping[str, Any]) -> None:
    for field in ("network_refs", "network", "requests", "responses"):
        refs = runtime.get(field, [])
        if not isinstance(refs, list) or len(refs) > 128:
            raise CaptureProtocolError("invalid_runtime_refs", f"{field} must be a bounded list")
        for ref in refs:
            if not isinstance(ref, Mapping) or any(str(key).lower() in _NETWORK_BODY_KEYS for key in ref):
                raise CaptureProtocolError("credential_bearing_capture_fields", "credential-bearing capture fields are not allowed")


def _screenshot_bytes(value: Any, *, max_bytes: int) -> tuple[bytes, str]:
    if isinstance(value, Mapping):
        mime = str(value.get("mime_type", ""))
        encoded = str(value.get("data", ""))
    else:
        encoded = str(value or "")
        mime = ""
    if encoded.startswith("data:"):
        header, separator, encoded = encoded.partition(",")
        mime = header[5:].split(";", 1)[0].lower()
        if not separator:
            raise CaptureProtocolError("invalid_screenshot", "screenshot data URL is invalid")
    mime = mime or "image/png"
    if mime not in {"image/png", "image/jpeg", "image/webp"}:
        raise CaptureProtocolError("invalid_screenshot", "screenshot MIME type is unsupported")
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise CaptureProtocolError("invalid_screenshot", "screenshot is not valid base64") from exc
    if not decoded or len(decoded) > max_bytes:
        raise CaptureProtocolError("screenshot_too_large", "screenshot exceeds the bounded byte limit")
    return decoded, mime


def validate_capture_payload(payload: Mapping[str, Any], *, config: Any | None = None) -> dict[str, Any]:
    """Validate an extension payload without redacting DOM semantics."""
    if config is not None and not _enabled(config):
        return _result_error("unsupported", "current-tab browser bridge is disabled", status=501)
    if not isinstance(payload, Mapping):
        return _result_error("invalid_capture_payload", "capture payload must be an object")
    retired = _retired_tenant_field(payload)
    if retired:
        return _result_error("invalid_request", f"retired capture field: {retired}")
    if "capture_error" in payload:
        return capture_failure(str(payload.get("capture_error", "unsupported")))
    try:
        if _json_size(payload) > int(_setting(config or {}, "max_payload_bytes")):
            return _result_error("payload_too_large", "capture payload exceeds the bounded byte limit", status=413)
    except (TypeError, ValueError, OverflowError):
        return _result_error("invalid_capture_payload", "capture payload is not serializable")
    if _contains_forbidden_keys(payload):
        return _result_error("credential_bearing_capture_fields", "credential-bearing capture fields are not allowed")
    if "tab_id" not in payload:
        return _result_error("missing_tab_id", "current-tab capture requires the explicitly selected tab_id")
    if payload.get("tab_id") is None or str(payload.get("tab_id")).strip() == "":
        return _result_error("missing_tab_id", "current-tab capture requires the explicitly selected tab_id")
    if "captured_at" in payload and not _safe_capture_timestamp(payload.get("captured_at")):
        return _result_error("invalid_capture_timestamp", "capture timestamp is invalid or unbounded")
    privacy_mode = payload.get("privacy_mode", "full_local_capture")
    if type(privacy_mode) is not str or privacy_mode not in {"full_local_capture", "privacy_redacted", "screenshot_only"}:
        return _result_error("unsupported_privacy_mode", "capture privacy mode is not supported")
    if payload.get("privacy_notice_acknowledged") is not True:
        return _result_error("capture_consent_required", "capture requires explicit notice acknowledgement")
    if privacy_mode == "full_local_capture" and payload.get("full_capture_acknowledged") is not True:
        return _result_error("full_capture_confirmation_required", "full capture requires a separate acknowledgement")
    redaction_manifest = payload.get("redaction_manifest", {})
    allowed_redaction_fields = {
        "credential", "personal", "form_field", "sensitive_attribute", "url_path_segments",
        "url_query", "url_fragment", "screenshot_regions",
    }
    if not isinstance(redaction_manifest, Mapping) or any(
        key not in allowed_redaction_fields or type(value) is not int or value < 0 or value > 1_000_000
        for key, value in redaction_manifest.items()
    ):
        return _result_error("invalid_redaction_manifest", "redaction manifest must contain bounded category counts only")
    screenshot_redaction = payload.get("screenshot_redaction", "none")
    if privacy_mode == "privacy_redacted":
        if screenshot_redaction != "opaque_region_mask":
            return _result_error("screenshot_redaction_required", "privacy-redacted capture requires an opaque screenshot mask")
        if type(payload.get("screenshot_redaction_regions")) is not int or payload.get("screenshot_redaction_regions") < 0:
            return _result_error("invalid_screenshot_redaction", "masked screenshot region count is invalid")
        if redaction_manifest.get("screenshot_regions") != payload.get("screenshot_redaction_regions"):
            return _result_error("invalid_screenshot_redaction", "screenshot mask count must match the redaction manifest")
    elif screenshot_redaction != "none":
        return _result_error("invalid_screenshot_redaction", "only privacy-redacted captures may declare screenshot masks")
    try:
        _screenshot_bytes(payload.get("screenshot"), max_bytes=int(_setting(config or {}, "max_screenshot_bytes")))
    except CaptureProtocolError as exc:
        return _result_error(exc.error_code, str(exc), status=exc.status)
    dom = payload.get("dom")
    if not isinstance(dom, Mapping):
        return _result_error("invalid_dom", "current-tab capture requires a DOM object")
    expected_dom_redaction = "deterministic" if privacy_mode == "privacy_redacted" else "none"
    if dom.get("redaction") != expected_dom_redaction:
        return _result_error("missing_dom_redaction" if "redaction" not in dom else "semantic_dom_redaction_not_allowed", f"{privacy_mode} requires DOM redaction={expected_dom_redaction}")
    html = dom.get("html")
    if not isinstance(html, str):
        return _result_error("invalid_dom", "live DOM html must be a string")
    elements_value = dom.get("elements")
    if privacy_mode == "screenshot_only" and (html or elements_value):
        return _result_error("screenshot_only_contains_dom", "screenshot-only mode cannot include DOM content or elements")
    if len(html) > int(_setting(config or {}, "max_dom_chars")):
        return _result_error("dom_too_large", "live DOM exceeds the bounded character limit", status=413)
    snapshot_digest = dom.get("snapshot_digest")
    if snapshot_digest is not None:
        if type(snapshot_digest) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", snapshot_digest):
            return _result_error("invalid_dom_snapshot_digest", "DOM snapshot digest is invalid")
        expected_digest = "sha256:" + hashlib.sha256(html.encode("utf-8")).hexdigest()
        if snapshot_digest != expected_digest:
            return _result_error("dom_snapshot_digest_mismatch", "DOM snapshot digest does not match the stored snapshot", status=409)
    derived_origin = _safe_origin(payload.get("url"))
    if not derived_origin:
        return _result_error("invalid_target_origin", "current-tab capture requires a valid target origin")
    if "target_origin" in payload and _safe_origin(payload.get("target_origin")) != derived_origin:
        return _result_error("target_origin_mismatch", "target-origin provenance does not match the captured page", status=409)
    identity = payload.get("capture_identity")
    if not isinstance(identity, Mapping):
        return _result_error("invalid_capture_identity", "capture requires bounded initial and final document identity")
    declared_consistency = identity.get("consistency", "unchanged")
    if declared_consistency not in ("unchanged", "changed_but_safe"):
        return _result_error("invalid_capture_consistency", "capture consistency is invalid")
    initial_identity = _capture_identity(identity.get("initial"))
    final_identity = _capture_identity(identity.get("final"))
    if initial_identity is None or final_identity is None:
        return _result_error("invalid_capture_identity", "capture document identity is invalid or unbounded")
    if not initial_identity["relevant_state_complete"] or not final_identity["relevant_state_complete"]:
        return _result_error("unverifiable", "the page state could not be verified completely", status=409, fallback=False)
    if not initial_identity["interaction_observed"] or not final_identity["interaction_observed"]:
        return _result_error("unverifiable", "page interactions could not be observed", status=409, fallback=False)
    if (initial_identity["url"], initial_identity["target_origin"], initial_identity["document_id"], initial_identity["document_token"]) != (
        final_identity["url"], final_identity["target_origin"], final_identity["document_id"], final_identity["document_token"]
    ):
        return _result_error("target_changed", "the explicitly requested tab navigated during capture", status=409, fallback=False)
    if any(initial_identity[key] != final_identity[key] for key in (
        "interaction_revision", "history_state_token", "viewport_token", "relevant_state_token"
    )):
        return _result_error("target_changed", "the page target or interaction changed during capture", status=409, fallback=False)
    capture_consistency = "changed_but_safe" if any(
        initial_identity[key] != final_identity[key] for key in ("content_revision", "document_state_token")
    ) or declared_consistency == "changed_but_safe" else "unchanged"
    if initial_identity["url"] != str(payload.get("url", "")) or initial_identity["target_origin"] != derived_origin:
        return _result_error("target_changed", "capture identity does not match the captured page", status=409, fallback=False)
    elements = dom.get("elements")
    if not isinstance(elements, list):
        return _result_error("missing_dom_elements", "live DOM requires a stable elements list")
    if len(elements) > int(_setting(config or {}, "max_elements")):
        return _result_error("too_many_elements", "live DOM contains too many stable elements", status=413)
    element_ids: set[str] = set()
    for element in elements:
        if not isinstance(element, Mapping) or not str(element.get("element_id", "")).strip():
            return _result_error("missing_dom_element_id", "every live DOM element requires a stable element_id")
        element_id = str(element["element_id"])
        if element_id in element_ids:
            return _result_error("duplicate_dom_element_id", "stable DOM element_id values must be unique")
        element_ids.add(element_id)
    for field in ("accessibility", "computed_styles", "runtime"):
        if field in payload and not isinstance(payload[field], Mapping):
            return _result_error("invalid_capture_payload", f"{field} must be an object")
    if privacy_mode == "screenshot_only":
        accessibility = payload.get("accessibility", {})
        styles = payload.get("computed_styles", {})
        runtime_value = payload.get("runtime", {})
        if accessibility not in ({}, {"snapshot": []}) or styles or runtime_value not in ({}, {"console_refs": [], "network_refs": []}):
            return _result_error("screenshot_only_contains_dom", "screenshot-only mode cannot include DOM, accessibility, style, or runtime content")
    runtime = payload.get("runtime", {})
    if isinstance(runtime, Mapping):
        try:
            _validate_network_refs(runtime)
            if _json_size(runtime) > int(_setting(config or {}, "max_context_chars")):
                return _result_error("runtime_too_large", "runtime refs exceed the bounded character limit", status=413)
        except CaptureProtocolError as exc:
            return _result_error(exc.error_code, str(exc), status=exc.status)
    normalized_payload = dict(payload)
    normalized_identity = dict(identity)
    normalized_identity.update({"initial": initial_identity, "final": final_identity, "consistency": capture_consistency})
    normalized_payload["capture_identity"] = normalized_identity
    return {"success": True, "payload": normalized_payload}


def capture_failure(error_code: str) -> dict[str, Any]:
    code = str(error_code or "unsupported").strip().lower()
    status = CAPTURE_ERROR_STATUSES.get(code, 400)
    messages = {
        "unsupported": "current-tab browser capture is unsupported",
        "permission_denied": "browser denied capture permission",
        "closed_tab": "the explicitly requested tab is closed or unavailable",
        "tab_mismatch": "the active tab changed during capture; no fallback tab was captured",
        "window_mismatch": "the active browser window changed during capture",
        "target_changed": "the explicitly requested tab navigated during capture; no artifact was committed",
        "unverifiable": "the page state could not be verified completely; no artifact was committed",
        "timeout": "current-tab capture timed out",
    }
    return _result_error(code, messages.get(code, "current-tab capture failed"), status=status, fallback=False)


def _safe_url(value: Any) -> str:
    parsed = urlsplit(str(value or ""))
    origin = _safe_origin(value)
    if not origin:
        return ""
    path_segments = []
    for segment in parsed.path.split("/"):
        decoded = unquote(segment)
        sensitive = (
            len(decoded) >= 24
            or bool(re.search(r"(?:token|secret|signature|(?:^|[-_])auth(?:[-_]|$)|api[-_]?key)\s*[:=_-]", decoded, re.IGNORECASE))
            or bool(re.match(r"(?:eyJ[A-Za-z0-9_-]{8,}\.|gh[pousr]_|sk-|AKIA[A-Z0-9]{16})", decoded))
        )
        path_segments.append("~redacted~" if sensitive else segment)
    return f"{origin}{'/'.join(path_segments)}"[:4096]


def _safe_origin(value: Any) -> str:
    parsed = urlsplit(str(value or ""))
    if parsed.username or parsed.password or not parsed.scheme or not parsed.netloc:
        return ""
    try:
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return ""
    if not host:
        return ""
    host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    scheme = parsed.scheme.lower()
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    origin = f"{scheme}://{host.lower()}" + (f":{port}" if port is not None else "")
    return origin if len(origin) <= 256 else ""



def _safe_capture_timestamp(value: Any) -> str:
    raw = str(value or "")
    if not raw or len(raw) > 64:
        return ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        return ""
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _capture_identity(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    url = str(value.get("url", ""))
    origin = _safe_origin(value.get("target_origin"))
    token = str(value.get("document_token", ""))
    state_token = str(value.get("document_state_token", ""))
    if not url or len(url) > 4096 or not origin or not token or len(token) > 256 or not state_token or len(state_token) > 256:
        return None
    document_id = value.get("document_id", token)
    content_revision = value.get("content_revision", "")
    interaction_revision = value.get("interaction_revision", "")
    relevant_state_token = value.get("relevant_state_token", "")
    history_state_token = value.get("history_state_token", "")
    viewport_token = value.get("viewport_token", "")
    relevant_state_complete = value.get("relevant_state_complete")
    interaction_observed = value.get("interaction_observed")
    if (type(document_id) is not str or len(document_id) > 256 or not document_id
            or type(content_revision) is not str or len(content_revision) > 128
            or type(interaction_revision) is not str or len(interaction_revision) > 128
            or type(relevant_state_token) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", relevant_state_token)
            or type(history_state_token) is not str or not re.fullmatch(r"[0-9a-f]{64}", history_state_token)
            or type(viewport_token) is not str or len(viewport_token) > 128
            or type(relevant_state_complete) is not bool or type(interaction_observed) is not bool):
        return None
    return {"url": url, "target_origin": origin, "document_id": document_id,
            "document_token": token, "content_revision": content_revision,
            "interaction_revision": interaction_revision, "document_state_token": state_token,
            "relevant_state_token": relevant_state_token, "history_state_token": history_state_token,
            "viewport_token": viewport_token, "relevant_state_complete": relevant_state_complete,
            "interaction_observed": interaction_observed}


def _safe_runtime(runtime: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if isinstance(runtime.get("console_refs"), list):
        result["console_refs"] = [str(item)[:160] for item in runtime["console_refs"][:128]]
    if isinstance(runtime.get("network_refs"), list):
        refs: list[dict[str, Any]] = []
        for raw in runtime["network_refs"][:128]:
            if not isinstance(raw, Mapping):
                continue
            ref = {key: raw[key] for key in ("request_id", "method", "status", "type", "initiator", "resource_type") if key in raw}
            if "url" in raw:
                ref["url"] = _safe_url(raw["url"])
            refs.append(ref)
        result["network_refs"] = refs
    for key in ("console_artifact_id", "network_artifact_id"):
        if runtime.get(key):
            result[key] = str(runtime[key])[:160]
    return result


def capture_to_artifacts(
    payload: Mapping[str, Any],
    *,
    artifacts: Any,
    config: Any,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    checked = validate_capture_payload(payload, config=config)
    if not checked.get("success"):
        return checked
    value = checked["payload"]
    try:
        if cancel_check and cancel_check():
            return _result_error("capture_cancelled", "capture was cancelled before artifact write", status=409)
        screenshot, mime = _screenshot_bytes(value["screenshot"], max_bytes=int(_setting(config, "max_screenshot_bytes")))
        privacy_mode = str(value.get("privacy_mode", "full_local_capture"))
        raw_dom = dict(value["dom"])
        if privacy_mode == "privacy_redacted":
            raw_dom["redaction_manifest"] = dict(value.get("redaction_manifest", {}))
        projection_dom = {
            "redaction": raw_dom.get("redaction", "none"),
            "html": str(raw_dom.get("html", ""))[:6_000],
            "elements": [
                {key: str(element[key])[:256] for key in ("element_id", "tag", "id", "role") if key in element}
                for element in raw_dom.get("elements", [])[:128]
                if isinstance(element, Mapping)
            ],
            "element_count_total": int(raw_dom.get("element_count_total", len(raw_dom.get("elements", [])))),
            "element_count_selected": int(raw_dom.get("element_count_selected", len(raw_dom.get("elements", [])))),
            "coverage_incomplete": bool(raw_dom.get("coverage_incomplete", False)),
            "projection_truncated": len(str(raw_dom.get("html", ""))) > 6_000,
            "selection_reason": str(raw_dom.get("selection_reason", ""))[:512],
        }
        if privacy_mode == "privacy_redacted":
            projection_dom["redaction_manifest"] = dict(value.get("redaction_manifest", {}))
        projection_dom["projection_truncated"] = projection_dom["projection_truncated"] or len(raw_dom.get("elements", [])) > len(projection_dom["elements"])
        projection_dom["omitted_element_count"] = max(0, len(raw_dom.get("elements", [])) - len(projection_dom["elements"]))
        projection_dom["review_completeness"] = (
            "partial" if projection_dom["projection_truncated"] or projection_dom["coverage_incomplete"] else "complete"
        )
        projection_json = json.dumps(projection_dom, ensure_ascii=False, separators=(",", ":"))
        while len(projection_json) > VISION_MAX_BUNDLE_CHARS and projection_dom["elements"]:
            projection_dom["elements"].pop()
            projection_dom["omitted_element_count"] += 1
            projection_dom["projection_truncated"] = True
            projection_json = json.dumps(projection_dom, ensure_ascii=False, separators=(",", ":"))
        if len(projection_json) > VISION_MAX_BUNDLE_CHARS:
            projection_dom["html"] = projection_dom["html"][:1_000]
            projection_dom["projection_truncated"] = True
            projection_json = json.dumps(projection_dom, ensure_ascii=False, separators=(",", ":"))
        review_ready = len(screenshot) <= VISION_MAX_IMAGE_BYTES and len(projection_json) <= VISION_MAX_BUNDLE_CHARS
        review_reasons = []
        if len(screenshot) > VISION_MAX_IMAGE_BYTES:
            review_reasons.append("screenshot_exceeds_vision_image_limit")
        if not review_ready:
            review_reasons.append("review_projection_exceeds_vision_context_limit")
        review_completeness = projection_dom["review_completeness"]
        review_recovery = []
        if len(screenshot) > VISION_MAX_IMAGE_BYTES:
            review_recovery.append("recapture_at_smaller_viewport_or_image_scale")
        if review_completeness == "partial":
            review_recovery.append("capture_focused_region_for_complete_review")
        retention_seconds = getattr(artifacts, "ttl_seconds", None)
        if type(retention_seconds) is not int or retention_seconds < 0:
            retention_seconds = None
        if privacy_mode == "screenshot_only":
            payload_includes = ["screenshot"]
            notice = "Only the screenshot and limited sanitized page metadata are stored locally."
        elif privacy_mode == "privacy_redacted":
            payload_includes = ["screenshot", "deterministically_redacted_dom", "accessibility", "computed_styles", "runtime_refs_without_console_text"]
            notice = "Recognized secrets, contact addresses, form fields, and screenshot regions are deterministically masked; unknown secrets may remain."
        else:
            payload_includes = ["screenshot", "raw_dom", "accessibility", "computed_styles", "runtime_refs"]
            notice = "Screenshot and unredacted page DOM are stored in the local artifact store."
        privacy = {
            "mode": privacy_mode,
            "stored_locally": True,
            "redaction": raw_dom.get("redaction", "none"),
            "redaction_manifest": dict(value.get("redaction_manifest", {})),
            "screenshot_redaction": value.get("screenshot_redaction", "none"),
            "screenshot_redaction_regions": value.get("screenshot_redaction_regions", 0),
            "payload_includes": payload_includes,
            "retention_seconds": retention_seconds,
            "notice": notice,
            "sharing_confirmation_required": True,
            "local_only_transport": True,
        }
        capture_id = secrets.token_hex(16)
        with artifacts.batch( cancel_check=cancel_check) as batch:
            dom_id = batch.put_json(raw_dom, kind="browser-dom")
            projection_id = batch.put_json(projection_dom, kind="browser-dom-review-projection")
            accessibility_id = batch.put_json(dict(value.get("accessibility", {})), kind="browser-accessibility")
            styles_id = batch.put_json(dict(value.get("computed_styles", {})), kind="browser-computed-styles")
            runtime_id = batch.put_json(_safe_runtime(value.get("runtime", {})), kind="browser-runtime")
            screenshot_id = batch.put_bytes(screenshot, kind="browser-screenshot", mime_type=mime)
            initial_identity = _capture_identity(value.get("capture_identity", {}).get("initial"))
            bundle = {

                "version": 1,
                "source": "current-tab",
                "capture_id": capture_id,
                "tab_id": str(value["tab_id"]),
                "page": {
                    "url": _safe_url(value.get("url")),
                    "title": "Screenshot-only capture" if privacy_mode == "screenshot_only" else str(value.get("title", ""))[:512],
                },
                "provenance": {
                    "captured_at": _safe_capture_timestamp(value.get("captured_at"))
                    or datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                    "target_origin": initial_identity["target_origin"] if initial_identity else "",
                    "document_id": initial_identity["document_id"] if initial_identity else "",
                    "document_token": initial_identity["document_token"] if initial_identity else "",
                    "content_revision": initial_identity["content_revision"] if initial_identity else "",
                    "interaction_revision": initial_identity["interaction_revision"] if initial_identity else "",
                    "document_state_token": initial_identity["document_state_token"] if initial_identity else "",
                    "capture_consistency": value.get("capture_identity", {}).get("consistency", "unchanged"),
                },

                "screenshot": {"artifact_id": screenshot_id, "mime_type": mime},
                "dom": {"artifact_id": projection_id, "format": "live-dom-review-projection", "redaction": projection_dom["redaction"],
                        "raw_dom_artifact_id": dom_id, "review_completeness": review_completeness,
                        "omitted_element_count": projection_dom["omitted_element_count"]},
                "accessibility": {"artifact_id": accessibility_id, "format": "accessibility-snapshot"},
                "computed_styles": {"artifact_id": styles_id, "format": "computed-styles"},
                "runtime": {"artifact_id": runtime_id, "format": "runtime-refs"},
                "viewport": dict(value.get("viewport", {})) if isinstance(value.get("viewport"), Mapping) else {},
                "capture_success": True,
                "review_ready": review_ready,
                "review_not_ready_reasons": review_reasons,
                "review_recovery": review_recovery,
                "review_completeness": review_completeness,
                "screenshot_transform": "opaque_region_mask" if privacy_mode == "privacy_redacted" else "none",
                "privacy": privacy,
            }
            bundle_id = batch.put_json(bundle, kind="frontend-review-bundle")
    except ArtifactBatchCancelled:
        return _result_error("capture_cancelled", "capture was cancelled during artifact write", status=409)
    except Exception:
        return _result_error("artifact_store_error", "browser capture artifact storage failed; retry the request", status=503)
    return {
        "success": True,
        "bundle_artifact_id": bundle_id,
        "screenshot_artifact_id": screenshot_id,
        "raw_dom_artifact_id": dom_id,
        "review_dom_projection_id": projection_id,
        "accessibility_artifact_id": accessibility_id,
        "computed_styles_artifact_id": styles_id,
        "runtime_artifact_id": runtime_id,
        "page": bundle["page"],
        "tab_id": bundle["tab_id"],
        "capture_success": True,
        "review_ready": review_ready,
        "review_not_ready_reasons": review_reasons,
        "review_recovery": review_recovery,
        "review_completeness": review_completeness,
        "screenshot_transform": "opaque_region_mask" if privacy_mode == "privacy_redacted" else "none",
        "privacy": privacy,
    }
