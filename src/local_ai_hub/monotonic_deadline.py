from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Iterator
from typing import Any
import math
import threading
import time


class DeadlineExceededError(TimeoutError):
    """Raised when an operation exceeds its monotonic wall-clock deadline."""


class MonotonicDeadline:
    """Tracks a single monotonic wall-clock deadline across downstream call trees."""

    def __init__(self, timeout_seconds: float | None = None, *, deadline: float | None = None) -> None:
        self._lock = threading.Lock()
        if deadline is not None:
            if (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                    or not math.isfinite(deadline)):
                raise ValueError("deadline must be a finite float")
            self._deadline = float(deadline)
        elif timeout_seconds is not None:
            if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                    or not math.isfinite(timeout_seconds)):
                raise ValueError("timeout_seconds must be a finite float")
            self._deadline = time.monotonic() + max(0.0, float(timeout_seconds))
            if not math.isfinite(self._deadline):
                raise ValueError("timeout_seconds must produce a finite deadline")
        else:
            self._deadline = float("inf")

    @classmethod
    def from_timeout(cls, timeout: float | None) -> MonotonicDeadline:
        return cls(timeout_seconds=timeout)

    @classmethod
    def from_deadline(cls, deadline: float | None) -> MonotonicDeadline:
        return cls(deadline=deadline)

    @property
    def deadline(self) -> float:
        return self._deadline

    def shorten_to(self, other: MonotonicDeadline) -> None:
        """Shorten this shared deadline so active downstream scopes see the change."""
        with self._lock:
            self._deadline = min(self._deadline, other.deadline)

    @property
    def remaining_seconds(self) -> float:
        if self._deadline == float("inf"):
            return float("inf")
        return max(0.0, self._deadline - time.monotonic())

    def check(self, operation: str = "operation") -> None:
        """Raise DeadlineExceededError if the deadline has expired."""
        if self.is_expired:
            raise DeadlineExceededError(f"{operation} exceeded monotonic deadline")

    @property
    def is_expired(self) -> bool:
        return time.monotonic() >= self._deadline

    def remaining_or_default(self, default: float) -> float:
        """Return remaining seconds clamped by default."""
        rem = self.remaining_seconds
        if rem == float("inf"):
            return default
        return min(rem, default)


# Fixed internal timings: never serialize a prompt, model ID, endpoint, or user input.
_RELEVANCE_STAGES = frozenset({"worker", "generation", "candidate_prepare", "generation_body",
    "resident_hint", "resident_submit", "dispatch_verify", "gpu_sample_wait", "resource_status",
    "router_inventory", "provider_inventory", "listener_identity", "provider_request"})
_RELEVANCE_REASONS = frozenset({"resident_basalt_unavailable", "resource_pressure", "vram_telemetry_unavailable",
    "vram_telemetry_stale", "battery_saver", "queue_limit", "scheduler_caller_timeout",
    "scheduler_caller_cancelled", "model_request_timeout", "request_deadline_exceeded", "cancelled",
    "context_budget_exceeded", "local_backend_transport", "execution_budget_exceeded",
    "execution_contract_mismatch", "execution_scope_missing", "execution_scope_blocked", "other"})


class ResidentRelevanceTimings:
    """One optional request's bounded, aggregate stage timing across copied contexts."""

    def __init__(self) -> None:
        self._start = time.monotonic()
        self._lock = threading.Lock()
        self._stages: dict[str, dict[str, int | float]] = {}
        self._reason: str | None = None

    def begin(self, name: str) -> float | None:
        if name not in _RELEVANCE_STAGES:
            return None
        now = time.monotonic()
        with self._lock:
            row = self._stages.setdefault(name, {"started": 0, "completed": 0, "total_ms": 0.0,
                                                 "max_ms": 0.0, "first_start_ms": round((now-self._start)*1000, 3)})
            row["started"] += 1
            row["last_start_ms"] = round((now-self._start)*1000, 3)
        return now

    def finish(self, name: str, started: float | None) -> None:
        if started is None or name not in _RELEVANCE_STAGES:
            return
        now = time.monotonic()
        elapsed = (now-started)*1000
        with self._lock:
            row = self._stages[name]
            row["completed"] += 1
            row["total_ms"] = round(row["total_ms"] + elapsed, 3)
            row["max_ms"] = round(max(row["max_ms"], elapsed), 3)
            row["last_finish_ms"] = round((now-self._start)*1000, 3)

    def reason(self, reason: object) -> None:
        with self._lock:
            self._reason = reason if isinstance(reason, str) and reason in _RELEVANCE_REASONS else "other"

    def snapshot(self) -> dict[str, Any]:
        # Never contend with the worker at the caller's hard timeout. Detached
        # copies cannot change after return even if the worker completes later.
        if not self._lock.acquire(blocking=False):
            return {"available": False}
        try:
            return {"available": True, "elapsed_ms": round((time.monotonic()-self._start)*1000, 3),
                    "stages": {name: dict(row) for name, row in self._stages.items()},
                    **({"predispatch_reason": self._reason} if self._reason is not None else {})}
        finally:
            self._lock.release()


_RESIDENT_RELEVANCE_DEADLINE: ContextVar[MonotonicDeadline | None] = ContextVar("resident_relevance_deadline", default=None)
_RESIDENT_RELEVANCE_TIMINGS: ContextVar[ResidentRelevanceTimings | None] = ContextVar("resident_relevance_timings", default=None)


@contextmanager
def resident_relevance_stage(name: str) -> Iterator[None]:
    timings = _RESIDENT_RELEVANCE_TIMINGS.get()
    if timings is None or name not in _RELEVANCE_STAGES:
        yield
        return
    started = timings.begin(name)
    try:
        yield
    finally:
        timings.finish(name, started)


def record_resident_relevance_reason(reason: object) -> None:
    timings = _RESIDENT_RELEVANCE_TIMINGS.get()
    if timings is not None:
        timings.reason(reason)


def current_resident_relevance_deadline() -> MonotonicDeadline | None:
    return _RESIDENT_RELEVANCE_DEADLINE.get()


@contextmanager
def resident_relevance_deadline_scope(deadline: MonotonicDeadline, *, timings: ResidentRelevanceTimings | None = None) -> Iterator[MonotonicDeadline]:
    with deadline_scope(deadline) as effective:
        token = _RESIDENT_RELEVANCE_DEADLINE.set(effective)
        timing_token = _RESIDENT_RELEVANCE_TIMINGS.set(timings)
        try:
            yield effective
        finally:
            _RESIDENT_RELEVANCE_TIMINGS.reset(timing_token)
            _RESIDENT_RELEVANCE_DEADLINE.reset(token)


_REQUEST_DEADLINE: ContextVar[MonotonicDeadline | None] = ContextVar("request_deadline", default=None)


def current_deadline() -> MonotonicDeadline | None:
    """Return this call tree's deadline; scheduler workers must capture it before dispatch."""
    return _REQUEST_DEADLINE.get()


@contextmanager
def deadline_scope(deadline: MonotonicDeadline) -> Iterator[MonotonicDeadline]:
    """Share one deadline with nested calls without extending a caller's allowance."""
    parent = current_deadline()
    effective = parent if parent is not None and parent.deadline <= deadline.deadline else deadline
    token = _REQUEST_DEADLINE.set(effective)
    try:
        yield effective
    finally:
        _REQUEST_DEADLINE.reset(token)
