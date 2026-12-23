from __future__ import annotations

from .json_utils import dumps as json_dumps

import copy
import math
from typing import Any, Iterable


_PROFILE_FIELDS: dict[str, tuple[str, ...] | None] = {
    "minimal": ("success", "status", "work_id", "task_id", "handoff_id", "artifact_id", "error", "needs_agent", "requires_primary_review", "outcome_unknown", "timed_out", "in_progress", "local_exploration_status", "rollback_status", "task_barrier_status", "task_barrier_error"),
    "compact": (
        "success", "status", "work_id", "task_id", "summary", "progress", "changed_files",
        "validation", "risks", "needs_agent", "question", "handoff_id", "artifact_id", "available_details", "error", "requires_primary_review", "outcome_unknown", "timed_out", "in_progress", "local_exploration_status", "rollback_status", "task_barrier_status", "task_barrier_error", "local_handoff",
    ),
    "standard": (
        "success", "status", "work_id", "task_id", "summary", "progress", "plan", "steps", "changed_files",
        "validation", "verification", "risks", "decisions", "needs_agent", "question", "handoff_id", "artifact_id",
        "available_details", "error", "requires_primary_review", "outcome_unknown", "timed_out", "in_progress", "local_exploration_status", "rollback_status", "task_barrier_status", "task_barrier_error", "local_handoff",
    ),
    "debug": None,
}
_FAILURE_FIELDS = ("status_code", "error_code", "journal_reason_code", "terminal", "retryable")
for _profile_name in ("minimal", "compact", "standard"):
    _PROFILE_FIELDS[_profile_name] = (*_PROFILE_FIELDS[_profile_name], *_FAILURE_FIELDS)


def _dense(value: str, limit: int) -> str:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        return ""
    text = str(value or "").replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 16)].rstrip() + " […truncated…]"


def _bound(value: Any, chars: int, depth: int = 0) -> Any:
    if depth > 8:
        return "[…depth…]"
    if isinstance(value, str):
        return _dense(value, chars)
    if isinstance(value, list):
        return [_bound(v, chars, depth + 1) for v in value[:32]]
    if isinstance(value, dict):
        return {str(k): _bound(v, chars, depth + 1) for k, v in list(value.items())[:64]}
    return value


def _json_size_bytes(value: Any) -> int:
    raw = json_dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(raw.encode("utf-8"))


def _budget_rejected() -> dict[str, Any]:
    return {
        "success": False,
        "status": "response_budget_exceeded",
        "budget_rejected": True,
        "error": "Response exceeds max_output_tokens; request a larger budget.",
        "truncated": True,
    }


def project_response(
    value: Any,
    *,
    profile: str = "compact",
    return_fields: Iterable[str] | None = None,
    max_output_tokens: int = 0,
) -> Any:
    """Project a canonical result into a compact agent-to-agent payload.

    Projection is intentionally last-mile only: canonical work, artifacts and caches
    keep their full data. ``return_fields`` is an allow-list and never causes new
    information to be generated. ``max_output_tokens`` is a conservative serialized
    JSON byte budget (roughly four UTF-8 bytes/token) with a hard lower bound for IDs/errors.
    """
    if not isinstance(value, dict):
        return value
    canonical = copy.deepcopy(value)
    profile = str(profile or "compact").strip().lower()
    if profile not in _PROFILE_FIELDS:
        profile = "compact"
    if isinstance(return_fields, str):
        raw_return = (return_fields,)
    elif isinstance(return_fields, Iterable):
        raw_return = return_fields
    else:
        raw_return = ()
    fields = [str(x).replace("\x00", "").strip() for x in raw_return if str(x).strip()]
    if fields:
        # Explicit projection is authoritative and may request fields outside the
        # profile's default surface. Profiles are defaults, not a second hidden deny-list.
        always = {k for k in ("success", "status", "work_id", "task_id", "error", "needs_agent", "requires_primary_review", "outcome_unknown", "timed_out", "in_progress", "local_exploration_status", "rollback_status", "task_barrier_status", "task_barrier_error", *_FAILURE_FIELDS) if k in canonical}
        selected = {k: canonical[k] for k in canonical if k in set(fields) | always}
    else:
        allowed = _PROFILE_FIELDS[profile]
        selected = canonical if allowed is None else {k: canonical[k] for k in allowed if k in canonical}

    try:
        if isinstance(max_output_tokens, bool):
            raw_tokens = 0.0
        else:
            raw_tokens = float(max_output_tokens or 0)
        if not math.isfinite(raw_tokens) or raw_tokens <= 0:
            token_budget = 0
        else:
            token_budget = int(raw_tokens)
    except (TypeError, ValueError, OverflowError):
        token_budget = 0
    if token_budget <= 0:
        token_budget = {"minimal": 120, "compact": 350, "standard": 900, "debug": 2400}[profile]
    token_budget = max(64, min(token_budget, 4096))
    byte_budget = token_budget * 4
    per_string = max(160, min(5000, byte_budget // 2))
    bounded = _bound(selected, per_string)
    try:
        serialized_size = _json_size_bytes(bounded)
    except Exception:
        return _budget_rejected()
    if serialized_size <= byte_budget:
        return bounded

    # Preserve decision-grade fields and progressively trim verbose collections.
    out = dict(bounded)
    for key in ("steps", "plan", "verification", "decisions", "risks", "changed_files"):
        if isinstance(out.get(key), list) and len(out[key]) > 4:
            out[key] = out[key][:4]
            out[f"{key}_omitted"] = True
        elif isinstance(out.get(key), dict) and key in {"plan", "verification"}:
            out[key] = {k: v for k, v in list(out[key].items())[:6]}
        try:
            if _json_size_bytes(out) <= byte_budget:
                return out
        except Exception:
            pass
    if isinstance(out.get("summary"), str):
        out["summary"] = _dense(out["summary"], max(120, byte_budget // 3))
    out["truncated"] = True
    try:
        if _json_size_bytes(out) <= byte_budget:
            return out
    except Exception:
        return _budget_rejected()

    # Last-resort envelope: drop the least decision-critical fields until the
    # requested wire budget is met. Full data remains in the canonical result or
    # artifact, so this never destroys stored evidence.
    protected = {"success", "status", "status_code", "error_code", "journal_reason_code", "terminal", "retryable",
                 "work_id", "task_id", "error", "needs_agent", "handoff_id", "artifact_id", "requires_primary_review",
                 "outcome_unknown", "timed_out", "in_progress", "local_exploration_status", "rollback_status",
                 "task_barrier_status", "task_barrier_error"}
    drop_order = [
        "steps", "plan", "verification", "decisions", "available_details", "changed_files",
        "validation", "risks", "progress", "question", "summary",
    ]
    for key in drop_order:
        if key in out and key not in protected:
            out.pop(key, None)
            try:
                if _json_size_bytes(out) <= byte_budget:
                    return out
            except Exception:
                return _budget_rejected()
    # IDs and errors are bounded too, but are retained rather than silently removed.
    for key in tuple(protected):
        if isinstance(out.get(key), str):
            out[key] = _dense(out[key], max(32, byte_budget // 4))
    try:
        if _json_size_bytes(out) <= byte_budget:
            return out
    except Exception:
        pass

    # A protected-field set can itself exceed a tiny requested budget. Fail closed
    # with a bounded retry instruction instead of returning an oversized success.
    return _budget_rejected()


def supported_profiles() -> tuple[str, ...]:
    """Return tuple of supported response profile names."""
    return tuple(_PROFILE_FIELDS.keys())


def is_profile_supported(profile: str) -> bool:
    """Return True if profile is a recognized response profile name."""
    if not profile or not isinstance(profile, str):
        return False
    return profile.strip().lower() in _PROFILE_FIELDS


def profile_fields(profile: str) -> tuple[str, ...] | None:
    """Return default field tuple for the given profile, or None for debug/unknown."""
    if not profile or not isinstance(profile, str):
        return None
    return _PROFILE_FIELDS.get(profile.strip().lower())


def default_profile() -> str:
    """Return default profile name."""
    return "compact"

