from __future__ import annotations

import re
from typing import Any


_CONFIRMED_INFERENCE_ATTEMPT_FAILURES = frozenset({
    "http_error", "http_redirect", "model_output_truncated", "model_output_repetition",
})
_SAFE_INFERENCE_ATTEMPT_ERROR_TYPES = frozenset({
    *_CONFIRMED_INFERENCE_ATTEMPT_FAILURES,
    "timeout", "transport_error", "backend_attempt_failed",
})


def inference_attempt_callback(runtime: Any, telemetry: Any, *, action: str, model: str) -> Any | None:
    """Build a metadata-only callback when the chosen runtime proves support."""
    if getattr(runtime, "_supports_http_attempt_telemetry", False) is not True:
        return None
    record = getattr(telemetry, "record_stage", None)
    if not callable(record):
        return None
    action_value = str(action)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", action_value):
        action_value = "inference"
    model_value = str(model)[:160]

    def record_attempt(started_at: float, success: bool, error_type: str) -> None:
        try:
            record(
                action=action_value, model=model_value, stage="inference_attempt",
                created_at=started_at, success=success, error_type=error_type,
            )
        except Exception:
            pass

    return record_attempt


def _is_http_status_error_type(candidate: str) -> bool:
    return (
        len(candidate) == 8
        and candidate.startswith("http_")
        and candidate[5] in "12345"
        and all(char in "0123456789" for char in candidate[6:])
    )


def inference_attempt_status(success: Any, error_type: Any) -> str:
    """Classify only outcomes supported by a final marker or known response."""
    if success is None:
        return "unknown"
    if bool(success):
        return "success"
    candidate = str(error_type or "")
    if candidate in _CONFIRMED_INFERENCE_ATTEMPT_FAILURES or _is_http_status_error_type(candidate):
        return "failure"
    return "unknown"


def inference_attempt_error_type(success: Any, error_type: Any) -> str | None:
    """Return only a known bounded error category, never free-form telemetry."""
    if success is not None and bool(success):
        return None
    candidate = str(error_type or "")
    return candidate if candidate in _SAFE_INFERENCE_ATTEMPT_ERROR_TYPES or _is_http_status_error_type(candidate) else None
