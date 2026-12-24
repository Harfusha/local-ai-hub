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


def managed_model_scope(settings: Any) -> bool:
    """Whether only the explicitly selected managed names may be served."""
    return isinstance(settings, Mapping) and (settings.get("managed_with_ollama") is True or (
        str(settings.get("mode", "auto")).strip().lower() == "on" and (
            "managed_model_logical" in settings or "managed_model_logicals" in settings)))


def managed_cuda_admission(settings: Any) -> bool:
    """Managed CUDA routes requiring exact post-unload admission (not legacy external routes)."""
    return isinstance(settings, Mapping) and (settings.get("managed_with_ollama") is True or (
        settings.get("lazy_load_models") is True and settings.get("mode") == "on"
        and settings.get("backend") == "cuda" and bool(managed_model_names(settings))))
