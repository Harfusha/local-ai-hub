from __future__ import annotations

from importlib import import_module
from typing import Any


class _HttpServerProxy:
    # All attributes belong to the canonical module, including its namespace.
    # An instance dictionary would make tools that snapshot attributes restore
    # a different namespace from the one __setattr__ actually changes.
    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        server = import_module(".http_server", __package__)
        return getattr(server, name)

    def __setattr__(self, name: str, value: Any) -> None:
        server = import_module(".http_server", __package__)
        setattr(server, name, value)

    def __delattr__(self, name: str) -> None:
        server = import_module(".http_server", __package__)
        delattr(server, name)


services_module = _HttpServerProxy()
