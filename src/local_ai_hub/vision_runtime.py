"""Pure classification for vision runtime responses."""

from __future__ import annotations

from typing import Any


_TRANSIENT_MARKERS = (
    "timeout", "timed out", "connection", "network", "handoff",
    "temporarily", "unavailable", "try again", "http 429", "http 502", "http 503",
)


def _transient(error_text: str) -> bool:
    if not isinstance(error_text, str):
        return False
    text = error_text.lower()
    return any(marker in text for marker in _TRANSIENT_MARKERS)


def is_transient_vision_error(error: Any) -> bool:
    if not isinstance(error, str):
        return False
    return _transient(error)


def is_vision_model_missing_error(error: Any) -> bool:
    if not isinstance(error, str):
        return False
    err = error.lower()
    return "model not found" in err or "no such model" in err or ("not found" in err and "model" in err)


def vision_capability_error(response: Any, model: str) -> dict[str, Any] | None:
    model_name = str(model or "").replace("\x00", "").strip()
    if not isinstance(response, dict):
        return {
            "success": False,
            "model": model_name,
            "terminal": True,
            "retryable": False,
            "error": "Vision model capability preflight returned an invalid response.",
        }
    if response.get("error"):
        capability_error = str(response.get("error", "")).lower()
        missing_model = is_vision_model_missing_error(capability_error)
        transient = _transient(capability_error)
        if missing_model:
            return {
                "success": False,
                "model": model_name,
                "unsupported": True,
                "degraded": True,
                "terminal": True,
                "retryable": False,
                "error": f"Vision model '{model_name}' is unavailable. Configure an existing vision-capable local backend and models.vision; no runtime is installed automatically.",
                "error_code": "vision_model_missing",
            }
        return {
            "success": False,
            "model": model_name,
            "terminal": not transient,
            "retryable": transient,
            "error": "Vision service temporarily unavailable; retry the request." if transient else "Vision model capability preflight failed; inspect the configured local backend and vision model.",
            "error_code": "vision_preflight_failed",
        }
    raw_capabilities = response.get("capabilities", [])
    capability_values = {
        value.strip().casefold()
        for value in raw_capabilities
        if isinstance(value, str) and value.strip()
    } if isinstance(raw_capabilities, list) else set()
    # Family names and model tags (for example "clip" or "*-vl") describe
    # lineage, not image-to-text support. Require an explicit runtime modality
    # capability; this is only an input-support check, not task-quality evidence.
    supports_vision = bool(capability_values.intersection({"vision", "image"}))
    if not supports_vision:
        return {
            "success": False,
            "model": model_name,
            "unsupported": True,
            "degraded": True,
            "terminal": True,
            "retryable": False,
            "error": f"Vision model '{model_name}' does not advertise image or multimodal capability; choose a configured vision-capable local model.",
            "error_code": "vision_model_unsupported",
        }
    return None


def vision_generation_error(response: Any, model: str) -> dict[str, Any] | None:
    model_name = str(model or "").replace("\x00", "").strip()
    if not isinstance(response, dict):
        return {
            "success": False,
            "model": model_name,
            "terminal": True,
            "retryable": False,
            "error": "Vision runtime returned an invalid response.",
        }
    if response.get("error"):
        error_text = str(response.get("error", "")).lower()
        missing_model = is_vision_model_missing_error(error_text)
        if missing_model:
            return {
                "success": False,
                "model": model_name,
                "unsupported": True,
                "degraded": True,
                "terminal": True,
                "retryable": False,
                "error": f"Vision model '{model_name}' is unavailable. Configure an existing vision-capable local backend and models.vision; no runtime is installed automatically.",
            }
        transient = _transient(error_text)
        return {
            "success": False,
            "model": model_name,
            "terminal": not transient,
            "retryable": transient,
            "error": "Vision service temporarily unavailable; retry the request." if transient else "Vision runtime returned an error; inspect the configured local backend and vision model.",
        }
    if not isinstance(response.get("response", ""), str):
        return {
            "success": False,
            "model": model_name,
            "terminal": True,
            "retryable": False,
            "error": "Vision runtime returned an invalid response.",
        }
    return None
