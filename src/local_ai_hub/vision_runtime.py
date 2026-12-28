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
            "terminal": False,
            "retryable": True,
            "error_code": "vision_preflight_failed",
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
    raw_capabilities = response.get("capabilities")
    capability_values = {
        value.strip().casefold()
        for value in raw_capabilities
        if isinstance(value, str) and value.strip()
    } if isinstance(raw_capabilities, list) else set()
    # Older providers may omit capability metadata. Let the actual request
    # establish compatibility in that case. Family names are not evidence.
    if not capability_values:
        return None
    # A provider's explicit capability list can reject an incompatible model.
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


_VISION_PHYSICAL_UNCERTAINTY = ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
                                "output_truncated", "partial")
_VISION_STOPPED = ("timed_out", "preempted", "cancelled")


def vision_receipt_incomplete(response: Any) -> bool:
    """An explicit incomplete receipt cannot be confirmed by valid-looking text."""
    return isinstance(response, dict) and any(
        key in response and response[key] is not False for key in _VISION_PHYSICAL_UNCERTAINTY + _VISION_STOPPED
    )


def _safe_error_code(response: dict[str, Any]) -> dict[str, str]:
    code = response.get("error_code")
    # Machine-readable label only; never expose arbitrary provider payloads.
    return ({"error_code": code} if isinstance(code, str) and 0 < len(code) <= 128
            and code.isascii() and all(c.islower() or c.isdigit() or c == "_" for c in code) else {})


def vision_incomplete_error(response: Any, model: str, *, cancelled: bool = False) -> dict[str, Any] | None:
    """Discard incomplete physical results, preserving safe typed status."""
    if not vision_receipt_incomplete(response):
        return None
    physical = any(key in response and response[key] is not False for key in _VISION_PHYSICAL_UNCERTAINTY)
    malformed = any(key in response and type(response[key]) is not bool
                    for key in _VISION_PHYSICAL_UNCERTAINTY + _VISION_STOPPED)
    # Exact scheduler-not-started receipts have their own already-admitted
    # retry policy. Incomplete/ambiguous physical evidence overrides that claim.
    if not physical and not malformed and response.get("operation_not_started") is True:
        return None
    status = {key: response[key] for key in _VISION_PHYSICAL_UNCERTAINTY + _VISION_STOPPED
              if type(response.get(key)) is bool}
    if cancelled:
        status["cancelled"] = True
    unknown = any(status.get(key) is True for key in _VISION_PHYSICAL_UNCERTAINTY[:4])
    if malformed:
        error = "Vision runtime returned an invalid incomplete-result receipt."
    elif unknown:
        error = "Vision worker cleanup or outcome is unconfirmed; no complete result is available."
    elif status.get("output_truncated") or status.get("partial"):
        error = "Vision runtime returned incomplete output; the result was discarded."
    else:
        error = "Vision execution stopped before a complete result was available."
    model_name = str(model or "").replace("\x00", "").strip()
    return {"success": False, "complete": False, "model": model_name, "error": error,
            "terminal": response.get("terminal") is True and not malformed, "retryable": False,
            **_safe_error_code(response), **status,
            **{key: response[key] for key in ("job_id", "scheduler_job_id", "scheduler_state", "admission")
               if key in response}}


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
    if isinstance(response.get("scheduler_state"), str) and (
        response.get("timed_out") is True or response.get("cancelled") is True
    ):
        return {"success": False, "model": model_name,
                "error": str(response.get("error") or "Vision scheduler wait ended."),
                **{key: response[key] for key in (
                    "error_code", "terminal", "retryable", "request_not_sent", "operation_not_started",
                    "cancelled", "timed_out", "scheduler_state", "scheduler_job_id", "wait_reason",
                    "in_progress", "outcome_unknown", "cleanup_unconfirmed",
                ) if key in response}}
    if response.get("operation_not_started") is True:
        # Scheduler admission is not a vision-model failure. Preserve its
        # retry decision and reason for the caller without exposing payloads.
        return {"success": False, "model": model_name,
                "error": str(response.get("error") or "Vision request was not started."),
                "operation_not_started": True,
                **{key: response[key] for key in (
                    "error_code", "terminal", "retryable", "admission", "job_id",
                    "request_not_sent", "cancelled", "timed_out", "scheduler_state", "scheduler_job_id", "wait_reason",
                ) if key in response}}
    if response.get("success") is False and not response.get("error"):
        return {"success": False, "model": model_name,
                "terminal": response.get("terminal") is True,
                "retryable": response.get("retryable") is True,
                "error": "Vision runtime did not produce a result.",
                **{key: response[key] for key in ("error_code", "cancelled", "preempted") if key in response}}
    if response.get("error"):
        error_text = str(response.get("error", "")).lower()
        # A typed physical HTTP failure is not proof of missing model support,
        # even if a generic server-error body happens to mention a model.
        missing_model = (response.get("error_code") != "provider_http_error"
                         and is_vision_model_missing_error(error_text))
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
        reported_terminal = response.get("terminal")
        reported_retryable = response.get("retryable")
        # Typed provider receipts outrank text heuristics. For example, an
        # HTTP 503 after physical inference is explicitly not auto-retryable.
        # Preserve nonterminal/no-retry results, and resolve contradictory
        # terminal/retryable receipts conservatively without inviting replay.
        terminal = reported_terminal if type(reported_terminal) is bool else not transient
        retryable = reported_retryable if type(reported_retryable) is bool else transient
        if type(reported_terminal) is not bool and reported_retryable is True:
            terminal = False
        if terminal:
            retryable = False
        code_metadata = _safe_error_code(response)
        return {
            "success": False,
            "model": model_name,
            "terminal": terminal,
            "retryable": retryable,
            "error": "Vision service temporarily unavailable; retry the request." if retryable else "Vision runtime returned an error; inspect the configured local backend and vision model.",
            **code_metadata,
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
