"""Authoritative managed OpenCode demand for GPU budgeting and idle prewarm."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import ParamSpec, TypeVar
import threading
from weakref import WeakSet

P = ParamSpec("P")
R = TypeVar("R")

_lock = threading.Lock()
_demand: WeakSet[threading.Event] = WeakSet()


def is_opencode_proxy(source: object) -> bool:
    """Identify actual managed proxy requests for queue priority."""
    return isinstance(source, str) and (source == "proxy:opencode" or source.startswith("proxy:opencode:"))


def track_opencode_demand(source: str, done: threading.Event) -> None:
    """Keep priority while an accepted request or scheduler job is unfinished.

    The scheduler owns its completion event, including work continuing after a
    caller times out. A dropped owner cannot leave a permanent priority claim.
    """
    if is_opencode_proxy(source):
        with _lock:
            _demand.add(done)


def opencode_has_priority() -> bool:
    """True only for current managed OpenCode demand, not an idle UI.

    No observed managed demand does not establish that an external OpenCode
    process is idle. Physical telemetry and external reservations still govern
    GPU capacity; a process name cannot establish inference demand.
    """
    with _lock:
        return any(not done.is_set() for done in _demand)


def opencode_request_demand(function: Callable[P, R]) -> Callable[P, R]:
    """Span the managed proxy request, including routing before scheduler admission."""
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        source = kwargs.get("source")  # The proxy service declares source keyword-only.
        if not isinstance(source, str) or not is_opencode_proxy(source):
            return function(*args, **kwargs)
        done = threading.Event()
        track_opencode_demand(source, done)
        try:
            return function(*args, **kwargs)
        finally:
            done.set()
    return wrapped
