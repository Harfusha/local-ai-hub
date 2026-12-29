from __future__ import annotations

import re
import time
from typing import Any


_CONFIRMED_INFERENCE_ATTEMPT_FAILURES = frozenset({
    "http_error", "http_redirect", "model_output_truncated", "model_output_repetition",
})
_SAFE_INFERENCE_ATTEMPT_ERROR_TYPES = frozenset({
    *_CONFIRMED_INFERENCE_ATTEMPT_FAILURES,
    "timeout", "transport_error", "backend_attempt_failed", "cancelled", "incomplete_stream",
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
        # A redirect is a transport hop, with no evidence of model execution.
        if error_type == "http_redirect":
            return
        try:
            record(
                action=action_value, model=model_value, stage="inference_attempt",
                created_at=started_at, success=success, error_type=error_type,
            )
        except Exception:
            pass

    return record_attempt


def run_auxiliary_inference_attempt(
    telemetry: Any, *, action: str, model: str, operation: Any,
    success_predicate: Any | None = None,
) -> Any:
    """Record one local auxiliary backend handoff, without storing payloads."""
    record = getattr(telemetry, "record_stage", None)
    enabled = getattr(telemetry, "enabled", False) is True
    full_mode = getattr(telemetry, "mode", "full") == "full"
    recordable = enabled and full_mode and callable(record)
    started_at = time.time()
    started_monotonic = time.monotonic()

    def finish(success: bool, error_type: str = "") -> None:
        if not recordable or not callable(record):
            return
        action_value = str(action)
        if not re.fullmatch(r"auxiliary\.(embedding|reranking|transcription)", action_value):
            action_value = "auxiliary.other"
        try:
            record(
                action=action_value, model=str(model)[:160],
                stage="auxiliary_inference_attempt", created_at=started_at,
                duration_ms=max(0.0, (time.monotonic() - started_monotonic) * 1000),
                success=success, error_type=error_type,
            )
        except Exception:
            pass

    try:
        result = operation()
    except BaseException as exc:
        if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.casefold():
            error_type = "timeout"
        elif "cancel" in type(exc).__name__.casefold():
            error_type = "cancelled"
        else:
            error_type = "backend_attempt_failed"
        finish(False, error_type)
        raise
    try:
        succeeded = success_predicate(result) if callable(success_predicate) else True
    except Exception:
        succeeded = False
    finish(bool(succeeded), "" if succeeded else "backend_attempt_failed")
    return result


def _is_http_status_error_type(candidate: str) -> bool:
    return (
        len(candidate) == 8
        and candidate.startswith("http_")
        and candidate[5] in "12345"
        and all(char in "0123456789" for char in candidate[6:])
    )


def inference_attempt_count_status(inference_events: int, reused_events: int, attempts: int) -> str:
    """Distinguish observed attempts, confirmed reuse, and missing evidence."""
    if attempts > 0:
        return "observed"
    if inference_events > 0 and reused_events == inference_events:
        return "observed_zero"
    return "unknown"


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
