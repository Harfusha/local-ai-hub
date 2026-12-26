"""Private scheduler-owned Basalt cold-fit admission; no model or lease discovery."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class NativeCapacityGrant:
    model: str
    context_tokens: int
    kv: str
    model_budget_bytes: int
    reserve_bytes: int
    lease_id: str
    bind: Callable[[int, Any], bool]


_CURRENT: ContextVar[NativeCapacityGrant | None] = ContextVar("basalt_capacity_grant", default=None)


def current_native_capacity_grant(model: str | None = None) -> NativeCapacityGrant | None:
    grant = _CURRENT.get()
    return grant if grant is not None and (model is None or grant.model == model) else None


@contextmanager
def scoped_native_capacity_grant(grant: NativeCapacityGrant | None):
    token = _CURRENT.set(grant)
    try:
        yield
    finally:
        _CURRENT.reset(token)
