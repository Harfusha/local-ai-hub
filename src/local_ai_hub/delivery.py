from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any


HTTP_DELIVERY_ACTIONS = {
    "/api/delegate": "delegate", "/api/reason": "reason", "/api/review": "review",
    "/api/review/diff": "review_diff",
    "/api/second-opinion": "second_opinion", "/api/compress": "compress",
    "/api/route": "route", "/api/delegate/batch": "batch",
    "/api/rag/index": "rag_index",
    "/api/rag/docset/index": "rag_index",
}

def default_http_delivery(path: str, payload: Mapping[str, Any] | None = None) -> str:
    if path == "/api/review/diff" and isinstance(payload, Mapping):
        instructions = payload.get("instructions")
        if payload.get("mode") == "ast" or (
            isinstance(instructions, str) and instructions.strip().lower() == "ast"
        ):
            return "sync"
    return "auto" if HTTP_DELIVERY_ACTIONS.get(path) in {"review", "review_diff", "rag_index"} else "sync"


_MODES = {"sync", "async", "auto"}
_MIN_AUTO_SAMPLES = 10


def measured_duration_ms(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(parsed) or parsed < 0.0:
        return None
    return parsed


def measured_samples(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def is_valid_delivery_mode(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, str):
        return False
    mode = value.replace("\x00", "").strip().lower()
    return mode in _MODES


def is_async_delivery(decision: Mapping[str, Any] | object) -> bool:
    if not isinstance(decision, Mapping):
        return False
    return str(decision.get("mode") or "").strip().lower() == "async"


def is_bypass_delivery(decision: Mapping[str, Any] | object) -> bool:
    if not isinstance(decision, Mapping):
        return False
    return str(decision.get("mode") or "").strip().lower() == "bypass"


def decide_delivery(
    delivery: str,
    *,
    latency_budget_ms: float = 0.0,
    observed_p95_ms: float | None = None,
    observed_p99_ms: float | None = None,
    samples: int | None = None,
    queue_age_ms: float | None = None,
    max_queue_age_ms: float = 0.0,
) -> dict[str, Any]:
    """Choose foreground or durable delivery without guessing on sparse history."""
    if isinstance(delivery, bool):
        raise ValueError("delivery must be sync, async, or auto")
    mode = str(delivery or "sync").replace("\x00", "").strip().lower() or "sync"
    if mode not in _MODES:
        raise ValueError("delivery must be sync, async, or auto")
    reported_p95 = measured_duration_ms(observed_p95_ms)
    reported_p99 = measured_duration_ms(observed_p99_ms)
    reported_count = measured_samples(samples)
    queue_age = measured_duration_ms(queue_age_ms)
    queue_limit = measured_duration_ms(max_queue_age_ms) or 0.0

    def finish(result: dict[str, Any]) -> dict[str, Any]:
        if queue_age is not None:
            result["queue_age_ms"] = queue_age
        return result

    if mode == "sync":
        return finish({"mode": "sync", "reason": "sync_requested", "observed_p95_ms": reported_p95, "samples": reported_count})
    if mode == "async":
        return finish({"mode": "async", "reason": "async_requested", "observed_p95_ms": reported_p95, "samples": reported_count})
    if queue_limit > 0 and queue_age is not None and queue_age > queue_limit:
        return finish({
            "mode": "bypass",
            "reason": "queue_age_budget_exceeded",
            "observed_p95_ms": reported_p95,
            "samples": reported_count,
            "queue_age_ms": queue_age,
            "max_queue_age_ms": queue_limit,
        })
    budget = measured_duration_ms(latency_budget_ms) or 0.0
    if budget <= 0:
        return finish({"mode": "sync", "reason": "latency_budget_not_provided", "observed_p95_ms": reported_p95, "samples": reported_count})
    if reported_count is None or reported_count < _MIN_AUTO_SAMPLES:
        return finish({"mode": "sync", "reason": "insufficient_latency_history", "observed_p95_ms": reported_p95, "samples": reported_count})
    if reported_p95 is not None and reported_p95 > budget:
        return finish({"mode": "async", "reason": "p95_latency_budget_exceeded", "observed_p95_ms": reported_p95, "samples": reported_count})
    # A p95-only policy still sends known long-tail endpoints through the
    # foreground path. Require a larger sample before treating p99 as stable.
    if reported_count >= 20 and reported_p99 is not None and reported_p99 > budget:
        return finish({
            "mode": "async", "reason": "p99_latency_budget_exceeded",
            "observed_p95_ms": reported_p95, "observed_p99_ms": reported_p99, "samples": reported_count,
        })
    reason = "insufficient_latency_history" if reported_p95 is None else "p95_within_latency_budget"
    return finish({"mode": "sync", "reason": reason, "observed_p95_ms": reported_p95, "samples": reported_count})

# Synchronous supplied-input operations do not create a durable user operation. Keep the
# allowlist narrow so profiles, conversations and unknown controls retain
# their normal recovery contract.
_TRANSIENT_TEXT_FIELDS = frozenset({
    "context", "model", "max_tokens", "complexity", "delivery",
    "response_profile", "max_response_tokens", "execution_budget",
    "operation", "latency_budget_ms", "changed_paths", "repository_revision",
    "root", "workspace", "evidence_ids", "format", "json_schema", "conversation",
})
TRANSIENT_REQUEST_ROUTES = {
    "/api/task/scaffold": ({"prompt", "context", "language", "max_tokens", "model", "request_id", "execution_budget"}, set()),
    "/api/task/speculative_draft": ({"task", "file", "context", "root", "model", "draft_model", "use_cascade", "smart_review", "verify_tests", "max_tokens", "temperature", "request_id", "execution_budget"}, set()),
    "/api/task/vision": ({"image", "image_path", "prompt", "task", "model", "operation", "max_tokens", "request_id", "execution_budget"}, set()),
    "/api/task/transcribe": ({"audio", "audio_path", "language", "model", "max_tokens", "request_id", "execution_budget"}, set()),
    "/api/assist": ({"task_kind", "purpose", "text", "labels", "fields", "language", "request_id"}, {"assist"}),
    "/api/reason": ({"problem"}, {"reason"}),
    "/api/delegate": ({"task"}, {"delegate", "explore"}),
    "/api/delegate/repo": ({"task", "task_type", "priority", "context_tokens", "evidence_gaps", "publish_task_products"}, {"delegate", "explore"}),
    "/api/review": ({"code", "instructions"}, {"review"}),
    "/api/review/diff": ({"diff", "base", "staged", "path", "diff_tokens", "instructions",
                          "consensus", "mode", "priority"}, {"review_diff"}),
    "/api/second-opinion": ({"question", "candidate", "focus"}, {"second_opinion"}),
    "/api/compress": ({"text", "instruction", "target_tokens"}, {"compress"}),
    "/api/complete": ({"prefix", "suffix", "language", "priority"}, {"complete_code"}),
    "/api/route": ({"query", "text", "label", "path"}, {"route"}),
}


def transient_request(path: str, payload: Any) -> bool:
    route = TRANSIENT_REQUEST_ROUTES.get(path)
    if route is None or not isinstance(payload, Mapping):
        return False
    if path in {"/api/task/scaffold", "/api/task/speculative_draft"}:
        # Drafts are returned as advice. Running requested test commands retains
        # the durable operation contract and command authorization.
        return set(payload) <= route[0] and ("verify_tests" not in payload or payload["verify_tests"] is False)
    if path == "/api/task/vision":
        # Only direct local-image work is transient. Artifact comparisons,
        # browser context and external fallback retain their normal contract.
        fields = route[0] | {"json_schema"}
        empty_fields = {
            "image_artifact_id", "screenshot_artifact_id", "baseline_screenshot_artifact_id",
            "bundle_artifact_id", "dom_artifact_id", "accessibility_artifact_id",
            "computed_styles_artifact_id", "runtime_artifact_id", "network_artifact_id",
            "source", "root",
        }
        return (
            bool(payload.get("image") or payload.get("image_path"))
            and set(payload) <= fields | empty_fields | {"cloud_fallback"}
            and all(payload.get(key) in (None, "") for key in empty_fields)
            and (payload.get("cloud_fallback") is None or payload.get("cloud_fallback") is False)
        )
    if path == "/api/task/transcribe":
        # Local transcription has no durable product. File access and the
        # worker's resource and cancellation checks still apply.
        return set(payload) <= route[0]
    if path == "/api/assist":
        # Supplied-text assistance has no durable product or tool effects.
        # Explicit request IDs still opt into journal replay at HTTP ingress.
        return set(payload) <= {
            "task_kind", "purpose", "text", "labels", "fields", "language",
            "model", "max_tokens", "request_id", "execution_budget",
        }
    fields, operations = route
    requested_delivery = payload.get("delivery", default_http_delivery(path, payload))
    if isinstance(requested_delivery, str):
        requested_delivery = requested_delivery.strip().lower()
    synchronous = requested_delivery == "sync" or (
        path == "/api/review/diff" and requested_delivery == "auto"
        and default_http_delivery(path, payload) == "sync"
    )
    return (
        set(payload) <= _TRANSIENT_TEXT_FIELDS | fields
        and synchronous
        and ("operation" not in payload or (
            isinstance(payload["operation"], str) and payload["operation"] in operations
        ))
        and not payload.get("conversation", False)
        and (path != "/api/delegate/repo" or payload.get("publish_task_products") is None
             or payload.get("publish_task_products") is False)
    )
