"""Exact configured managed text model identities, shared across providers."""
from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any
from urllib.parse import urlsplit


def loopback_url(value: Any) -> str:
    """Return a usable local provider URL, or an empty string."""
    if not isinstance(value, str):
        return ""
    url = value.strip().rstrip("/")
    if not url or any(ord(char) < 33 or ord(char) == 127 for char in url):
        return ""
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in {"", "/"} or port == 0):
            return ""
    except ValueError:
        return ""
    return url


def valid_managed_alias(value: Any) -> bool:
    """Names are written into both INI section headers and quoted values."""
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+\-]{0,255}", value) is not None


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
