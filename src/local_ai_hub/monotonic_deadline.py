from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Iterator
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


_RESIDENT_RELEVANCE_DEADLINE: ContextVar[MonotonicDeadline | None] = ContextVar("resident_relevance_deadline", default=None)


def current_resident_relevance_deadline() -> MonotonicDeadline | None:
    return _RESIDENT_RELEVANCE_DEADLINE.get()


@contextmanager
def resident_relevance_deadline_scope(deadline: MonotonicDeadline) -> Iterator[MonotonicDeadline]:
    with deadline_scope(deadline) as effective:
        token = _RESIDENT_RELEVANCE_DEADLINE.set(effective)
        try:
            yield effective
        finally:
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
