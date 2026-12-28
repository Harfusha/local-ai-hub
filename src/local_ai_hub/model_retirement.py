"""Host-specific retirement policy for benchmark dispatch."""

import os
import platform
import re
from typing import Any, TypeGuard
from collections.abc import Mapping


def default_evaluation_model(models: Any) -> str:
    """Choose the configured foreground model for an unspecified evaluation."""
    if not isinstance(models, Mapping):
        return ""
    # General evaluations use the general foreground route. A fast route is
    # unambiguous only when no other foreground identity is configured.
    def valid(model: object) -> TypeGuard[str]:
        return (isinstance(model, str) and bool(model) and model == model.strip()
                and "\x00" not in model and not is_retired_model_on_host(model))

    for role in ("primary", "general"):
        model = models.get(role)
        if valid(model):
            return model
    candidates = {model for role in ("fast_code", "heavy_code", "reasoning", "opencode")
                  if valid(model := models.get(role))}
    return candidates.pop() if len(candidates) == 1 else ""


def is_retired_model_on_host(model: str) -> bool:
    host = os.environ.get("COMPUTERNAME") or platform.node()
    return host.casefold() == "adampc" and re.fullmatch(
        r"(?:registry\.ollama\.ai/)?(?:library/)?qwen2\.5-coder:3b(?:-[a-z0-9_]+)*",
        model.strip().casefold(),
    ) is not None


def retired_benchmark_response(model: str) -> dict[str, Any] | None:
    if is_retired_model_on_host(model):
        return {"success": False, "model": model, "error": "Benchmark model is retired on this host",
                "error_code": "model_retired_on_host", "status_code": 409,
                "request_not_sent": True, "operation_not_started": True, "terminal": True, "retryable": False}
    return None


def is_model_unload(endpoint: str, payload: Any) -> bool:
    if endpoint != "/api/generate" or not isinstance(payload, dict):
        return False
    options = payload.get("options", {})
    return (set(payload) <= {"model", "prompt", "keep_alive", "options", "stream"}
            and type(payload.get("keep_alive")) is int and payload["keep_alive"] == 0
            and payload.get("prompt", "") == "" and isinstance(options, dict)
            and (not options or (set(options) == {"num_predict"}
                                 and type(options["num_predict"]) is int and options["num_predict"] == 0)))


def retired_inference_response(endpoint: str, payload: Any) -> dict[str, Any] | None:
    """Reject retired inference at the runtime boundary while permitting unload."""
    if endpoint not in {"/api/chat", "/api/generate", "/api/embed", "/api/embeddings"} or not isinstance(payload, dict):
        return None
    model = payload.get("model")
    if not isinstance(model, str) or not is_retired_model_on_host(model):
        return None
    if is_model_unload(endpoint, payload):
        return None
    return {"success": False, "error": "Model is retired on this host", "error_code": "model_retired_on_host",
            "request_not_sent": True, "operation_not_started": True, "terminal": True, "retryable": False}
