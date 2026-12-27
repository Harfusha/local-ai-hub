"""Internal bootstrap context for the supervisor-owned shared MCP listener.

The importing process may have been started by a provider-specific stdio
adapter. That ambient identity is not the identity of later HTTP sessions.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Iterator
from typing import Any


_SHARED_HTTP_BOOTSTRAP: ContextVar[bool] = ContextVar("shared_mcp_http_bootstrap", default=False)
_SHARED_HTTP_CONFIG: ContextVar[dict[str, Any] | None] = ContextVar("shared_mcp_http_owned_config", default=None)


@contextmanager
def shared_http_bootstrap(config: dict[str, Any] | None = None) -> Iterator[None]:
    token = _SHARED_HTTP_BOOTSTRAP.set(True)
    config_token = _SHARED_HTTP_CONFIG.set(config if config is not None else _SHARED_HTTP_CONFIG.get())
    try:
        yield
    finally:
        _SHARED_HTTP_CONFIG.reset(config_token)
        _SHARED_HTTP_BOOTSTRAP.reset(token)


def shared_http_bootstrap_active() -> bool:
    return _SHARED_HTTP_BOOTSTRAP.get()


def shared_http_bootstrap_config() -> dict[str, Any] | None:
    """The supervisor's already-loaded effective configuration, if present."""
    return _SHARED_HTTP_CONFIG.get()
