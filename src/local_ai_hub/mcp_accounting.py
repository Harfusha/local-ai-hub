from __future__ import annotations

import functools
import inspect
import ntpath
import os
import queue
import threading
import time
from typing import Any

from local_ai_hub.token_accounting import json_tokens
from .telemetry_modes import telemetry_mode_settings

__all__ = [
    "current_accounting_time",
    "functools",
    "inspect",
    "normalize_accounting_root",
    "ntpath",
    "os",
    "schema_descriptor",
    "time",
    "tool_catalog_schema_tokens",
]


def schema_descriptor(tool_name: str, fn_lookup: Any = None, desc_map: Any = None) -> dict[str, Any]:
    """Return one stable public-tool descriptor for token-cost estimation."""
    try:
        fn = None
        if callable(fn_lookup):
            fn = fn_lookup(tool_name)
        elif isinstance(fn_lookup, dict):
            fn = fn_lookup.get(tool_name)
        elif hasattr(fn_lookup, "get"):
            fn = fn_lookup.get(tool_name)

        builder = None
        if isinstance(desc_map, dict):
            builder = desc_map.get(tool_name)
        elif hasattr(desc_map, "get"):
            builder = desc_map.get(tool_name)
        elif callable(desc_map):
            try:
                builder = desc_map(tool_name)
            except Exception:
                builder = desc_map

        description = builder() if callable(builder) else ((getattr(fn, "__doc__", "") or "") if fn is not None else "")
        signature = str(inspect.signature(fn)) if callable(fn) else ""
        return {"name": tool_name, "description": str(description or ""), "signature": signature}
    except Exception:
        return {"name": tool_name}


def tool_catalog_schema_tokens(
    desc_map: Any,
    disabled_tools: set[str] | None = None,
    fn_lookup: Any = None,
) -> int:
    """Estimate enabled MCP schema exposure once per process.

    Hosts differ in how often the catalog is re-injected, so this value is kept as
    a separate conservative/upper-bound adjustment rather than folded into the
    default protocol cost.
    """
    try:
        disabled = set(disabled_tools or [])
        map_obj = desc_map if isinstance(desc_map, (dict, list, set, tuple)) else {}
        names = [name for name in map_obj if name not in disabled]
        return json_tokens({"tools": [schema_descriptor(name, fn_lookup=fn_lookup, desc_map=desc_map) for name in names]})
    except Exception:
        return 0


def normalize_accounting_root(raw_root: Any) -> str:
    """Validate and return absolute root path string if valid, else empty string."""
    if isinstance(raw_root, str) and (os.path.isabs(raw_root) or ntpath.isabs(raw_root)):
        return raw_root
    return ""


def current_accounting_time() -> float:
    """Return current timestamp for accounting events."""
    return time.time()


class _ProtocolAccountingReporter:
    """Non-blocking MCP-boundary telemetry reporter.

    Tool accounting must never add foreground latency, so calls enqueue a tiny
    metadata-only event. A lazy daemon batches events to the hub. If the hub is
    unavailable, accounting is dropped rather than delaying the agent.
    """

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[dict[str, Any], Any] | None] = queue.Queue(maxsize=2048)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._closed = False
        self._dropped_events = 0
        self._server_accepted_events = 0
        self._server_rejected_events = 0
        self._policy_discarded_events = 0
        self._outcome_unknown_events = 0
        self._inflight_events = 0

    def _discard_pending(self) -> int:
        count = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return count
            if item is not None:
                count += 1

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="local-ai-token-accounting", daemon=True)
            try:
                self._thread.start()
            except RuntimeError:
                self._thread = None
                self._dropped_events += self._discard_pending()

    def record(self, event: dict[str, Any]) -> None:
        from . import mcp_server as services_module
        if not telemetry_mode_settings(services_module.CFG)[1]:
            return
        # A queued report must keep the client that owned it at enqueue time;
        # CLIENT can be replaced during controlled reconfiguration or tests.
        with self._lock:
            if self._closed:
                self._dropped_events += 1
                return
            try:
                self._queue.put_nowait((dict(event), services_module.CLIENT))
            except services_module.queue.Full:
                self._dropped_events += 1
        self._ensure_worker()

    def diagnostic_snapshot(self, *, enabled: bool) -> dict[str, Any]:
        """Return process-local queue accounting without exposing event content."""
        with self._lock:
            if not enabled:
                return {
                    "state": "disabled",
                    "scope": "process",
                    "queue_capacity": None,
                    "queue_depth": None,
                    "dropped_events": None,
                    "server_accepted_events": None,
                    "server_rejected_events": None,
                    "policy_discarded_events": None,
                    "outcome_unknown_events": None,
                    "inflight_events": None,
                }
            return {
                "state": "enabled",
                "scope": "process",
                "queue_capacity": self._queue.maxsize,
                "queue_depth": self._queue.qsize(),
                "dropped_events": self._dropped_events,
                # Accepted means acknowledged by the server's collector, not
                # independently verified durable storage.
                "server_accepted_events": self._server_accepted_events,
                "server_rejected_events": self._server_rejected_events,
                "policy_discarded_events": self._policy_discarded_events,
                "outcome_unknown_events": self._outcome_unknown_events,
                "inflight_events": self._inflight_events,
            }

    def _send(self, events: list[dict[str, Any]], *, client: Any = None) -> None:
        from . import mcp_server as services_module
        if not events:
            return
        size = len(events)
        accepted = rejected = policy = unknown = local_drop = 0
        transport_attempted = False
        with self._lock:
            self._inflight_events += size
        try:
            if not telemetry_mode_settings(services_module.CFG)[1]:
                policy = size
                return
            try:
                mode_state_dir = services_module.configured_state_dir(services_module.CFG, create=False)
                mode_snapshot = services_module.load_operational_mode(mode_state_dir)
                if mode_snapshot.mode != "active":
                    policy = size
                    return
            except Exception:
                pass
            # Recheck detail at the actual transport boundary, after mode I/O;
            # a known disabled mode need not reread diagnostic settings.
            if not services_module.detailed_diagnostics_enabled(services_module.CFG):
                events = [
                    {key: value for key, value in event.items() if key != "request_id"}
                    for event in events
                ]
            operational_context = services_module._CURRENT_OPERATIONAL_CONTEXT
            operational_token = operational_context.set(("telemetry", False))
            try:
                # The exact batch receipt is authoritative for server admission,
                # not for durable writes. A missing or malformed receipt cannot
                # distinguish acceptance from loss and is never replayed here.
                # Keep independent concurrent batches distinct in HubClient.
                transport_attempted = True
                receipt = (services_module.CLIENT if client is None else client).post(
                    "/api/telemetry/tool-accounting",
                    {"batch_id": f"{services_module.os.getpid()}-{services_module.time.time_ns()}", "events": list(events)},
                    timeout=0.25,
                )
                if isinstance(receipt, dict) and receipt.get("success") is True:
                    a, r = receipt.get("accepted"), receipt.get("rejected")
                    if type(a) is int and type(r) is int and a >= 0 and r >= 0 and a + r == size:
                        accepted, rejected = a, r
                        return
                if (isinstance(receipt, dict) and receipt.get("success") is False
                        and receipt.get("outcome_unknown") is not True
                        and (receipt.get("request_not_sent") is True
                             or receipt.get("operation_not_started") is True)):
                    local_drop = size
                    return
                unknown = size
            finally:
                operational_context.reset(operational_token)
        except Exception:
            # Best effort only: no foreground backpressure or retry on an
            # unknown receipt, because the server may already have accepted it.
            if accepted + rejected != size and policy != size and local_drop != size:
                if transport_attempted:
                    unknown = size
                else:
                    local_drop = size
        finally:
            with self._lock:
                self._inflight_events -= size
                self._server_accepted_events += accepted
                self._server_rejected_events += rejected
                self._dropped_events += rejected + local_drop
                self._policy_discarded_events += policy
                self._outcome_unknown_events += unknown

    def _send_batch(self, batch: list[tuple[dict[str, Any], Any]]) -> None:
        client_batches: dict[int, tuple[Any, list[dict[str, Any]]]] = {}
        for event, client in batch:
            client_batches.setdefault(id(client), (client, []))[1].append(event)
        for client, events in client_batches.values():
            self._send(events, client=client)

    def _run(self) -> None:
        from . import mcp_server as services_module
        batch: list[tuple[dict[str, Any], Any]] = []
        idle_since = services_module.time.monotonic()
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.35)
                if item is None:
                    break
                batch.append(item)
                idle_since = services_module.time.monotonic()
            except services_module.queue.Empty:
                pass
            while len(batch) < 32:
                try:
                    item = self._queue.get_nowait()
                    if item is None:
                        break
                    batch.append(item)
                except services_module.queue.Empty:
                    break
            if batch:
                self._send_batch(batch)
                batch.clear()
            if services_module.time.monotonic() - idle_since > 15.0:
                # Retire atomically with submit/start. A record that races with
                # retirement either makes the queue non-empty here or observes
                # _thread=None in _ensure_worker and starts a replacement.
                with self._lock:
                    if self._queue.empty() and self._thread is services_module.threading.current_thread():
                        self._thread = None
                        return
        if batch:
            self._send_batch(batch)
        if self._closed:
            self._finish_pending_shutdown()
        with self._lock:
            if self._thread is services_module.threading.current_thread():
                self._thread = None

    def _finish_pending_shutdown(self) -> None:
        from . import mcp_server as services_module
        remaining: list[tuple[dict[str, Any], Any]] = []
        while len(remaining) < 64:
            try:
                item = self._queue.get_nowait()
                if item is not None:
                    remaining.append(item)
            except services_module.queue.Empty:
                break
        if remaining:
            self._send_batch(remaining)
        # Shutdown sends at most one bounded batch. Account for the rest
        # without issuing additional network requests.
        abandoned = 0
        while True:
            try:
                item = self._queue.get_nowait()
            except services_module.queue.Empty:
                break
            if item is not None:
                abandoned += 1
        if abandoned:
            self._count_delivery("_dropped_events", abandoned)

    def close(self) -> None:
        from . import mcp_server as services_module
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop.set()
            thread = self._thread
        # Wake an idle worker immediately, before interpreter finalization.
        try:
            self._queue.put_nowait(None)
        except services_module.queue.Full:
            pass
        if thread is not None and thread.is_alive() and thread is not services_module.threading.current_thread():
            thread.join(timeout=2.0)
            if thread.is_alive():
                with self._lock:
                    self._dropped_events += self._discard_pending()
                return
        remaining: list[tuple[dict[str, Any], Any]] = []
        while len(remaining) < 64:
            try:
                item = self._queue.get_nowait()
                if item is not None:
                    remaining.append(item)
            except services_module.queue.Empty:
                break
        if remaining:
            self._send_batch(remaining)
        with self._lock:
            self._dropped_events += self._discard_pending()
        client = getattr(self, "_client", None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
