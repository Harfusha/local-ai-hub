"""Exact configured managed text model identities, shared across providers."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def managed_model_names(settings: Any) -> tuple[str, ...]:
    """Return only explicit valid names; configuration validation rejects malformed lists."""
    if not isinstance(settings, Mapping):
        return ()
    if "managed_model_logicals" in settings:
        raw = settings["managed_model_logicals"]
        if "managed_model_logical" in settings or not isinstance(raw, list):
            return ()
    else:
        raw = [settings.get("managed_model_logical")] if "managed_model_logical" in settings else []
    if not all(isinstance(name, str) and name and name == name.strip() for name in raw):
        return ()
    if len(set(raw)) != len(raw):
        return ()
    return tuple(raw)
