"""Exact configured managed text model identities, shared across providers."""
from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any
from urllib.parse import urlsplit


def is_vulkan_model_library(value: Any) -> bool:
    """Recognize a known Vulkan backend selection, including library variants."""
    return isinstance(value, str) and "vulkan" in value.casefold()


def require_non_vulkan_model_backend(config: Any) -> None:
    """No Hub-managed model launch or explicit route may select Vulkan."""
    if not isinstance(config, Mapping):
        return
    llama = config.get("llama_cpp")
    if isinstance(llama, Mapping) and is_vulkan_model_library(llama.get("backend")):
        raise ValueError("Vulkan model runtime is not supported; select a qualified CUDA, SYCL or CPU route")
    ollama = config.get("ollama")
    if isinstance(ollama, Mapping):
        if "enable_vulkan" in ollama and ollama["enable_vulkan"] is not False:
            raise ValueError("ollama.enable_vulkan must be false; Vulkan model runtime is not supported")
        if is_vulkan_model_library(ollama.get("llm_library")):
            raise ValueError("ollama.llm_library cannot select Vulkan")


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


MANAGED_MODEL_NOT_SELECTED = "managed_native_model_not_selected"


def mapped_native_model_excluded(settings: Any, model: Any) -> bool:
    """An exact native declaration omitted from an explicit no-fallback CUDA scope."""
    if (not managed_cuda_admission(settings) or settings.get("fallback_to_ollama") is not False
            or not isinstance(model, str) or not valid_managed_alias(model)):
        return False
    models = settings.get("models")
    return (isinstance(models, Mapping) and isinstance(models.get(model), Mapping)
            and model not in managed_model_names(settings))


def runtime_native_scope_rejection(config: Any, runtime: Any, model: Any) -> dict[str, Any] | None:
    """Use configured native scope and positive actual provider precedence, without probing."""
    if not isinstance(config, Mapping) or not mapped_native_model_excluded(config.get("llama_cpp"), model):
        return None
    # The tiered facade routes Basalt and Magnitude through its fast owner.
    provider_runtime = getattr(runtime, "fast", runtime) if getattr(runtime, "supports_task_strategy_routing", False) is True else runtime
    for name in ("basalt", "magnitude"):
        provider = getattr(provider_runtime, name, None)
        if provider is not None and provider.supports(model):
            return None
    return managed_model_scope_rejection()


def managed_model_scope_rejection() -> dict[str, Any]:
    return {"success": False, "error": "Configured native model is not selected in the managed model scope; Ollama fallback is disabled",
            "error_code": MANAGED_MODEL_NOT_SELECTED, "status_code": 503,
            "request_not_sent": True, "operation_not_started": True,
            "terminal": True, "retryable": False, "_lah_provider": "llama.cpp-cuda"}


def managed_cuda_admission(settings: Any) -> bool:
    """Managed CUDA routes requiring exact post-unload admission (not legacy external routes)."""
    return isinstance(settings, Mapping) and (settings.get("managed_with_ollama") is True or (
        settings.get("lazy_load_models") is True and settings.get("mode") == "on"
        and settings.get("backend") == "cuda" and bool(managed_model_names(settings))))
