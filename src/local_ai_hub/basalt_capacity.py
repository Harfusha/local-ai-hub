"""Private scheduler-owned Basalt cold-fit admission; no model or lease discovery."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Protocol


# Native elastic expert-cache default segment (documented 512 MiB).
# Reserve this startup slack in the same scheduler lease, not as residency.
NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES = 512 * 1024**2


class NativeCapacityBind(Protocol):
    def __call__(self, planned_bytes: int, sample: Any, *, startup_headroom_bytes: int = 0) -> bool: ...


@dataclass(frozen=True)
class NativeCapacityGrant:
    model: str
    context_tokens: int
    kv: str
    model_budget_bytes: int
    reserve_bytes: int
    lease_id: str
    bind: NativeCapacityBind
    valid: Callable[[], bool] = lambda: False


_CURRENT: ContextVar[NativeCapacityGrant | None] = ContextVar("basalt_capacity_grant", default=None)


def current_native_capacity_grant(model: str | None = None) -> NativeCapacityGrant | None:
    grant = _CURRENT.get()
    return grant if grant is not None and (model is None or grant.model == model) else None


@contextmanager
def scoped_native_capacity_grant(grant: NativeCapacityGrant | None) -> Iterator[None]:
    token = _CURRENT.set(grant)
    try:
        yield
    finally:
        _CURRENT.reset(token)
