from __future__ import annotations

from typing import Any, Literal, TypeAlias
import hashlib
import json

from .budget import estimate_tokens
from .operation_contracts import execution_budget_argument_error, operation_actions

TaskAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_task", None))


def _without_batch_thinking(batch_result: Any) -> Any:
    if not isinstance(batch_result, dict) or not isinstance(batch_result.get("results"), list):
        return batch_result
    projected = dict(batch_result)
    projected["results"] = []
    for item in batch_result["results"]:
        if not isinstance(item, dict):
            projected["results"].append(item)
            continue
        row = {key: value for key, value in item.items() if key not in {"thinking", "_lah_partial_response"}}
        if item.get("_lah_partial_response") is True:
            row["partial"] = True
        projected["results"].append(row)
    return projected


def _task_reservation_scope(task_id: str, action: str, inputs: dict[str, Any]) -> str:
    """Coalesce only the same request, without retaining its prompt in scope keys."""
    encoded = json.dumps(inputs, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return f"{task_id}:{action}:{hashlib.sha256(encoded).hexdigest()}"


def local_ai_task(
    action: TaskAction,
    task: str = "",
    prompt: str = "",
    model: str = "",
    context: str = "",
    candidate: str = "",
    image_artifact_id: str = "",
    screenshot_artifact_id: str = "",
    baseline_screenshot_artifact_id: str = "",
    bundle_artifact_id: str = "",
    dom_artifact_id: str = "",
    accessibility_artifact_id: str = "",
    computed_styles_artifact_id: str = "",
    runtime_artifact_id: str = "",
    network_artifact_id: str = "",
    source: str = "",
    cloud_fallback: bool = False,
    dom: str | dict[str, Any] | None = None,
    accessibility: str | dict[str, Any] | None = None,
    computed_styles: str | dict[str, Any] | None = None,
    runtime: str | dict[str, Any] | None = None,
    bundle: str | dict[str, Any] | None = None,
    viewport: dict[str, Any] | None = None,
    url: str = "",
    page: dict[str, Any] | None = None,
    automation: dict[str, Any] | None = None,
    complexity: str = "auto",
    max_tokens: int = 0,
    context_tokens: int | None = None,
    tasks: list[dict[str, Any]] | None = None,
    cases: list[dict[str, Any]] | None = None,
    delivery: str = "sync",
    latency_budget_ms: float = 0.0,
    job_action: str = "reason",
    job_id: str = "",
    request_id: str = "",
    timeout_seconds: float = 90,
    evaluation_task_id: str = "",
    evaluation_cohort: str = "",
    quality_pass: bool | None = None,
    test_pass: bool | None = None,
    evaluation_duration_ms: float = 0.0,
    evaluation_days: int = 30,
    profile: str = "",
    root: str = "",
    workspace: str = "",
    task_id: str = "",
    include_task_context: bool = False,
    phase: str = "",
    focus: list[str] | None = None,
    preload_profile: str = "",
    changed_paths: list[str] | None = None,
    repository_revision: str = "",
    conversation: bool = False,
    conversation_id: str = "",
    approver: str | None = None,
    approval_receipt: dict[str, Any] | None = None,
    candidate_status: str = "",
    candidate_data: dict[str, Any] | None = None,
    format: str | dict[str, Any] | None = None,
    json_schema: dict[str, Any] | None = None,
    operation: Literal["fix", "review", "describe"] | None = None,
    language: str = "auto",
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
    code: str = "",
    problem: str = "",
    question: str = "",
    text: str = "",
    task_kind: str = "",
    purpose: str = "",
    labels: list[str] | None = None,
    fields: dict[str, str] | None = None,
    execution_budget: dict[str, int | float] | None = None,
    use_cascade: bool | None = None,
    smart_review: bool | None = None,
    verify_tests: bool | None = None,
) -> dict[str, Any]:
    """MCP public tool entrypoint. Run a bounded semantic task or an explicitly authorized UI automation session.

    automation uses root, task_id and a closed automation object with op
    open/act/status/close. Browser/desktop targets are default-deny; use the
    returned session_id and session_key, and a unique request_id for each act.
    Backends are installed explicitly. Unknown outcomes must never be replayed.

    Code generation actions return proposals. Missing or failed quality scores
    do not hide them; speculative_draft never applies code and never claims tests
    verified the proposed draft. speculative_draft accepts opt-in `use_cascade` and
    `smart_review`; `verify_tests` applies the proposal only in a temporary
    project copy and requires an explicit root and candidate. Speculative lint
    remains an opt-in submit job
    because it executes a local command.

    Use deterministic/indexed tools for exact facts, symbols, diffs and tests;
    use this worker for semantic generation, exploration, reasoning, review, independent
    second opinions and semantic compression. Explicit model overrides must
    match a configured model role. Semantic actions use configured local models
    without a model-quality receipt; the serving runtime checks actual model
    availability, request limits and hardware resources. Named advisory profiles use read-only
    repository tooling. Command-failure diagnosis remains opt-in and accepts
    only a narrow artifact-backed preview, never raw logs. This tool is not the
    orchestrator for native Codex subagents. The public action enum is
    feature-gated and exposed by the MCP schema, so callers must use the
    advertised actions rather than an inferred alias. Delivery and async
    constraints remain bounded; conversations are sync-only and process-memory
    only. The submit action already creates an asynchronous job: provide a
    non-empty task, select its job_action, and place long source text in context.
    There is no async flag or input_path argument. Use when one bounded semantic task should run on a configured local
    model. Use when: one bounded semantic task should run on a configured
    local model. Skip when: local-model tasks are disabled or Codex-owned
    subagent orchestration is the right owner; Local AI Hub does not route or manage native Codex agents."""
    from . import mcp_server as services_module
    if action not in services_module.operation_actions("local_ai_task", services_module.FEATURES):
        return services_module._invalid_action(
            "local_ai_task",
            action,
            services_module.operation_actions("local_ai_task", services_module.FEATURES),
            "Use Local AI Hub only for bounded local-model work; use Codex-owned orchestration for peer subagents.",
        )
    if execution_budget is not None:
        budget_error = execution_budget_argument_error("local_ai_task", action, execution_budget)
        if budget_error:
            return services_module.contract_error(budget_error)

    def _post(path: str, payload: dict[str, Any], **kwargs: Any) -> Any:
        # Forward the original request limits; only the daemon creates/restores
        # the shared ledger. Empty objects retain the server's profile defaults.
        if execution_budget is not None:
            payload = {**payload, "execution_budget": dict(execution_budget)}
        return services_module.CLIENT.post(path, payload, **kwargs)

    draft_options = {"use_cascade": use_cascade, "smart_review": smart_review, "verify_tests": verify_tests}
    if any(value is not None for value in draft_options.values()):
        if action != "speculative_draft" or any(value is not None and type(value) is not bool for value in draft_options.values()):
            return services_module.contract_error("draft options are booleans valid only for speculative_draft")
    if verify_tests is True and (not root.strip() or not candidate.strip()):
        return services_module.contract_error("verify_tests requires an explicit root and candidate file")
    if action == "speculative_draft" and (type(max_tokens) is not int or max_tokens < 0):
        return services_module.contract_error("max_tokens must be a positive integer or zero for the default")

    retired_inputs = {
        "delegate": {"prompt", "problem"},
        "explore": {"prompt", "problem"},
        "reason": {"task", "prompt"},
        "review": {"context", "candidate", "prompt"},
        "second_opinion": {"task", "prompt", "code"},
        "compress": {"context", "prompt", "candidate"},
        "route": {"prompt", "text", "candidate", "model"},
        "hardware_benchmark": {"task"},
        "speculative_draft": {"prompt", "workspace"},
        "vision": {"task", "context"},
        "eval_drift": {"prompt"},
        "complete_code": {"context", "task"},
        "scaffold": {"task", "candidate"},
        "transcribe": {"context", "task", "prompt"},
        "eval_suite": {"prompt"},
        "prompt_eval": {"task", "context"},
        "candidate_create": {"task", "candidate", "prompt", "evaluation_task_id"},
        "candidate_advance": {"task", "prompt", "evaluation_task_id", "candidate_data"},
        "candidate_promote": {"task", "prompt", "evaluation_task_id", "candidate_data"},
    }
    input_values = {
        "task": task, "prompt": prompt, "context": context,
        "candidate": candidate, "workspace": workspace, "model": model,
        "problem": problem, "question": question,
        "text": text, "code": code,
        "context_tokens": context_tokens,
        "root": root, "language": language, "candidate_data": candidate_data,
        "evaluation_task_id": evaluation_task_id,
    }
    for field in retired_inputs.get(action, ()):
        if input_values[field] not in (None, ""):
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": f"{action} accepts its canonical input; {field} is not an alias",
            }
    if action == "reason" and (not isinstance(problem, str) or not problem.strip()):
        return {
            "success": False,
            "status_code": 400,
            "terminal": True,
            "retryable": False,
            "error_code": "empty_reason_input",
            "error": "reason requires a non-empty problem",
        }
    canonical_string_fields = {
        "hardware_benchmark": ("prompt", "model"),
        "speculative_draft": ("task", "candidate", "context", "root"),
        "vision": ("prompt", "candidate"),
        "eval_drift": ("task",),
        "complete_code": ("prompt", "candidate", "language"),
        "scaffold": ("prompt", "context", "language", "model"),
        "transcribe": ("candidate", "model", "language"),
        "eval_suite": ("task", "model"),
        "prompt_eval": ("prompt",),
    }
    for field in canonical_string_fields.get(action, ()):
        if not isinstance(input_values[field], str):
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": f"{action} {field} must be a string",
            }
    if action == "prompt_eval" and candidate_data is not None and not isinstance(candidate_data, dict):
        return {
            "success": False, "status_code": 400, "terminal": True, "retryable": False,
            "error": "prompt_eval candidate_data must be an object",
        }
    if action == "candidate_create" and not isinstance(candidate_data, dict):
        return {
            "success": False, "status_code": 400, "terminal": True, "retryable": False,
            "error": "candidate_create requires candidate_data object",
        }
    if action in {"candidate_advance", "candidate_promote"}:
        if type(candidate) is not str or not candidate or candidate != candidate.strip() or "\x00" in candidate:
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": f"{action} requires a nonempty canonical candidate",
            }
    if action == "candidate_promote" and not isinstance(approval_receipt, dict):
        return {
            "success": False, "status_code": 400, "terminal": True, "retryable": False,
            "error": "candidate_promote requires approval_receipt object",
        }
    if action == "candidate_promote" and approver is not None and (
        type(approver) is not str or not approver or approver != approver.strip() or "\x00" in approver
    ):
        return {
            "success": False, "status_code": 400, "terminal": True, "retryable": False,
            "error": "candidate_promote approver must be a nonempty canonical string when supplied",
        }
    if action == "candidate_advance":
        from .agent_learning import CandidateStatus
        if type(candidate_status) is not str or candidate_status not in {
            status.value for status in CandidateStatus if status is not CandidateStatus.PROMOTED
        }:
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": "candidate_advance requires a canonical candidate_status; promotion uses its signed approval action",
            }
    try:
        mode_snapshot = services_module.load_operational_mode(services_module.configured_state_dir(services_module.CFG, create=False))
    except Exception:
        # Missing or unreadable mode state must fail closed for agent work.
        mode_snapshot = None

    deterministic_actions = {"status", "wait", "result", "cancel", "evaluation_report", "route", "compress", "prompt_eval"}
    job_control = action in {"status", "wait", "result", "cancel"}
    mode_rejection = services_module.operational_mode_gate_error(
        mode_snapshot,
        f"async_job_{action}" if job_control else action,
        requires_heavy_work=action not in deterministic_actions,
    )
    if mode_rejection is not None:
        return {**mode_rejection, "operation_not_started": True, "outcome_unknown": False}
    if action == "automation":
        if delivery != "sync" or conversation:
            return {"success": False, "error": "automation sessions require synchronous delivery without conversations", "terminal": True, "retryable": False}
        if not isinstance(automation, dict) or not root or not task_id:
            return {"success": False, "error": "automation requires root, task_id and automation object", "terminal": True, "retryable": False}
        return services_module._compact(
            _post("/api/task/automation", {"root": root, "task_id": task_id, "automation": automation}, timeout=services_module._timeout("long")),
            "general", extra_fields=["automation"],
        )
    if conversation and action not in {"delegate", "explore", "reason"}:
        return {"success": False, "error": "Conversations support delegate, explore, reason and continue only", "terminal": True, "retryable": False}
    if conversation and delivery.strip().lower() != "sync":
        return {"success": False, "error": "Conversations require delivery=sync", "terminal": True, "retryable": False}
    # Existing jobs can still be cancelled after new submissions are disabled.
    if action in {"submit", "retry"} and not getattr(services_module.FEATURES, "async_jobs", False):
        return {
            "success": False,
            "unsupported": True,
            "terminal": True,
            "retryable": False,
            "error": "Async job lifecycle is disabled (async_jobs.enabled=false)",
        }
    if action == "submit" and (not isinstance(job_action, str) or not services_module.FEATURES.async_job_action_enabled(job_action.strip().lower())):
        return {"success": False, "unsupported": True, "status_code": 403,
                "error_code": "capability_feature_disabled", "terminal": True, "retryable": False,
                "error": "async job action is disabled in configuration"}
    if action == "retry":
        if not job_id.strip() or not services_module.is_rooted_path(root):
            return {"success": False, "error": "retry requires a job ID and absolute repository root", "terminal": True, "retryable": False}
        return services_module._compact(
            _post("/api/async-jobs", {"action": action, "job_id": job_id, "root": root},
                  timeout=services_module._timeout("job_submit")),
            "status", extra_fields=["job_id", "retried_from_job_id", "outcome_unknown"],
        )
    if action in {"status", "wait", "result", "cancel"}:
        payload: dict[str, Any] = {"action": action, "job_id": job_id}
        transport_timeout = services_module._timeout("job_control")
        if action == "wait":
            control_timeout = max(0.0, float(services_module._timeout("job_control")))
            client_timeout = max(
                0.0,
                float(getattr(services_module.CLIENT, "max_request_timeout", control_timeout)),
            )
            configured_wait = max(
                0.0,
                float(services_module.CFG.get("async_jobs", {}).get("wait_max_seconds", 90)),
            )
            requested_wait = max(0.0, float(timeout_seconds))
            effective_wait = min(
                requested_wait,
                configured_wait,
                max(0.0, client_timeout - control_timeout),
            )
            payload["timeout_seconds"] = effective_wait
            transport_timeout = min(client_timeout, effective_wait + control_timeout)
        return services_module._compact(
            _post(
                "/api/async-jobs",
                payload,
                timeout=transport_timeout,
                operational_action=f"async_job_{action}",
                requires_heavy_work=False,
                request_id=request_id or None,
            ),
            "status",
            extra_fields=[*(extra_fields or []), "progress_percent", "current_stage", "progress_available"],
        )
    # Explicit short limits are allowed down to the receiving operation's floor.
    # Compression uses a target with its own 128-token minimum.
    if action in {"delegate", "explore", "reason", "review", "second_opinion", "compress"}:
        output_floor = 128 if action == "compress" else 1
        if type(max_tokens) is not int or max_tokens < 0 or 0 < max_tokens < output_floor:
            return {"success": False, "error": f"max_tokens must be at least {output_floor} when specified for {action}",
                    "operation_not_started": True, "terminal": True, "retryable": False}
    if action == "browser":
        capture = _post("/api/task/browser", {"url": url, "viewport": viewport}, timeout=services_module._timeout("quick"))
        return services_module._compact(
            capture,
            "general",
            extra_fields=["url", "title", "dom_snapshot", "dom_truncated", "dom_preview_truncated",
                          "dom_artifact_id", "screenshot_artifact_id", "screenshot_mime_type", "screenshot_size_bytes",
                          "network_requests_denied"],
        )
    if action == "evaluation_record":
        return services_module._compact(_post("/api/evaluation", {
            "action": "record", "task_id": evaluation_task_id, "cohort": evaluation_cohort,
            "quality_pass": quality_pass, "test_pass": test_pass, "duration_ms": evaluation_duration_ms,
        }), "status")
    if action == "evaluation_report":
        return services_module._compact(_post("/api/evaluation", {"action": "report", "days": evaluation_days}), "status")
    if action in {"candidate_create", "candidate_advance", "candidate_promote"}:
        if action == "candidate_create":
            learning_payload = {
                "action": "create_candidate", "candidate": candidate_data,
            }
        elif action == "candidate_advance":
            learning_payload = {
                "action": "advance", "candidate_id": candidate, "status": candidate_status,
            }
        else:
            learning_payload = {
                "action": "promote", "candidate_id": candidate, "approval_receipt": approval_receipt,
                **({"approver": approver} if approver is not None else {}),
            }
        result = _post(
            "/api/agent-state/learning", learning_payload, timeout=services_module._timeout("quick"),
        )
        # The signed snapshot must survive intact; the MCP wire boundary either
        # emits this complete result or acknowledges it without a partial snapshot.
        return result if isinstance(result, dict) and result.get("success") is True else services_module._compact(result, "status")
    if action == "assist":
        forbidden = [
            name for name, bad in (
                ("delivery", delivery.strip().lower() != "sync"),
                ("conversation", bool(conversation)),
                ("profile", bool(profile)),
                ("task_id", bool(task_id)),
                ("root", bool(root)),
                ("context", bool(context)),
            ) if bad
        ]
        if forbidden:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False,
                    "error_code": "assist_scope_mismatch",
                    "error": f"assist does not accept {', '.join(forbidden)}; omit them (assist is synchronous supplied-text work only)"}
        payload = {
            "task_kind": task_kind, "purpose": purpose, "text": text,
            "labels": labels or [], "fields": fields or {}, "language": language if language != "auto" else "*",
            "max_tokens": max_tokens or 256, "model": model,
        }
        error = services_module.validate_operation_arguments(
            "local_ai_task", "assist", {"action": "assist", **payload}, features=services_module.FEATURES,
        )
        if error:
            return services_module.contract_error(error)
        return services_module._compact(
            _post("/api/assist", payload, timeout=services_module._timeout("model")),
            "delegate", extra_fields=["complete", "task_kind", "purpose", "result", "model", "advisory_only", "executed_tools",
                "last_admission_vram_budget_bytes", "last_admission_vram_available_bytes", "last_admission_vram_required_bytes"],
        )
    if profile:
        server_static = services_module._validated_static_surface_active()
        profiles_enabled = (services_module.FEATURES.subagents if server_static
                            else services_module.PROFILE_CATALOG.enabled)
        if not profiles_enabled:
            return {"success": False, "unsupported": True, "error": "Ollama subagent profiles disabled"}
        if not root or not services_module.is_rooted_path(root):
            return {"success": False, "unsupported": True,
                    "error": "Named Ollama profiles require an explicit absolute repository root"}
        if action not in {"delegate", "explore", "reason", "review", "second_opinion", "submit"}:
            return {"success": False, "unsupported": True, "error": "Ollama profiles support delegate, explore, reason, review, second_opinion and submit only"}
        try:
            if server_static:
                # The verified same-config static receipt knows the actual
                # profile surface but intentionally carries no model names.
                # Preserve known profile identity and caller model validity;
                # the backend resolves its configured model and runtime route.
                allowed = services_module.FEATURES.subagent_profiles
                if profile.strip().lower() not in allowed:
                    raise ValueError(f"unknown or disabled Ollama subagent profile; valid profiles: {', '.join(allowed)}")
                if model:
                    from .model_retirement import is_retired_model_on_host
                    if (not isinstance(model, str) or model != model.strip() or "\x00" in model
                            or is_retired_model_on_host(model)):
                        raise ValueError("Ollama subagent model is invalid or retired on this host")
            else:
                services_module.PROFILE_CATALOG.resolve(profile, model_override=model)
        except ValueError as exc:
            return {"success": False, "unsupported": True, "error": str(exc)}
    # Async task context must be compiled by the server worker after it binds
    # the durable request budget. Do not spend untracked preprocessing time in
    # the submitting MCP process.
    if type(include_task_context) is not bool or (include_task_context and not task_id.strip()):
        return {"success": False, "terminal": True, "retryable": False,
                "error": "include_task_context requires a task_id"}
    contextual_actions = {"delegate", "explore", "continue", "reason", "review", "second_opinion"}
    if action == "submit":
        contextual_actions.add("review_diff")
    if include_task_context and (job_action if action == "submit" else action) not in contextual_actions:
        return {"success": False, "terminal": True, "retryable": False,
                "error": "This action does not accept compiled task context"}
    # Direct review carries compiled facts through the existing static_facts
    # field. Do not lose that field if delivery can queue an asynchronous job.
    if include_task_context and action == "review" and not profile:
        mode = delivery.strip().lower()
        if mode != "sync" and not (mode == "auto" and type(latency_budget_ms) in (int, float) and latency_budget_ms == 0):
            return {"success": False, "terminal": True, "retryable": False,
                    "error": "Direct review with compiled task context requires synchronous delivery (sync or auto with zero latency budget)"}
    if action == "submit" or not include_task_context:
        task_context_meta: dict[str, Any] = {}
    else:
        context, task_context_meta = services_module._load_task_context(
            task_id=task_id,
            root=root,
            context=context,
            phase=phase,
            focus=focus,
            preload_profile=preload_profile,
            changed_paths=changed_paths,
            repository_revision=repository_revision,
            token_budget=max_tokens,
        )
        if not task_context_meta.get("success", False):
            return task_context_meta
    context_evidence_ids = list(task_context_meta.get("evidence_ids") or [])
    if action == "submit":
        submit_payload: dict[str, Any] = {
            "action": action, "job_action": job_action, "job_id": job_id, "timeout_seconds": timeout_seconds,
            "task": task, "context": context, "candidate": candidate, "complexity": complexity,
            **({"model": model} if model else {}),
            "max_tokens": max_tokens, "tasks": tasks or [], "profile": profile, "root": root, "workspace": workspace,
            "task_id": task_id, "phase": phase, "focus": list(focus or []),
            "include_task_context": include_task_context,
            "preload_profile": preload_profile, "changed_paths": list(changed_paths or []),
            "repository_revision": repository_revision,
        }
        if job_action == "speculative_lint":
            # The lint worker consumes paths; MCP names this input changed_paths.
            submit_payload["paths"] = list(changed_paths or [])
        if request_id:
            submit_payload["request_id"] = request_id
        submitted = _post(
            "/api/async-jobs", submit_payload,
            timeout=services_module._timeout("job_submit"), request_id=request_id or None,
        )
        projected = services_module._compact(submitted, "status", extra_fields=extra_fields)
        if isinstance(submitted, dict) and isinstance(projected, dict):
            for key in ("job_id", "task_id", "state", "coalesced", "idempotent_replay",
                        "durability", "admission_state", "conflict", "outcome_unknown",
                        "terminal", "retryable", "operation_not_started"):
                item = submitted.get(key)
                if isinstance(item, bool) or (isinstance(item, str) and len(item) <= 160
                                              and not any(ord(c) < 32 or ord(c) == 127 for c in item)):
                    projected[key] = item
        return projected
    budgeted_actions = {"continue", "delegate", "explore", "reason", "review", "second_opinion", "compress"}
    if task_id.strip() and action in budgeted_actions and services_module.ROOT_FAMILY_BUDGET.default_limit:
        family_key = services_module.hashlib.sha1(services_module._client_root(root).encode("utf-8", "replace"), usedforsecurity=False).hexdigest()[:16]
        output_tokens = max_tokens or 4096
        input_tokens = sum(estimate_tokens(str(value or "")) for value in (
            task, prompt, context, candidate, code, problem, question, text,
            changed_paths, repository_revision, format, json_schema,
        ))
        budget_scope = _task_reservation_scope(task_id, action, {
            "task": task, "prompt": prompt, "context": context, "candidate": candidate,
            "code": code, "problem": problem, "question": question, "text": text,
            "model": model, "profile": profile, "root": root, "workspace": workspace,
            "phase": phase, "focus": focus, "preload_profile": preload_profile,
            "include_task_context": include_task_context,
            "changed_paths": changed_paths, "repository_revision": repository_revision,
            "max_tokens": max_tokens, "format": format, "json_schema": json_schema,
            "conversation": conversation, "conversation_id": conversation_id,
            "complexity": complexity, "execution_budget": execution_budget,
            "delivery": delivery, "latency_budget_ms": latency_budget_ms,
            "request_id": request_id, "tasks": tasks, "timeout_seconds": timeout_seconds,
        })
        reservation_owner = f"{task_id}:{services_module.uuid.uuid4().hex}"
        admission = services_module.ROOT_FAMILY_BUDGET.reserve(
            family_key,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            limit=services_module.ROOT_FAMILY_BUDGET.default_limit,
            task_id=task_id,
            scope=budget_scope,
            owner=reservation_owner,
        )
        if admission.get("status") == "rejected":
            return {
                "success": False,
                "terminal": not bool(admission.get("retryable", False)),
                "retryable": bool(admission.get("retryable", False)),
                "error": str(admission.get("reason", "root family budget denied")),
                "budget": admission,
            }
        if admission.get("status") == "coalesced":
            return {
                "success": False,
                "coalesced": True,
                "in_progress": True,
                "operation_not_started": True,
                "request_not_sent": True,
                "terminal": False,
                "retryable": False,
                "error": "matching task action is already in progress",
                "budget": {key: admission[key] for key in ("status", "family", "scope") if key in admission},
            }
        if admission.get("status") == "accepted":
            services_module._CURRENT_ROOT_FAMILY_RESERVATION.set({
                "reservation_id": admission["reservation_id"],
                "owner": reservation_owner,
            })
    if action == "continue":
        if profile:
            return {"success": False, "unsupported": True, "error": "Conversations do not support profiles"}
        if not conversation_id.strip():
            return {"success": False, "error": "conversation_id is required", "terminal": True, "retryable": False}
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post("/api/conversations/continue", {
            "conversation_id": conversation_id, "task": task, "context": context, **({"model": model} if model else {}),
        }, timeout=services_module._timeout("model")), task=task, context=context, changed_paths=changed_paths), task_context_meta), "delegate")
    if profile:
        profile_task = problem if action == "reason" else question if action == "second_opinion" else task
        profile_candidate = code if action == "review" else candidate
        payload = {
            "profile": profile, "task": profile_task, "context": context, "candidate": profile_candidate,
            "complexity": complexity, "max_tokens": max_tokens, "priority": 5,
            "root": root, "workspace": workspace or None,
            "operation": action, "model": model,
            "changed_paths": changed_paths or [],
            "evidence_ids": context_evidence_ids,
            "repository_revision": repository_revision,
        }
        endpoint = "/api/delegate/repo" if root else "/api/delegate"
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post(endpoint, payload, timeout=services_module._timeout("model")), task=task, context=context, changed_paths=changed_paths), task_context_meta), "delegate")
    if action in {"delegate", "explore"}:
        payload = {
            "task": task, "context": context, "complexity": complexity, **({"max_tokens": max_tokens} if max_tokens else {}),
            "delivery": delivery, "latency_budget_ms": latency_budget_ms, "model": model,
            "operation": action, "changed_paths": changed_paths or [], "repository_revision": repository_revision,
            "root": root or None, "workspace": workspace or None,
            "evidence_ids": context_evidence_ids,
        }
        if format is not None or json_schema is not None:
            payload["format"] = json_schema if json_schema is not None else format
        if conversation:
            payload["conversation"] = True
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post("/api/delegate", payload, timeout=services_module._timeout("model")), task=task, context=context, changed_paths=changed_paths), task_context_meta), "explore" if action == "explore" else "delegate")
    if action == "reason":
        problem_input = problem
        payload = {
            "problem": problem_input, "context": context, **({"max_tokens": max_tokens} if max_tokens else {}),
            "delivery": delivery, "latency_budget_ms": latency_budget_ms, "model": model,
            "operation": "reason", "changed_paths": changed_paths or [], "repository_revision": repository_revision,
            "root": root or None, "workspace": workspace or None,
            "evidence_ids": context_evidence_ids,
        }
        if format is not None or json_schema is not None:
            payload["format"] = json_schema if json_schema is not None else format
        if conversation:
            payload["conversation"] = True
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post("/api/reason", payload, timeout=services_module._timeout("model")), task=problem_input, context=context, changed_paths=changed_paths), task_context_meta), "reason")
    if action == "review":
        code_input = code
        instructions_input = task or "Report actionable defects only."
        payload = {
            "code": code_input, "instructions": instructions_input,
            "complexity": complexity, **({"max_tokens": max_tokens} if max_tokens else {}),
            "delivery": delivery, "latency_budget_ms": latency_budget_ms, "model": model,
            "operation": "review", "changed_paths": changed_paths or [], "repository_revision": repository_revision,
            "root": root or None, "workspace": workspace or None,
            "evidence_ids": context_evidence_ids,
            **({"static_facts": context} if include_task_context else {}),
        }
        if format is not None or json_schema is not None:
            payload["format"] = json_schema if json_schema is not None else format
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post("/api/review", payload, timeout=services_module._timeout("model")), task=task, context=code_input, changed_paths=changed_paths, review_source=code_input, allow_text_review=(format == "text" and json_schema is None), custom_review_format=(isinstance(format, dict) or isinstance(json_schema, dict))), task_context_meta), "review")
    if action == "second_opinion":
        question_input = question
        candidate_input = candidate
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post("/api/second-opinion", {
            "question": question_input, "candidate": candidate_input, "context": context if candidate_input != context else "", **({"max_tokens": max_tokens} if max_tokens else {}),
            "delivery": delivery, "latency_budget_ms": latency_budget_ms, "model": model, "complexity": complexity,
            "changed_paths": changed_paths or [], "repository_revision": repository_revision,
            "root": root or None, "workspace": workspace or None,
            "evidence_ids": context_evidence_ids,
        }, timeout=services_module._timeout("model")), task=question_input, context=context, changed_paths=changed_paths), task_context_meta), "second_opinion")
    if action == "compress":
        text_input = text
        return services_module._compact(services_module._attach_task_context_receipt(services_module._quality_check_semantic_result(_post("/api/compress", {
            "text": text_input, **({"instruction": task} if task else {}),
            "target_tokens": max_tokens or 650,
            **({"model": model} if model else {}),
            "root": root or None, "evidence_ids": context_evidence_ids,
            "delivery": delivery, "latency_budget_ms": latency_budget_ms,
        }, timeout=services_module._timeout("model")), task=task, context=text_input, changed_paths=changed_paths), task_context_meta), "compress")
    if action == "route":
        return services_module._compact(_post("/api/route", {"text": context, "query": task, "delivery": delivery, "latency_budget_ms": latency_budget_ms}, timeout=services_module._timeout("model")), "route")
    if action == "batch":
        batch_payload = {"tasks": tasks or [], "delivery": delivery, "latency_budget_ms": latency_budget_ms}
        requested, _, _, budget_enabled = services_module._response_budget("batch", services_module._CURRENT_RESPONSE_OPTIONS.get())
        if budget_enabled:
            batch_payload["response_budget_tokens"] = requested
        batch_result = _post("/api/delegate/batch", batch_payload, timeout=services_module._timeout("long"))
        batch_result = _without_batch_thinking(batch_result)
        projected = services_module._compact(batch_result, "delegate")
        if isinstance(batch_result, dict) and isinstance(projected, dict):
            from .batch_contract import restore_batch_recovery_fields
            restore_batch_recovery_fields(batch_result.get("results"), projected.get("results"))
        budget = projected.get("response_budget") if isinstance(projected, dict) else None
        lost_items = (isinstance(batch_result, dict) and isinstance(projected, dict)
                      and not services_module._batch_items_retained(batch_result.get("results"), projected.get("results")))
        if (isinstance(budget, dict) and budget.get("rejected") is True) or lost_items:
            if lost_items:
                projected = {"success": False, "error": "batch result unavailable in bounded response",
                             **({"request_id": batch_result["request_id"]} if isinstance(batch_result.get("request_id"), str) else {})}
            if isinstance(batch_result, dict) and batch_result.get("request_not_sent") is True:
                projected["request_not_sent"] = True
            else:
                # Dispatch already happened; a projection error is not a preflight refusal.
                projected["outcome_unknown"] = True
            if isinstance(batch_result, dict) and isinstance(batch_result.get("request_id"), str):
                projected.setdefault("request_id", batch_result["request_id"])
            if isinstance(batch_result, dict) and isinstance(batch_result.get("output_artifact_id"), str):
                projected["output_artifact_id"] = batch_result["output_artifact_id"]
        return projected
    if action == "benchmark":
        return services_module._compact(_post("/api/benchmark", {}, timeout=services_module._timeout("long")), "status")
    if action == "hardware_benchmark":
        payload = {"model": model or "", "prompt": prompt, "num_tokens": max_tokens or 40}
        if context_tokens is not None:
            payload["context_tokens"] = context_tokens
        return services_module._compact(_post("/api/benchmark/run", payload, timeout=services_module._timeout("long")), "hardware_benchmark")
    if action == "speculative_draft":
        return services_module._compact(_post("/api/task/speculative_draft", {
            "task": task, "file": candidate, "context": context, "root": root, **({"model": model} if model else {}),
            **({"max_tokens": max_tokens} if max_tokens else {}),
            **{key: value for key, value in draft_options.items() if value is not None},
        }, timeout=services_module._timeout("model")), "delegate")
    if action == "vision":
        effective_image = image_artifact_id
        payload = {
            "prompt": prompt,
            "image": candidate,
            "model": model,
            "image_artifact_id": effective_image,
            "screenshot_artifact_id": screenshot_artifact_id,
            "baseline_screenshot_artifact_id": baseline_screenshot_artifact_id,
            "bundle_artifact_id": bundle_artifact_id,
            "dom_artifact_id": dom_artifact_id,
            "accessibility_artifact_id": accessibility_artifact_id,
            "computed_styles_artifact_id": computed_styles_artifact_id,
            "runtime_artifact_id": runtime_artifact_id,
            "network_artifact_id": network_artifact_id,
            "source": source,
            "cloud_fallback": cloud_fallback,
            "root": root,
        }
        if json_schema is not None:
            payload["json_schema"] = json_schema
        if operation is not None:
            payload["operation"] = operation
        for name, value in {
            "dom": dom,
            "accessibility": accessibility,
            "computed_styles": computed_styles,
            "runtime": runtime,
            "viewport": viewport,
            "page": page,
            "bundle": bundle,
        }.items():
            if value is not None:
                payload[name] = value
        return services_module._compact(_post("/api/task/vision", payload, timeout=services_module._timeout("model")), "delegate")
    if action == "transcribe":
        audio = candidate
        transcribe_payload = {
            "audio_path": audio,
            "model": model,
        }
        language_hint = str(language or "").strip()
        if language_hint and language_hint.casefold() != "auto":
            transcribe_payload["language"] = language_hint
        return services_module._compact(_post("/api/task/transcribe", transcribe_payload, timeout=services_module._timeout("long")), "delegate")
    if action == "eval_suite":
        eval_payload: dict[str, Any] = {"suite_name": task or "default"}
        if model:
            eval_payload["model"] = model[:160]
        if cases is not None:
            if not isinstance(cases, list) or not 1 <= len(cases) <= 32 or any(not isinstance(item, dict) for item in cases):
                return {
                    "success": False, "status_code": 400, "terminal": True, "retryable": False,
                    "error_code": "invalid_eval_suite_cases",
                    "error": "cases must contain 1 to 32 objects; omit cases to use the built-in suite",
                }
            bounded_cases: list[dict[str, Any]] = []
            for raw_case in cases:
                supported_case_fields = {
                    "id", "input", "expected", "max_words", "allowed_citations",
                    "required_citations", "forbidden_phrases", "include_response_text",
                }
                unknown_fields = set(raw_case) - supported_case_fields
                if unknown_fields:
                    return {
                        "success": False, "status_code": 400, "terminal": True, "retryable": False,
                        "error_code": "invalid_eval_case_rubric",
                        "error": f"unsupported eval case fields: {', '.join(sorted(str(item) for item in unknown_fields))}",
                    }
                bounded_case: dict[str, Any] = {
                    "id": str(raw_case.get("id", "case"))[:120],
                    "input": str(raw_case.get("input", ""))[:4000],
                    "expected": str(raw_case.get("expected", ""))[:2000],
                }
                if "max_words" in raw_case:
                    max_words = raw_case["max_words"]
                    if type(max_words) is not int or not 1 <= max_words <= 1000:
                        return {
                            "success": False, "status_code": 400, "terminal": True, "retryable": False,
                            "error_code": "invalid_eval_case_rubric", "error": "max_words must be an integer from 1 to 1000",
                        }
                    bounded_case["max_words"] = max_words
                if "include_response_text" in raw_case:
                    include_response_text = raw_case["include_response_text"]
                    if type(include_response_text) is not bool:
                        return {
                            "success": False, "status_code": 400, "terminal": True, "retryable": False,
                            "error_code": "invalid_eval_case_rubric",
                            "error": "include_response_text must be a boolean",
                        }
                    bounded_case["include_response_text"] = include_response_text
                for field in ("allowed_citations", "required_citations", "forbidden_phrases"):
                    if field not in raw_case:
                        continue
                    values = raw_case[field]
                    if (
                        not isinstance(values, list) or not 1 <= len(values) <= 32
                        or any(not isinstance(value, str) or not value.strip() or len(value) > 512 for value in values)
                    ):
                        return {
                            "success": False, "status_code": 400, "terminal": True, "retryable": False,
                            "error_code": "invalid_eval_case_rubric",
                            "error": f"{field} must contain 1 to 32 nonempty strings of at most 512 characters",
                        }
                    bounded_case[field] = values
                bounded_cases.append(bounded_case)
            if bounded_cases:
                eval_payload["cases"] = bounded_cases
        return services_module._compact(_post("/api/task/eval_suite", eval_payload, timeout=services_module._timeout("long")), "status")
    if action == "prompt_eval":
        return services_module._compact(_post("/api/task/prompt_eval", {
            "template": prompt, "variables": candidate_data if candidate_data is not None else {},
        }, timeout=services_module._timeout("state_control")), "delegate",
            extra_fields=[*(extra_fields or []), "variables_encountered", "variables_applied",
                          "variables_unused", "variables_unresolved", "variable_usage_counts"])
    if action == "eval_drift":
        return services_module._compact(_post("/api/task/eval_drift", {
            "suite_name": task or "default",
            **({"model": model} if model else {}),
        }, timeout=services_module._timeout("long")), "status")
    if action == "complete_code":
        return services_module._compact(_post("/api/complete", {
            "prefix": prompt, "suffix": candidate, "max_tokens": max_tokens or 80,
            "language": language if language and language.casefold() != "auto" else "auto",
            **({"model": model} if model else {}),
        }, timeout=services_module._timeout("model")), "status")
    if action == "scaffold":
        return services_module._compact(_post("/api/task/scaffold", {
            "prompt": prompt, "context": context, "language": language if language and language.casefold() != "auto" else "python",
            "max_tokens": max_tokens or 4096, **({"model": model} if model else {}),
        }, timeout=services_module._timeout("model")), "delegate")
    return services_module._invalid_action("local_ai_task", action, tuple(services_module.TaskAction.__args__), "Use Local AI Hub only for bounded local-model work; use Codex-owned orchestration for peer subagents.")
