from __future__ import annotations

from typing import Any


def _load_task_context(
    *,
    task_id: str,
    root: str,
    context: str,
    phase: str = "",
    focus: list[str] | None = None,
    preload_profile: str = "",
    changed_paths: list[str] | None = None,
    repository_revision: str = "",
    token_budget: int = 0,
) -> tuple[str, dict[str, Any]]:
    """Fetch one unified Agent OS + repository context for a model call."""
    from . import mcp_server as services_module
    if not task_id.strip():
        return context, {}
    payload = {
        "action": "compile",
        "task_id": task_id,
        "token_budget": token_budget or 4000,
        "root": services_module._client_root(root),
        "phase": phase,
        "focus": list(focus or []),
        "preload_profile": preload_profile,
        "changed_paths": list(changed_paths or []),
        "repository_revision": repository_revision,
        "compact": True,
    }
    raw = services_module.CLIENT.post("/api/agent-state/context", payload, timeout=services_module._timeout("context"))
    if not isinstance(raw, dict):
        return "", {
            "success": False,
            "terminal": True,
            "retryable": False,
            "error": "task context response must be a JSON object",
        }
    task_context = raw.get("task_context")
    if type(raw.get("success")) is not bool or (
        raw.get("success") is True and type(raw.get("complete")) is not bool
    ):
        return "", {
            "success": False, "terminal": True, "retryable": False,
            "error": "task context response requires explicit boolean success and completeness",
        }
    if raw["success"] is False or raw["complete"] is False:
        return "", {
            "success": False,
            "terminal": bool(raw.get("terminal", False)),
            "retryable": False if raw.get("terminal") is True else bool(raw.get("retryable", True)),
            "error": str(raw.get("error") or "task context is incomplete"),
            "task_context": task_context if isinstance(task_context, dict) else {},
        }
    if not isinstance(task_context, dict) or (
        task_context.get("success") is not True or task_context.get("complete") is not True
    ):
        return "", {
            "success": False, "terminal": True, "retryable": False,
            "error": "task context response requires a complete canonical task_context object",
        }
    task_text = task_context.get("text")
    if not isinstance(task_text, str):
        return "", {
            "success": False, "terminal": True, "retryable": False,
            "error": "task_context.text must be a string",
        }
    task_text = task_text.strip()
    if not task_text:
        return "", {
            "success": False,
            "terminal": True,
            "retryable": False,
            "error": "task context is empty",
            "task_context": task_context,
        }
    context_id = str(task_context.get("context_id") or "")[:80]
    context_etag = str(task_context.get("etag") or "")[:80]
    evidence_ids = [str(item)[:120] for item in (task_context.get("evidence_ids") or [])[:64] if str(item)]
    # Identity belongs in the response metadata. Only source IDs, when present,
    # are useful to the model for referring back to evidence.
    evidence = "Evidence IDs: " + ", ".join(evidence_ids) if evidence_ids else ""
    merged = "\n\n".join(part for part in (context.strip(), "Task-scoped context:\n" + task_text, evidence) if part)
    return merged, {
        "success": True,
        "context_id": context_id,
        "etag": context_etag,
        "evidence_ids": evidence_ids,
    }

def _attach_task_context_receipt(result: Any, metadata: dict[str, Any]) -> Any:
    """Expose the exact task-context receipt used by a semantic model call."""
    if not isinstance(result, dict) or not metadata.get("success"):
        return result
    enriched = dict(result)
    enriched["task_context_id"] = str(metadata.get("context_id") or "")[:80]
    enriched["task_context_etag"] = str(metadata.get("etag") or "")[:80]
    enriched["task_context_evidence_ids"] = [
        str(item)[:120] for item in (metadata.get("evidence_ids") or [])[:64] if str(item)
    ]
    return enriched

def _quality_check_semantic_result(
    result: Any,
    *,
    task: str,
    context: str,
    changed_paths: list[str] | None = None,
    review_source: str | None = None,
    allow_text_review: bool = False,
    custom_review_format: bool = False,
) -> Any:
    from . import mcp_server as services_module
    if not isinstance(result, dict) or type(result.get("success")) is not bool:
        return {
            "success": False, "terminal": True, "retryable": False,
            "error_code": "invalid_semantic_result",
            "error": "Local semantic backend must return an object with explicit boolean success.",
        }
    if result["success"] is False:
        return result
    from .semantic_quality import reject_invalid_semantic_output, semantic_job_pending

    uncertain = any(result.get(key) is True for key in ("outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response"))
    if semantic_job_pending(result) and not uncertain:
        # A queued job has no model output to assess yet.
        return {**result, "advisory_only": True, **({"review_status": "pending"} if review_source is not None else {})}
    pending_state = bool(result.get("job_id")) and result.get("state") in ("queued", "running", "cancelling")
    if (uncertain or pending_state or any(result.get(key) is True for key in (
            "in_progress", "timed_out", "cancelled", "preempted", "partial", "output_truncated", "incomplete", "operation_not_started",
    )) or result.get("complete") is False or result.get("stop_reason") == "length" or result.get("final_response_produced") is False
            or result.get("final_response_status") in ("empty", "truncated", "incomplete")):
        return {**result, "success": False, "incomplete": True, "retryable": False,
                "error_code": result.get("error_code") or "semantic_result_incomplete",
                "error": result.get("error") or "Local semantic result is incomplete."}
    # A semantic success is only meaningful when it carries a usable payload.
    # Empty model output used to leak through as success=true and poisoned
    # caches/async handoffs with no evidence for the caller.
    content_keys = ("text", "summary", "artifact_id", "result", "results", "task_context", "candidate")
    def has_payload(key: str) -> bool:
        value = result.get(key)
        if isinstance(value, str):
            return bool(value.strip())
        if key in {"text", "summary", "artifact_id"}:
            return False
        if isinstance(value, (dict, list)):
            return bool(value)
        return key == "result" and type(value) in (int, float)

    has_content = any(has_payload(key) for key in content_keys)
    if not has_content:
        result = dict(result)
        result.update({
            "success": False,
            "terminal": True,
            "retryable": False,
            "incomplete": True,
            "error_code": "empty_semantic_result",
            "error": "Local semantic backend returned success without text, summary, result, or artifact reference.",
        })
        return result
    if review_source is None:
        # Do not generate a generic assessment. Preserve explicit upstream
        # rejections and normalize malformed annotations without changing success.
        if not any(key in result for key in ("semantic_quality", "review_consistency")):
            return result
        result = {**result, "advisory_only": True}
        prior = result.get("semantic_quality", result.get("review_consistency"))
        base = prior if isinstance(prior, dict) else {}
        result["semantic_quality"] = services_module.constrain_semantic_quality(base, result)
        return reject_invalid_semantic_output(result, result["semantic_quality"])
    evidence_paths = [str(path) for path in (changed_paths or []) if str(path).strip()]
    if not evidence_paths:
        evidence_paths = list(dict.fromkeys(services_module._SEMANTIC_PATH_RE.findall(context)))[:64]
    if review_source is not None and "review_consistency" not in result:
        from .semantic_quality import assess_review_consistency, optional_advisory_assessment
        result = dict(result)
        review_quality = optional_advisory_assessment(
            assess_review_consistency, result, evidence_paths, source_diff=review_source,
        )
        review_quality = services_module.constrain_semantic_quality(review_quality, result)
        result["review_consistency"] = review_quality
    # Explicit reviews already carry a source-grounded consistency result.
    # Do not run a second generic path-overlap assessment on that report.
    prior = result.get("semantic_quality", result.get("review_consistency"))
    base = prior if isinstance(prior, dict) else {"usable": False, "reason": "review_assessment_unavailable"}
    quality = services_module.constrain_semantic_quality(base, result)
    result["advisory_only"] = True
    result["semantic_quality"] = quality
    if review_source is not None:
        # Transport success cannot establish that a review is usable.
        result["review_status"] = "usable_advisory" if quality.get("usable") else "requires_verification"
    if not quality.get("usable", False):
        reason = quality.get("bypass_reason", quality.get("reason", "quality_gate"))
        result["quality_warning"] = f"advisory semantic output requires verification: {reason}"
        result["bypass_reason"] = reason
    return reject_invalid_semantic_output(result, quality,
                                          require_structured=review_source is not None and not allow_text_review,
                                          custom_format=custom_review_format)
