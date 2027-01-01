from __future__ import annotations

from .trace_context import current as current_trace_context, observer
from .monotonic_deadline import (DeadlineExceededError, current_deadline, current_resident_relevance_deadline,
                                 resident_relevance_stage, record_resident_relevance_reason)
from .basalt_routes import configured_basalt_model_ids
from .service_context import explicit_relevance_model, warm_relevance_response_schema
from .prompt_contracts import MODEL_SUBSTITUTION_CONTRACT_VERSION
from .execution_admission import (advisory_text_generation, generation_boundary,
                                 measured_usage, model_input_tokens, request_budgeted)
from .request_budget import BudgetExceededError, ExecutionBudget, current_execution_budget, execution_budget_scope
from .scheduler import QueueFullError, shared_admission_rejection
from .monotonic_deadline import MonotonicDeadline
import copy
import json
import math
import re
import sqlite3
import threading
import time
from . import (
    __version__,
)
from .budget import (
    estimate_tokens,
    fit_text,
)
from .cache import (
    _completed_cache_result,
    stable_hash,
)
from .json_utils import (
    dumps as json_dumps,
)
from .normalizer import (
    normalize_query,
    postprocess_model_output,
)
from .repository_scope import (
    reject_retired_tenancy_fields,
)
from .scheduler import (
    SchedulerAdmissionTimeoutError, SchedulerCancelledError,
)
from .model_policy import explicit_basalt_context_limit, resource_device_for_model
from .service_cancellation import (
    _LinkedCancelEvent,
    resolve_request_cancel_event,
)
from .service_helpers import (
    _backend_completion_metadata,
    _generation_cache_dispatch,
    cache_decision_reason,
    generation_cache_key,
    is_retryable_local_backend_error,
    logger,
    normalize_context_for_hash,
)
from .state_paths import (
    configured_state_dir,
)
from typing import (
    Any,
    Mapping,
)


def _missing_basalt_before_dispatch(response: Any) -> bool:
    from .basalt_profiles import UNAVAILABLE_BASALT_FILES
    if (not isinstance(response, dict) or response.get("operation_not_started") is not True
            or response.get("success") is True):
        return False
    admission = response.get("admission")
    return (
        isinstance(admission, dict) and admission.get("state") == "rejected"
        and isinstance(admission.get("reason"), str)
        and admission.get("reason") in UNAVAILABLE_BASALT_FILES
        and response.get("error_code") == admission.get("reason")
        and not any(response.get(key) for key in (
            "outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
            "partial", "incomplete", "request_sent", "generation_dispatched", "cancelled", "preempted", "timed_out",
        ))
    )


def _model_capacity_rejection_before_dispatch(response: Any) -> bool:
    """Only a confirmed model-specific capacity refusal can try a configured alternative."""
    if (not isinstance(response, dict) or response.get("success") is True
            or response.get("operation_not_started") is not True
            or response.get("terminal") is False
            or any(response.get(key) for key in (
                "outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
                "partial", "incomplete", "request_sent", "generation_dispatched",
                "cancelled", "preempted", "timed_out",
            ))):
        return False
    admission = response.get("admission")
    return (isinstance(admission, dict) and admission.get("state") == "rejected"
            and admission.get("reason") in {"vram_budget", "vram_budget_after_unload"}
            and response.get("error_code") == admission.get("reason"))


def _completed_generation_cache_result(value: Any) -> bool:
    """Only reuse actual completed generation products."""
    return (isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get("text"), str) and bool(value["text"])
            and _completed_cache_result(value))


def _settle_generation_reservation(ticket: Any, response: dict[str, Any]) -> dict[str, Any] | None:
    confirmed = bool(_backend_completion_metadata(response)) and not any(
        response.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")
    ) and not response.get("_lah_retry_count")
    try:
        ticket.complete(input_tokens=measured_usage(response, "prompt_eval_count"),
                        output_tokens=measured_usage(response, "eval_count"), confirmed=confirmed)
    except BudgetExceededError as error:
        # Accounting can discover an overrun after the backend has finished.
        return {**error.result(), **({"_lah_backend_completed": True,
                "completed_cleanly_with_app_error": True} if confirmed else {
                "outcome_unknown": True, "cleanup_unconfirmed": True})}
    return None


def _record_generation_telemetry(telemetry: Any, method: str, *args: Any, **kwargs: Any) -> None:
    """Optional telemetry must never replace a physical model result."""
    try:
        getattr(telemetry, method)(*args, **kwargs)
    except Exception as exc:
        logger.debug("Generation telemetry failed: %s", type(exc).__name__)

def _requested_output_validator(schema: Any) -> Any:
    """Build a local-only validator for an explicitly supplied JSON schema."""
    if not isinstance(schema, dict):
        return None
    from jsonschema.validators import Draft202012Validator
    from referencing import Registry

    def local_references(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"$ref", "$dynamicRef", "$recursiveRef"} and isinstance(child, str) and not child.startswith("#"):
                    raise ValueError("external schema references are unavailable")
                local_references(child)
        elif isinstance(value, list):
            for child in value:
                local_references(child)

    local_references(schema)
    Draft202012Validator.check_schema(schema)
    # Never retrieve remote schemas from a caller-controlled reference.
    return Draft202012Validator(schema, registry=Registry())


def _requested_output_matches(validator: Any, text: str) -> bool:
    if validator is None:
        return True
    try:
        def reject_constant(_value: str) -> None:
            raise ValueError("non-finite JSON number")
        value = json.loads(text, parse_constant=reject_constant)
        return validator.is_valid(value)
    except Exception:
        return False


class ServiceGenerationMixin:
    @request_budgeted
    def _generate(
        self,
        model: str,
        prompt: str,
        system: str,
        max_tokens: int,
        temperature: float,
        *,
        source: str,
        priority: int,
        measured_cloud_context_tokens: int = 0,
        semantic_query: str = "",
        semantic_context_fingerprint: str = "",
        internal: bool = False,
        use_cache: bool = True,
        format: Any = None,
        project_settings: Any | None = None,
        project_role: str = "",
        project_config_digest: str = "",
        project_namespace: str = "",
        repository_revision: str = "",
        trace_system_override: str | None = None,
        cancel_event: threading.Event | None = None,
        request_timeout_seconds: float | None = None,
        route: Mapping[str, Any] | None = None,
        allow_model_fallback: bool = True,
        adaptive_output: bool = False,
        raw: bool = False,
        stop: list[str] | None = None,
        resident_basalt_only: bool = False,
        validate_output_schema: bool = False,
    ) -> dict[str, Any]:
        if type(raw) is not bool or (stop is not None and (not isinstance(stop, list) or len(stop) > 16
                                    or any(type(value) is not str or not 1 <= len(value) <= 256 for value in stop))):
            raise ValueError("raw must be boolean and stop must contain at most 16 bounded strings")
        output_validator = None
        if validate_output_schema and (isinstance(format, dict) or format == "json") and not source.startswith("preprocess:") and source != "context-relevance":
            try:
                output_validator = _requested_output_validator(format if isinstance(format, dict) else {})
            except Exception:
                return {"success": False, "terminal": True, "retryable": False,
                        "operation_not_started": True, "request_not_sent": True,
                        "error_code": "invalid_output_schema", "error": "Requested JSON schema is invalid.",
                        "_cacheable": False}
        selected_relevance = explicit_relevance_model(self.config) if source == "context-relevance" else None
        basalt_ids = configured_basalt_model_ids(self.config) if source == "context-relevance" else frozenset()
        basalt_relevance = (source == "context-relevance" and isinstance(model, str)
                            and (model in basalt_ids or model.startswith("basalt:")))
        configured_basalt_relevance = (isinstance(selected_relevance, str) and selected_relevance in basalt_ids)
        warm_relevance = configured_basalt_relevance and model == selected_relevance
        if (configured_basalt_relevance or basalt_relevance) and not warm_relevance:
            return self.scheduler._resident_basalt_unstarted()
        relevance_deadline = current_resident_relevance_deadline() if warm_relevance else None
        if warm_relevance:
            if (not resident_basalt_only or not internal or allow_model_fallback or use_cache
                    or format != warm_relevance_response_schema() or raw or stop is not None or project_settings is not None
                    or relevance_deadline is None or cancel_event is None
                    or type(request_timeout_seconds) not in (int, float)
                    or not 0 < request_timeout_seconds <= 3):
                raise ValueError("Basalt context relevance requires an internal bounded resident-only request")
            if relevance_deadline.is_expired or cancel_event.is_set():
                return self.scheduler._resident_basalt_unstarted()
        elif resident_basalt_only and (source != "preprocess:file-card" or not internal or allow_model_fallback or use_cache):
            raise ValueError("resident-only generation is restricted to internal, uncached file cards")
        background_generation = source.startswith("preprocess:") or warm_relevance
        resident_context = self.scheduler.resident_basalt_context_hint(model) if resident_basalt_only else None
        if resident_basalt_only and (resident_context is None or (warm_relevance and
                (relevance_deadline.is_expired or cancel_event.is_set()))):
            return self.scheduler._resident_basalt_unstarted()
        raw_mode = raw
        parent_deadline = current_deadline()
        request_budget = current_execution_budget()
        execution_deadline = parent_deadline
        if parent_deadline is not None:
            parent_deadline.check("model generation")
        from .operational_mode import (
            OperationalModeSnapshot,
            load_operational_mode,
            operational_mode_gate_error,
            preprocessing_generation_gate_error,
        )

        admission_action = source.split(":", 1)[0].strip().replace("-", "_")
        known_actions = {
            "delegate", "preprocess", "reason", "review", "review_diff", "second_opinion",
            "compress", "route", "batch", "embed", "transcribe",
            "vision", "assist", "benchmark", "complete_code", "scaffold", "speculative_draft",
            "generate_tests", "solve", "eval_suite", "prompt_eval", "eval_drift",
        }
        if admission_action not in known_actions:
            admission_action = "delegate"
        state_dir = self.config.get("server", {}).get("state_dir")
        generation_action = "preprocess_generation" if source.startswith("preprocess:") else admission_action

        def generation_gate_error(mode, directory):
            if generation_action == "preprocess_generation":
                return preprocessing_generation_gate_error(directory, mode)
            return operational_mode_gate_error(mode, admission_action)

        if state_dir:
            try:
                mode = load_operational_mode(state_dir)
            except Exception:
                mode = None
            rejection = generation_gate_error(mode, state_dir)
            if rejection is not None:
                return rejection
        trace_system = system if trace_system_override is None else str(trace_system_override)
        model_was_omitted = model == ""
        from .request_budget import current_request_budget, remaining_request_seconds, reserve_request_call
        mode_pause_result: dict[str, Any] | None = None
        effective_route = ({"model": model, "model_override": True, "local_only": True} if warm_relevance
                           else dict(route) if isinstance(route, Mapping) else {})
        request_cancel_event = resolve_request_cancel_event(cancel_event)
        # Timeouts stop this invocation without cancelling its caller.
        cancel_event = (_LinkedCancelEvent(threading.Event(), request_cancel_event.is_set)
                        if request_cancel_event is not None else threading.Event())
        if project_settings is not None:
            model, project_payload = self.model_policy.apply_project_settings(
                model,
                {"model": model, "system": system},
                settings=project_settings,
                role=project_role,
                preserve_model=effective_route.get("model_override") is True,
            )
            system = str(project_payload.get("system", system))
        # An omitted route may use an existing configured role. Explicit model
        # selections and callers that prohibit fallback keep their exact route.
        if (model == "" and allow_model_fallback
                and not (isinstance(route, Mapping) and route.get("model_override") is True)):
            router = getattr(self, "router", None)
            if source == "context-relevance":
                model = selected_relevance or ""
            elif source.startswith("preprocess:"):
                preprocessing = self.config.get("preprocessing", {})
                model = ((preprocessing.get("model") if isinstance(preprocessing, Mapping) else None)
                         or "")
            elif router is not None:
                role_hint = project_role or (
                    "reasoning" if admission_action == "reason" else
                    "heavy_code" if admission_action in {"review", "review_diff", "second_opinion"} else
                    "fast_code"
                )
                # The router already falls back to primary when a role is unset.
                # Checking primary first would shadow an explicitly configured role.
                model = router.model_for_role(role_hint)
        if type(model) is not str or not model or model != model.strip() or "\x00" in model:
            from .model_retirement import is_retired_model_on_host
            configured_models = self.config.get("models", {})
            primary = configured_models.get("primary") if isinstance(configured_models, Mapping) else None
            if model_was_omitted and isinstance(primary, str) and is_retired_model_on_host(primary):
                return {"success": False, "error_code": "model_retired", "operation_not_started": True,
                        "request_not_sent": True, "terminal": True, "retryable": False}
            return {
                "success": False, "error": "no configured model is available for this route",
                "error_code": "model_unavailable", "status_code": 503,
                "operation_not_started": True, "terminal": True, "retryable": False,
            }
        if (not source.startswith("preprocess:") and effective_route.get("model_override") is not True
                and (model_was_omitted or isinstance(route, Mapping))):
            from .model_retirement import is_retired_model_on_host
            if is_retired_model_on_host(model):
                return {"success": False, "error_code": "model_retired", "operation_not_started": True,
                        "request_not_sent": True, "terminal": True, "retryable": False}
        from .basalt_profiles import experimental_mini, mini_plain_request_error, mini_plain_predispatch_rejection
        from .magnitude_transport import predispatch_rejection as magnitude_predispatch_rejection
        from .managed_routes import runtime_native_scope_rejection

        def native_scope_error(candidate: str) -> dict[str, Any] | None:
            return runtime_native_scope_rejection(self.config, getattr(self, "runtime", None), candidate)

        if scope_error := native_scope_error(model):
            return {**scope_error, "model": model, "requested_model": model, "_cacheable": False}

        def magnitude_generation_error(candidate: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
            return magnitude_predispatch_rejection(getattr(self, "runtime", None), candidate, "/api/generate",
                payload if payload is not None else {"model": candidate, "raw": raw_mode, "format": format})

        def generation_fallback_models(requested: str) -> list[str]:
            from .managed_routes import managed_cuda_admission
            native_cfg = self.config.get("llama_cpp", {})
            restricted_native = (managed_cuda_admission(native_cfg) and native_cfg.get("fallback_to_ollama") is False)
            if getattr(getattr(self, "runtime", None), "magnitude", None) is None and not restricted_native:
                return self._fallback_models(requested)
            # A known unsupported dialect is not an attempted fallback. Keep
            # the explicit mapping order and configured attempt limit, applied
            # to candidates that can actually express this request.
            return self._fallback_models(requested, candidate_allowed=lambda candidate:
                                         native_scope_error(candidate) is None and magnitude_generation_error(candidate) is None)

        if magnitude_error := magnitude_generation_error(model):
            return {**magnitude_error, "model": model, "requested_model": model, "_cacheable": False}
        # Reject a selected native text-only dialect before preparing/cache-keying
        # the request. Explicit model identity is never silently replaced.
        def mini_generation_error(candidate: str) -> str | None:
            if not experimental_mini(candidate):
                return None
            return mini_plain_request_error("/api/generate", {"raw": raw_mode, "format": format})

        explicit_model = effective_route.get("model_override") is True
        mini_initial_rejection = mini_generation_error(model)
        authorized_initial_fallbacks: tuple[str, ...] | None = None

        def mini_initial_fallback_candidates() -> tuple[str, ...]:
            nonlocal authorized_initial_fallbacks
            if (not experimental_mini(model) or explicit_model or not allow_model_fallback
                    or resident_basalt_only or adaptive_output or admission_action != "delegate"
                    or cancel_event.is_set()):
                return ()
            if authorized_initial_fallbacks is None:
                # The ordinary role graph is not permission to substitute a
                # native model. Require both the existing exact explicit
                # fallback mapping and a configured ordinary foreground route.
                resilience_cfg = self.config.get("resilience", {})
                mappings = resilience_cfg.get("model_fallbacks", {}) if isinstance(resilience_cfg, Mapping) else {}
                declared = mappings.get(model, []) if isinstance(mappings, Mapping) else []
                models_cfg = self.config.get("models", {})
                configured = {
                    value for key in ("primary", "fast_code", "heavy_code", "general", "reasoning", "opencode", "draft_code")
                    if isinstance(models_cfg, Mapping) and isinstance(value := models_cfg.get(key), str) and value
                }
                llama_cfg = self.config.get("llama_cpp", {})
                llama_routes = llama_cfg.get("models", {}) if isinstance(llama_cfg, Mapping) else {}
                if isinstance(llama_routes, Mapping):
                    configured.update(key for key in llama_routes if isinstance(key, str))
                from .basalt_routes import is_basalt_model_id
                reserved_routes = configured_basalt_model_ids(self.config)
                authorized_initial_fallbacks = tuple(
                    candidate for candidate in generation_fallback_models(model)
                    if candidate in configured and candidate in declared
                    and candidate not in reserved_routes and not is_basalt_model_id(candidate)
                ) if isinstance(declared, list) and declared else ()
            return authorized_initial_fallbacks

        if mini_initial_rejection is not None and not mini_initial_fallback_candidates():
            return mini_plain_predispatch_rejection(mini_initial_rejection)
        saving = self.config.get("token_saving", {})
        original_prompt, original_system = prompt, system

        def candidate_text(candidate_model: str) -> tuple[str, str]:
            if raw_mode or resident_basalt_only or source == "complete_code":
                return original_prompt, original_system
            from .caveman_instructions import caveman_flags, compact_local_prompt
            # Fine-tuned preprocessing keeps its existing global policy.
            if source.startswith("preprocess:"):
                input_enabled = saving.get("compress_local_input") is True
                output_enabled = saving.get("concise_local_output") is True
            else:
                input_enabled, output_enabled = caveman_flags(self.config, candidate_model)
            return compact_local_prompt(
                original_prompt, original_system,
                input_enabled=input_enabled,
                output_enabled=output_enabled and (format is None or not source.startswith("preprocess:")),
                structured=format is not None,
            )

        prompt, system = candidate_text(model)
        resilience = self.config.get("resilience", {})
        # Queue admission and the overall caller deadline are separate budgets.
        request_timeout = max(0.05, float(self.config.get("server", {}).get("request_timeout_seconds", 300)))
        queue_timeout = max(0.05, float(resilience.get("scheduler_wait_timeout_seconds", request_timeout)))
        if request_timeout_seconds is not None:
            if isinstance(request_timeout_seconds, bool):
                raise ValueError("request_timeout_seconds must be finite and positive")
            try:
                timeout_override = float(request_timeout_seconds)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("request_timeout_seconds must be finite and positive") from exc
            if not math.isfinite(timeout_override) or timeout_override <= 0:
                raise ValueError("request_timeout_seconds must be finite and positive")
            request_timeout = min(request_timeout, timeout_override)
        request_budget_remaining = remaining_request_seconds()
        if request_budget_remaining is not None:
            if request_budget_remaining <= 0:
                return {
                    "success": False, "error": "async request completion reserve exhausted",
                    "error_code": "deadline_completion_reserve_exhausted",
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False,
                }
            request_timeout = min(request_timeout, request_budget_remaining)
        request_deadline = time.monotonic() + request_timeout
        if parent_deadline is not None:
            request_deadline = min(request_deadline, parent_deadline.deadline)
        max_tokens = min(int(max_tokens), int(saving.get("max_local_output_tokens", 32768)))
        if max_tokens < 1:
            return {"success": False, "complete": False, "error_code": "invalid_output_budget",
                    "error": "The output budget must be positive.",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        if request_budget is not None:
            remaining_output = int(request_budget.limits["max_output_tokens"]) - int(request_budget.snapshot()["usage"]["output_tokens"])
            max_tokens = min(max_tokens, remaining_output)
            if max_tokens < 1:
                return BudgetExceededError("max_output_tokens", request_budget).result()
        role = source.rsplit(":", 1)[-1].lower()
        if source == "second-opinion":
            role = "second-opinion"
        route_strategy = effective_route.get("task_strategy")
        task_strategy = self.model_policy.resolve_task_strategy(
            model, role=role,
            task_strategy=route_strategy if route_strategy in ("fast", "smart", "generic", "vision", "background", "opencode") else None,
            complexity=effective_route.get("complexity", ""),
            background=background_generation,
        )

        mini_route = None
        mini_route_observed = False

        def automatic_mini_error(candidate: str) -> str | None:
            nonlocal mini_route, mini_route_observed
            if not experimental_mini(candidate):
                return None
            if candidate == model and explicit_model:
                return None
            if not mini_route_observed:
                from .basalt_routes import configured_basalt_routes
                mini_route = configured_basalt_routes(self.config).get(candidate)
                mini_route_observed = True
            if not mini_route:
                return "Experimental MiniCPM requires a configured native text route"
            # Keep the operator's exact advisory destination independent of
            # task strategy. An automatic substitution or fallback cannot
            # inherit another route's advisory ownership or a direct opt-in.
            owned_advisory = (candidate == model and effective_route.get("model") == candidate
                              and advisory_text_generation(source, effective_route)
                              and not any(effective_route.get(key) for key in (
                                  "fast_plain_text_model", "resident_optimization", "laya_model_route",
                                  "advisory_execution_role", "original_model",
                              )))
            if owned_advisory:
                return None
            if (background_generation or task_strategy != "fast"
                    or effective_route.get("complexity") != "fast"
                    or mini_route.get("context_tokens") not in (32768, 65536)):
                return "Automatic experimental MiniCPM requires a qualified Fast plain-text route at 32K or 64K"
            return None

        def mini_fast_think_off(candidate: str) -> bool:
            return experimental_mini(candidate) and not (candidate == model and explicit_model)

        if mini_initial_rejection is None:
            mini_initial_rejection = automatic_mini_error(model)
        if mini_initial_rejection is not None and not mini_initial_fallback_candidates():
            return mini_plain_predispatch_rejection(mini_initial_rejection)

        balancer = getattr(self, "vram_balancer", None)
        resource_status = balancer.status() if balancer is not None else {}
        if (
            balancer is not None
            and resource_status.get("telemetry_error") == "sample_pending"
            and advisory_text_generation(source, effective_route)
        ):
            # Coalesce with the running probe before scheduler admission can
            # reject the first foreground request. Never use stale capacity.
            wait = min(1.5, max(0.0, request_deadline - time.monotonic()))
            if wait > 0 and not cancel_event.is_set():
                resource_status = balancer.status(force=True, max_wait_seconds=wait)
        vram_free = (
            resource_status.get("vram_available_mb")
            if resource_status.get("available", "vram_available_mb" in resource_status)
            else None
        )
        context_budget_factor = 0.5 if resource_status.get("battery_saver") is True else 1.0

        # Qualify the exact candidate once per foreground generation. This is
        # placement/receipt evidence, not residency or scheduler permission.
        # Never pass another route's evidence to a fallback model.
        ordinary_native_limits: dict[str, int | None] = {}
        native_candidates = (configured_basalt_model_ids(self.config)
                             if not background_generation and source != "context-relevance"
                             and admission_action not in {"benchmark", "eval_suite", "prompt_eval", "eval_drift"}
                             and not resident_basalt_only and not raw_mode
                             and task_strategy in {"fast", "smart", "generic", "opencode"}
                             else frozenset())
        def ordinary_native_limit(candidate: str) -> int | None:
            if candidate not in native_candidates:
                return None
            if candidate not in ordinary_native_limits:
                from .basalt_profiles import experimental_mini
                runtime = getattr(self, "runtime", None)
                device = resource_device_for_model(runtime, candidate)
                ordinary_native_limits[candidate] = (
                    explicit_basalt_context_limit(runtime, candidate, None)
                    if not experimental_mini(candidate) and device not in {"cpu", "none"}
                    and not cancel_event.is_set() and time.monotonic() < request_deadline
                    else None)
            return ordinary_native_limits[candidate]

        def ordinary_context_options(candidate: str) -> dict[str, Any]:
            limit = ordinary_native_limit(candidate)
            # Ordinary generation must still reserve its complete requested
            # output. Only the existing exact proxy path has native fit-output
            # semantics.
            return ({"explicit_native_context_limit": limit, "native_output_fit_allowed": False}
                    if limit is not None else {})

        def inherited_native_saving(candidate: str) -> bool:
            explicit = self.config.get("_explicit_token_saving_limits")
            return (ordinary_native_limit(candidate) is not None
                    and isinstance(explicit, (list, tuple)) and all(type(key) is str for key in explicit)
                    and "max_local_input_tokens" not in explicit)

        def candidate_prompt_limit(candidate: str, profile: Any, fixed_tokens: int) -> int:
            # One total-input ceiling includes the system/schema on all three
            # candidate checks. Only proven inherited saving caps may be widened.
            total_limit = profile.prompt_budget_tokens
            if not inherited_native_saving(candidate):
                total_limit = min(total_limit, int(saving.get("max_local_input_tokens", 56000)))
            return total_limit - fixed_tokens

        minimum_request_prompt_tokens = 64
        fixed_input_tokens = estimate_tokens(system)
        if format is not None:
            fixed_input_tokens += estimate_tokens(json_dumps(format, ensure_ascii=False))
        if adaptive_output:
            # Size an implicit output against the actual device/context
            # envelope. Explicit caller budgets remain unchanged.
            adaptive_prompt_tokens = estimate_tokens(prompt)
            hint = self.model_policy.profile(
                model, role=role, task_strategy=task_strategy,
                input_tokens=adaptive_prompt_tokens + fixed_input_tokens,
                output_tokens=256, vram_free_mb=vram_free, context_budget_factor=context_budget_factor,
                resource_device=resource_device_for_model(getattr(self, "runtime", None), model),
                **ordinary_context_options(model),
            )
            available = max(0, hint.prompt_budget_tokens + 256 - fixed_input_tokens)
            # Leave the same minimum prompt allowance enforced by candidate
            # preparation and admission, even for a shorter actual prompt.
            # Otherwise a generous implicit output consumes that allowance and
            # a fitting short task is rejected before dispatch.
            prompt_share = min(max(minimum_request_prompt_tokens, adaptive_prompt_tokens),
                               max(0, available - 256))
            max_tokens = min(max_tokens, max(256, available - prompt_share))
        def prepare_candidate(candidate: str, resource_options: Mapping[str, Any] | None = None) -> tuple[Any, dict[str, Any], Any]:
            candidate_prompt, candidate_system = candidate_text(candidate)
            candidate_fixed_tokens = (
                fixed_input_tokens if candidate_system == system
                else fixed_input_tokens + estimate_tokens(candidate_system) - estimate_tokens(system)
            )
            candidate_prompt_tokens = (
                adaptive_prompt_tokens
                if adaptive_output and candidate_prompt == prompt
                else estimate_tokens(candidate_prompt)
            )
            hint = self.model_policy.profile(
                candidate, role=role, task_strategy=task_strategy,
                input_tokens=candidate_prompt_tokens + candidate_fixed_tokens,
                output_tokens=max_tokens, background=background_generation, vram_free_mb=vram_free,
                context_budget_factor=context_budget_factor,
                resource_device=resource_device_for_model(getattr(self, "runtime", None), candidate),
                fixed_resident_context_tokens=resident_context,
                **ordinary_context_options(candidate),
            )
            candidate_limit = candidate_prompt_limit(candidate, hint, candidate_fixed_tokens)
            if candidate_limit < minimum_request_prompt_tokens:
                raise ValueError("context cannot fit the system prompt, output schema and request prompt")
            candidate_prepared = fit_text(candidate_prompt, candidate_limit)
            candidate_payload, candidate_profile = self.model_policy.apply_payload(
                candidate, {"model": candidate, "prompt": candidate_prepared.text, "system": candidate_system,
                            "stream": False, "keep_alive": self.config.get("ollama", {}).get("keep_alive", "-1"),
                            **({"raw": True} if raw_mode else {}),
                            **({"think": False} if raw_mode or background_generation or mini_fast_think_off(candidate) else {}),
                            "options": {"num_predict": max_tokens, "temperature": float(temperature),
                                        **dict(resource_options or {}),
                                        **({"stop": list(stop)} if stop is not None else {})}},
                role=role, task_strategy=task_strategy,
                input_tokens=candidate_prepared.estimated_tokens + candidate_fixed_tokens,
                output_tokens=max_tokens, background=background_generation,
                preserve_explicit_think=raw_mode or background_generation or mini_fast_think_off(candidate), vram_free_mb=vram_free,
                context_budget_factor=context_budget_factor,
                resource_device=resource_device_for_model(getattr(self, "runtime", None), candidate),
                fixed_resident_context_tokens=resident_context,
                **ordinary_context_options(candidate),
            )
            if candidate_prepared.estimated_tokens + candidate_fixed_tokens > candidate_profile.prompt_budget_tokens:
                raise ValueError("selected context cannot fit the prepared prompt and system input")
            if format is not None:
                candidate_payload["format"] = format
            return candidate_prepared, candidate_payload, candidate_profile

        preflight_fallback_candidate = None
        initial_failure = (mini_plain_predispatch_rejection(mini_initial_rejection)
                           if mini_initial_rejection is not None else None)
        if initial_failure is None:
            try:
                with resident_relevance_stage("candidate_prepare"):
                    prepared, base_payload, execution_profile = prepare_candidate(model)
            except ValueError as error:
                initial_failure = {"success": False, "error_code": "context_budget_exceeded", "error": str(error),
                                   "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}
            else:
                if prepared.truncated:
                    initial_failure = {"success": False, "error_code": "context_budget_exceeded",
                                       "error": "The complete input does not fit the active context; narrow the evidence.",
                                       "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}
        if initial_failure is None:
            initial_failure = magnitude_generation_error(model, base_payload)
        if initial_failure is not None:
            for candidate in mini_initial_fallback_candidates():
                if cancel_event.is_set() or time.monotonic() >= request_deadline:
                    break
                try:
                    candidate_prepared, candidate_payload, candidate_profile = prepare_candidate(candidate)
                except ValueError:
                    continue
                if candidate_prepared.truncated or magnitude_generation_error(candidate, candidate_payload) is not None:
                    continue
                preflight_fallback_candidate = candidate
                prepared, base_payload, execution_profile = candidate_prepared, candidate_payload, candidate_profile
                break
            if preflight_fallback_candidate is None:
                return initial_failure
            # This is one known-not-started substitution, not an execution
            # retry. Keep the requested Mini identity and never cache a
            # fallback answer under either model for this logical request.
            use_cache = False
            if request_budget is not None:
                # A known exhausted ordinary request budget cannot justify
                # loading the selected alternative. This is a read-only
                # rejection; the real reservation is still atomic at dispatch.
                budget_view = request_budget.snapshot()
                limits, usage = budget_view["limits"], budget_view["usage"]
                input_count = model_input_tokens(base_payload)
                budget_error = (
                    "cancelled" if budget_view["cancelled"] else
                    "deadline:predispatch fallback" if budget_view["remaining_seconds"] <= 0 else
                    "input_tokens_per_call" if input_count > limits["max_input_tokens_per_call"] else None
                )
                if budget_error is None:
                    increments = {
                        "model_calls": 1, "input_tokens": input_count, "output_tokens": max_tokens,
                        "model_switches": int(bool(budget_view["last_model"])
                                              and budget_view["last_model"] != preflight_fallback_candidate),
                    }
                    budget_error = next((name for name, count in increments.items()
                                         if usage[name] + count > limits[f"max_{name}"]), None)
                if budget_error is not None:
                    return BudgetExceededError(budget_error, request_budget).result()
        native_limit = ordinary_native_limit(model)
        if native_limit is not None and request_budget is not None:
            try:
                request_budget.check_ordinary_native_input(model_input_tokens(base_payload), native_limit)
            except BudgetExceededError as error:
                return error.result()
        options = dict(base_payload.get("options", {}))
        raw_semantic_query = semantic_query
        if not semantic_query and prompt:
            clean_first = re.sub(r"^(TASK|QUESTION|INSTRUCTION|PROMPT|Problem|PROBLEM):\s*", "", prompt.strip(), flags=re.I)
            first_line = clean_first.split("\n\n", 1)[0].splitlines()[0] if clean_first else ""
            if len(first_line.strip()) >= 8:
                raw_semantic_query = first_line.strip()
                semantic_query = normalize_query(first_line.strip())
        elif semantic_query:
            semantic_query = normalize_query(semantic_query)

        # The provider format determines payload integrity independently of
        # model routing and optional schema validation.
        output_role = "json" if isinstance(format, dict) or format == "json" else role
        execution_scope = {
            **execution_profile.cache_scope(), "stream_completion_contract": 3, "raw": raw_mode,
            # Older entries can contain stale or approximate answers promoted
            # to fresh generations. Separate them without deleting any data.
            "generation_origin_contract": 1,
            **({"json_output_contract": 1} if output_role == "json" and not raw_mode else {}),
            **({"raw_prompt_identity": stable_hash({"prompt": prompt, "system": system, "stop": stop}),
                "raw_transport_contract": 2} if raw_mode and use_cache else {}),
            "model_substitution_contract": MODEL_SUBSTITUTION_CONTRACT_VERSION,
            **({"caveman_by_model": stable_hash(saving["caveman_by_model"])} if use_cache and isinstance(saving.get("caveman_by_model"), dict) and saving["caveman_by_model"] else {}),
            "independent_assessment": source.replace("-", "_").split(":", 1)[0] == "second_opinion" or source.endswith(":critic"),
        }
        # Explicitly uncached requests (notably conversation turns) never consume
        # exact, semantic, or stale cache identities. Do not serialize their full
        # prompt/context just to discard the resulting keys.
        norm_context_fp = stable_hash(normalize_context_for_hash(semantic_context_fingerprint)) if use_cache and semantic_context_fingerprint else "no-context"
        cache_key = "" if not use_cache or preflight_fallback_candidate is not None else generation_cache_key(
            model=model,
            prompt=prepared.text,
            system=system,
            options=options,
            think=base_payload.get("think"),
            execution=execution_scope,
            format=base_payload.get("format"),
            repository_revision=repository_revision,
            project_config_digest=project_config_digest,
            project_namespace=project_namespace,
        )
        # Bind every part of the prompt outside the query to the cache scope.
        # Ambiguous occurrences cannot safely be replaced by a semantic query.
        prompt_context = None
        if (use_cache and preflight_fallback_candidate is None and isinstance(raw_semantic_query, str)
                and raw_semantic_query and prompt.count(raw_semantic_query) == 1):
            before, after = prompt.split(raw_semantic_query, 1)
            prompt_context = stable_hash({"before": before, "after": after})
        semantic_scope_data = {
            "model": model, "system": system, "options": options, "think": base_payload.get("think"), "execution": execution_scope,
            "format": base_payload.get("format"), "prompt_context": prompt_context,
            "context": norm_context_fp, "source": source.split(":", 1)[0], "app_version": __version__,
            "repository_revision": repository_revision,
        }
        if project_config_digest or project_namespace:
            semantic_scope_data.update({
                "project_config_digest": project_config_digest,
                "project_namespace": project_namespace,
            })
        semantic_scope = "" if not use_cache or preflight_fallback_candidate is not None else stable_hash(semantic_scope_data)
        is_code_bound = (
            admission_action in {
                "review", "review_diff", "solve", "complete_code", "generate_tests", "scaffold",
            }
            or source.startswith("code_")
            or source.startswith("repo:")
            or bool(project_namespace)
            or bool(semantic_context_fingerprint)
        )
        scoped_semantic_context = bool(semantic_context_fingerprint) or bool(repository_revision)
        # Compression prompts share a short semantic query (often just "compress")
        # while the source text varies per request. Reusing semantic results here
        # can return a summary of a different document, so only the exact prompt
        # cache is safe for compression.
        allow_semantic_cache = (
            use_cache
            and request_cancel_event is None
            and not raw_mode
            and admission_action not in {"compress", "assist", "second_opinion"}
            and not execution_scope["independent_assessment"]
            and prompt_context is not None
            and (not is_code_bound or scoped_semantic_context)
        )
        started = time.perf_counter()
        cache_layer = "miss"
        semantic_score = 0.0
        semantic_miss_reason = ""
        requested_model = model
        shared_work = None
        sharing_active = False

        def completed_repetition(response: dict[str, Any]) -> bool:
            return bool(
                response.get("_lah_repetition_loop_detected") is True
                and _backend_completion_metadata(response)
                and response.get("terminal") is not False
                and not any(response.get(key) for key in ("in_progress", "outcome_unknown", "cleanup_unconfirmed"))
            )

        def unresolved_result(response: Any, candidate_model: str | None = None) -> dict[str, Any] | None:
            if not isinstance(response, dict):
                return None
            repetition_loop = response.get("_lah_repetition_loop_detected") is True
            repetition_completed = completed_repetition(response) or bool(
                response.get("_lah_repetition_loop_detected") is True
                and response.get("_lah_backend_completed") is True
                and response.get("_lah_partial_response") is False
                and response.get("retryable") is True
                and not any(response.get(key) for key in ("in_progress", "outcome_unknown", "cleanup_unconfirmed"))
            )
            if not (response.get("in_progress") or response.get("outcome_unknown")
                    or response.get("cleanup_unconfirmed") or (
                        (response.get("_lah_partial_response") or repetition_loop) and not repetition_completed
                    )):
                return None
            # A subscriber ending its wait does not establish worker completion.
            # Preserve the backend/scheduler recovery handle through every layer.
            failure = {
                **response, "success": False, "incomplete": True,
                "error": response.get("error") or "model response was interrupted",
                "model": candidate_model or response.get("model") or requested_model,
                "terminal": not response.get("in_progress") and response.get("terminal") is not False,
                "retryable": False, "_cacheable": False,
            }
            if repetition_loop and not repetition_completed:
                failure["outcome_unknown"] = True
            return failure

        observed_attempts = []

        def compute_inner(*, skip_primary: bool = False, initial_error: str = "") -> dict[str, Any]:
            nonlocal semantic_score, semantic_miss_reason
            if allow_semantic_cache and semantic_query:
                detailed_get = getattr(self.semantic_cache, "get_with_reason", None)
                if callable(detailed_get):
                    detailed = detailed_get(semantic_scope, semantic_query)
                    if isinstance(detailed, tuple) and len(detailed) == 3:
                        semantic, semantic_score, semantic_miss_reason = detailed
                    else:
                        semantic, semantic_score = self.semantic_cache.get(semantic_scope, semantic_query)
                        semantic_miss_reason = "reason_unavailable"
                else:
                    semantic, semantic_score = self.semantic_cache.get(semantic_scope, semantic_query)
                    semantic_miss_reason = "reason_unavailable"
                pending_semantic = unresolved_result(semantic)
                if pending_semantic is not None:
                    return pending_semantic
                if _completed_generation_cache_result(semantic):
                    reused = copy.deepcopy(semantic)
                    reused["_lah_cache_origin"] = "semantic"
                    reused["_lah_semantic_similarity"] = semantic_score
                    reused["_cacheable"] = False
                    return unresolved_result(reused) or reused
                if isinstance(semantic, dict):
                    semantic_miss_reason = "incomplete_cached_result"
            elif semantic_query:
                semantic_miss_reason = "cache_disabled" if not use_cache else "context_ineligible"

            availability = getattr(self.runtime, "is_online", None)
            # Managed backends may be offline until scheduler preparation starts them.
            # Leave startup and its resource fences to that owner.
            if callable(availability) and not callable(getattr(self.runtime, "ensure_running", None)):
                try:
                    backend_online = bool(availability())
                except Exception:
                    backend_online = True
                if not backend_online:
                    return {
                        "success": False,
                        "unsupported": True,
                        "degraded": True,
                        "terminal": False,
                        "retryable": True,
                        "error_code": "local_backend_unavailable",
                        "error": "No local model backend is currently available; retry after the backend is online.",
                        "model": requested_model,
                    }

            # Only configured fallback roles are considered. Model-name
            # capability guesses do not qualify or disqualify an actual call.
            if preflight_fallback_candidate is not None:
                if cancel_event.is_set():
                    return {"success": False, "cancelled": True, "operation_not_started": True,
                            "request_not_sent": True, "outcome_unknown": False, "terminal": True, "retryable": False}
                # Exactly one ordinary model may be dispatched after the
                # original experimental candidate was refused without a call.
                candidates = [requested_model, preflight_fallback_candidate]
            else:
                candidates = [requested_model]
                if allow_model_fallback and not sharing_active and not explicit_model:
                    candidates.extend(generation_fallback_models(requested_model))
            errors: list[str] = [initial_error] if initial_error else []
            attempt_failures: list[dict[str, Any]] = []
            circuit_open_error = False
            timeout_error = False
            preempted_error = False
            cancel_requested = False
            scheduler_state = ""
            work_budget_exhausted = False
            context_rejected = False
            from .work_contracts import reserve_work_model_candidate_attempt

            def record_attempt_failures(*, recovered: bool) -> None:
                for failed in attempt_failures:
                    _record_generation_telemetry(self.telemetry, "record_error",
                        "ollama", f"{source}:model_attempt", failed["error"],
                        error_type_override=failed["error_type"],
                        error_code_override=failed["error_code"],
                        admission_reason=(failed.get("admission") or {}).get("reason", ""),
                        retryable=failed["retryable"], recovered=recovered,
                    )
            result: dict[str, Any] = {}
            for index, candidate in enumerate(candidates):
                if preflight_fallback_candidate is not None and cancel_event.is_set():
                    return {"success": False, "cancelled": True, "operation_not_started": True,
                            "request_not_sent": True, "outcome_unknown": False, "terminal": True, "retryable": False}
                if (skip_primary or preflight_fallback_candidate is not None) and index == 0:
                    continue
                if time.monotonic() >= request_deadline:
                    timeout_error = True
                    errors.append("model request deadline exceeded before next attempt")
                    break
                if magnitude_error := magnitude_generation_error(candidate):
                    if index == 0:
                        return {**magnitude_error, "model": candidate, "requested_model": requested_model, "_cacheable": False}
                    errors.append(f"{candidate}: {magnitude_error['error']}")
                    continue
                if index > 0 and experimental_mini(candidate):
                    mini_error = mini_generation_error(candidate)
                    # An explicitly mapped fallback is not permission to use an
                    # experimental text-only model for an unqualified complex,
                    # raw or structured request. No attempt/slot/cache is spent.
                    if mini_error is not None or automatic_mini_error(candidate) is not None:
                        errors.append(f"{candidate}: experimental MiniCPM fallback not qualified for this request")
                        continue
                candidate_role = (
                    str(effective_route.get("resident_execution_role") or role)
                    if candidate == str(effective_route.get("model") or "") else role
                )
                attempt_prompt, attempt_system = candidate_text(candidate)
                attempt_fixed_tokens = fixed_input_tokens + estimate_tokens(attempt_system) - estimate_tokens(system)
                candidate_hint = self.model_policy.profile(
                    candidate, role=candidate_role, task_strategy=task_strategy,
                    input_tokens=estimate_tokens(attempt_prompt) + attempt_fixed_tokens,
                    output_tokens=max_tokens, background=background_generation,
                    vram_free_mb=vram_free, context_budget_factor=context_budget_factor,
                    resource_device=resource_device_for_model(getattr(self, "runtime", None), candidate),
                    fixed_resident_context_tokens=resident_context,
                    **ordinary_context_options(candidate),
                )
                candidate_prompt_budget = candidate_prompt_limit(candidate, candidate_hint, attempt_fixed_tokens)
                if candidate_prompt_budget < minimum_request_prompt_tokens or estimate_tokens(attempt_prompt) > candidate_prompt_budget:
                    # A different configured fallback may fit. No backend attempt,
                    # circuit probe or model-call slot has been consumed here.
                    context_rejected = True
                    errors.append(f"{candidate}: complete input exceeds context budget")
                    continue
                breaker_key = f"model:{candidate}"
                breaker_admission = self.breakers.allow(breaker_key)
                if not breaker_admission:
                    circuit_open_error = True
                    errors.append(f"{candidate}: circuit open")
                    _record_generation_telemetry(self.telemetry, "record_stage", action=source, stage="model_attempt", model=candidate, success=False, degraded=True, error_type="circuit_open")
                    continue
                probe_generation = breaker_admission.probe_generation
                work_attempt_admitted = reserve_work_model_candidate_attempt()
                if work_attempt_admitted is False:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    work_budget_exhausted = True
                    errors.append(f"{candidate}: work model-call budget exhausted")
                    break

                candidate_state: dict[str, Any] = {}

                def run(candidate_model: str = candidate, candidate_state: dict[str, Any] = candidate_state) -> dict[str, Any]:
                    nonlocal mode_pause_result
                    def cancelled_result() -> dict[str, Any]:
                        return {
                            "success": False, "cancelled": True, "preempted": True,
                            "reason": "cancelled",
                            "error": "conversation generation cancelled for resource release",
                            "model": candidate_model, "terminal": True, "retryable": False,
                            "_cacheable": False,
                        }
                    if cancel_event is not None and cancel_event.is_set():
                        return cancelled_result()
                    # A smart->fast resilience fallback may have a smaller context window
                    # than the originally requested model. Re-fit locally instead of
                    # relying on implicit server truncation or turning an outage into OOM.
                    candidate_prompt_budget = candidate_prompt_limit(candidate_model, candidate_hint, attempt_fixed_tokens)
                    if candidate_prompt_budget < minimum_request_prompt_tokens:
                        return {
                            "success": False, "model": candidate_model,
                            "error": "context cannot fit the system prompt, output schema and request prompt",
                            "error_code": "context_budget_exceeded", "terminal": True, "retryable": False,
                            "operation_not_started": True, "request_not_sent": True,
                        }
                    candidate_prepared = fit_text(attempt_prompt, candidate_prompt_budget)
                    if candidate_prepared.truncated:
                        return {"success": False, "complete": False, "error_code": "context_budget_exceeded",
                                "error": "The complete evidence does not fit the candidate context.",
                                "terminal": True, "retryable": False, "operation_not_started": True, "request_not_sent": True}
                    budget_call = reserve_request_call(
                        candidate_prepared.estimated_tokens + attempt_fixed_tokens,
                        max_tokens,
                    )
                    if budget_call.get("accepted") is not True:
                        return {
                            "success": False,
                            "error": "async request provider-call budget exhausted",
                            "error_code": str(budget_call.get("reason") or "provider_call_budget_exhausted"),
                            "request_not_sent": True, "operation_not_started": True,
                            "terminal": True, "retryable": False,
                        }
                    payload, candidate_profile = self.model_policy.apply_payload(
                        candidate_model,
                        {"model": candidate_model, "prompt": candidate_prepared.text, "system": attempt_system, "stream": False,
                         "keep_alive": self.config.get("ollama", {}).get("keep_alive", "-1"),
                         **({"raw": True} if raw_mode else {}),
                         **({"think": False} if raw_mode or background_generation or mini_fast_think_off(candidate_model) else {}),
                         "options": {"num_predict": max_tokens, "temperature": float(temperature),
                                     **({key: value for key, value in base_payload.get("options", {}).items()
                                         if key in {"num_gpu", "num_thread", "native_backend_settings_hash"}}
                                        if candidate_model == requested_model else {}),
                                     **({"stop": list(stop)} if stop is not None else {})}},
                        role=candidate_role, task_strategy=task_strategy,
                        input_tokens=candidate_prepared.estimated_tokens + attempt_fixed_tokens,
                        output_tokens=max_tokens,
                        background=background_generation, preserve_explicit_think=raw_mode or background_generation or mini_fast_think_off(candidate_model),
                        vram_free_mb=vram_free,
                        context_budget_factor=context_budget_factor,
                        resource_device=resource_device_for_model(getattr(self, "runtime", None), candidate_model),
                        fixed_resident_context_tokens=resident_context,
                        **ordinary_context_options(candidate_model),
                    )
                    if format is not None:
                        payload["format"] = format
                    cpu_resource = candidate_state.get("cpu_resource")
                    if cpu_resource is not None:
                        payload = cpu_resource["payload"]
                    trace_observer = observer()
                    trace_payload = dict(payload)
                    if project_settings is not None or trace_system_override is not None:
                        trace_payload["system"] = trace_system

                    reports_http_attempts = getattr(
                        self.runtime, "_supports_http_attempt_telemetry", False,
                    ) is True
                    single_direct_handoff = getattr(
                        self.runtime, "_single_direct_inference_handoff", False,
                    ) is True

                    def record_http_attempt(started_at: float, success: bool, error_type: str) -> None:
                        if error_type == "http_redirect":
                            return
                        observed_attempts.append(started_at)
                        _record_generation_telemetry(
                            self.telemetry, "record_stage", action=source, model=candidate_model,
                            stage="inference_attempt", created_at=started_at, success=success, error_type=error_type,
                        )

                    def invoke_backend(call: Any, *, record_handoff: bool = False) -> dict[str, Any]:
                        if warm_relevance and (relevance_deadline.is_expired or cancel_event.is_set()):
                            return {"success": False, "error_code": "model_request_timeout", "timed_out": True,
                                    "operation_not_started": True, "request_not_sent": True,
                                    "terminal": True, "retryable": False}
                        attempt_started_at = time.time() if record_handoff else None
                        try:
                            response = call()
                        except (TimeoutError, ConnectionError, OSError) as exc:
                            if attempt_started_at is not None:
                                record_http_attempt(attempt_started_at, False, "backend_attempt_failed")
                            if isinstance(exc, ConnectionRefusedError) or getattr(exc, "request_not_sent", False) is True:
                                return {"success": False, "error": "Local backend was not reached.",
                                        "request_not_sent": True, "terminal": False, "retryable": True}
                            return {"success": False, "error": "Local inference outcome is unknown.",
                                    "error_code": "backend_outcome_unknown", "outcome_unknown": True,
                                    "cleanup_unconfirmed": True, "terminal": False, "retryable": False}
                        except Exception as exc:
                            if attempt_started_at is not None:
                                record_http_attempt(attempt_started_at, False, "backend_attempt_failed")
                            if getattr(exc, "request_not_sent", False) is True:
                                return {"success": False, "error": "Local inference was not sent.",
                                        "request_not_sent": True, "terminal": False, "retryable": True}
                            # Once the provider call began, an arbitrary exception
                            # cannot prove that inference stopped or never started.
                            return {"success": False, "error": "Local inference outcome is unknown.",
                                    "error_code": "backend_outcome_unknown", "outcome_unknown": True,
                                    "cleanup_unconfirmed": True, "terminal": False, "retryable": False}
                        if attempt_started_at is not None:
                            success = (
                                isinstance(response, dict)
                                and bool(response.get("success", "error" not in response))
                                and response.get("done_reason") != "length"
                            )
                            record_http_attempt(
                                attempt_started_at, success,
                                "" if success else (
                                    "model_output_truncated"
                                    if isinstance(response, dict) and response.get("done_reason") == "length"
                                    else "backend_attempt_failed"
                                ),
                            )
                        return response

                    def request_candidate_backend() -> dict[str, Any]:
                        if time.monotonic() >= request_deadline:
                            return {
                                "success": False, "error": "model request deadline exceeded before backend handoff",
                                "error_code": "model_request_timeout", "timed_out": True,
                                "request_not_sent": True, "operation_not_started": True,
                                "terminal": True, "retryable": False,
                            }
                        strategy_kwargs = (
                            {"task_strategy": task_strategy}
                            if (getattr(self.runtime, "supports_task_strategy_routing", False) is True or getattr(self.runtime, "supports_task_strategy_requests", False) is True)
                            else {}
                        )
                        stream = getattr(self.runtime, "request_stream", None)
                        if callable(stream):
                            if trace_observer is not None:
                                trace_observer.model_request(trace_payload)
                            stream_kwargs = {
                                "on_thinking": getattr(trace_observer, "thinking_delta", None) if trace_observer is not None else None,
                                "timeout": max(0.0, request_deadline - time.monotonic()),
                                "deadline": request_deadline,
                                "should_stop": cancel_event.is_set,
                            }
                            if reports_http_attempts:
                                stream_kwargs["on_request_attempt"] = record_http_attempt
                            stream_kwargs.update(strategy_kwargs)
                            return invoke_backend(lambda: stream(
                                "/api/generate", payload,
                                trace_observer.output_delta if trace_observer is not None else (lambda _chunk: None),
                                **stream_kwargs,
                            ), record_handoff=single_direct_handoff and not reports_http_attempts)
                        interruptible = getattr(self.runtime, "request_interruptible", None)
                        if cancel_event is not None and callable(interruptible):
                            if trace_observer is not None:
                                trace_observer.model_request(trace_payload)
                            attempt_kwargs = {"on_request_attempt": record_http_attempt} if reports_http_attempts else {}
                            result = invoke_backend(lambda: interruptible(
                                "/api/generate", payload, should_stop=cancel_event.is_set,
                                timeout=max(0.0, request_deadline - time.monotonic()),
                                deadline=request_deadline, **attempt_kwargs, **strategy_kwargs,
                            ), record_handoff=single_direct_handoff and not reports_http_attempts)
                            if trace_observer is not None and isinstance(result, dict) and result.get("response"):
                                trace_observer.output_delta(str(result["response"]))
                            return result
                        if trace_observer is not None:
                            trace_observer.model_request(trace_payload)
                            result = invoke_backend(lambda: self.runtime.request(
                                "/api/generate", payload,
                                timeout=max(0.001, request_deadline - time.monotonic()),
                                deadline=request_deadline, should_stop=cancel_event.is_set,
                                **({"on_request_attempt": record_http_attempt} if reports_http_attempts else {}),
                                **strategy_kwargs,
                            ), record_handoff=single_direct_handoff and not reports_http_attempts)
                            if isinstance(result, dict) and result.get("response"):
                                trace_observer.output_delta(str(result["response"]))
                            return result
                        return invoke_backend(lambda: self.runtime.request(
                            "/api/generate", payload,
                            **({"on_request_attempt": record_http_attempt} if reports_http_attempts else {}),
                            **({"timeout": max(0.001, request_deadline - time.monotonic()),
                                "deadline": request_deadline} if parent_deadline is not None else {}),
                            **strategy_kwargs,
                        ), record_handoff=single_direct_handoff and not reports_http_attempts)

                    def request_candidate() -> dict[str, Any]:
                        active_budget = current_execution_budget()
                        ticket = None
                        if active_budget is not None:
                            try:
                                ticket = active_budget.reserve(
                                    candidate_model, model_input_tokens(payload),
                                    max_tokens, retry=index > 0 and preflight_fallback_candidate is None,
                                    shared_work_id=shared_work.work_id if shared_work is not None else "",
                                    **({"_qualified_ordinary_native_context": limit}
                                       if cpu_resource is None and (limit := ordinary_native_limit(candidate_model)) is not None else {}),
                                )
                            except BudgetExceededError as error:
                                return error.result()
                        physical_route = (effective_route if explicit_model else
                                          {**effective_route, "advisory_model": candidate_model})
                        with generation_boundary(self.config, source, physical_route):
                            response = request_candidate_backend()
                        if not isinstance(response, dict):
                            # The handoff occurred but no provider completion was
                            # reported. Do not retry or release ownership as if it did.
                            response = {"success": False, "error": "local model returned a non-object response",
                                        "error_code": "invalid_provider_response", "outcome_unknown": True,
                                        "cleanup_unconfirmed": True, "terminal": True, "retryable": False}
                        if ticket is not None:
                            settlement_error = _settle_generation_reservation(ticket, response)
                            if settlement_error is not None:
                                return settlement_error
                        return response

                    admission = getattr(self, "inference_admission", None)
                    if callable(admission):
                        # Recheck at backend handoff; scheduler delay can stale the
                        # earlier mode snapshot. Do not hold the mode lock over I/O.
                        with admission(generation_action) as rejection:
                            if rejection is not None:
                                if rejection.get("code") == "operational_mode_blocked":
                                    rejection_mode = OperationalModeSnapshot(
                                        str(rejection.get("operational_mode") or "maintenance"),
                                        int(rejection.get("operational_mode_revision", 0) or 0),
                                        None,
                                        bool(rejection.get("operational_mode_degraded", False)),
                                    )
                                    mode_rejection = generation_gate_error(
                                        rejection_mode, configured_state_dir(self.config, create=False),
                                    )
                                    if mode_rejection is not None:
                                        mode_pause_result = mode_rejection
                                        return mode_rejection
                                mode_pause_result = rejection
                                return rejection
                            response = request_candidate()
                    else:
                        # Minimal/test runtimes may not provide the shared admission
                        # lock, so refresh the mode immediately before the handoff.
                        try:
                            mode = load_operational_mode(configured_state_dir(self.config, create=False))
                        except Exception:
                            mode = None
                        mode_rejection = generation_gate_error(mode, configured_state_dir(self.config, create=False))
                        if mode_rejection is not None:
                            mode_pause_result = mode_rejection
                            return mode_rejection
                        response = request_candidate()
                    if response.get("error_code") in {"execution_budget_exceeded", "execution_contract_mismatch", "execution_scope_missing"}:
                        return response
                    interrupted = unresolved_result(response, candidate_model)
                    if interrupted is not None:
                        return interrupted
                    if ((cancel_event is not None and cancel_event.is_set())
                            or response.get("cancelled") is True or response.get("preempted") is True):
                        return cancelled_result()
                    if response.get("preempted"):
                        return {
                            "success": False,
                            "error": str(response.get("error") or "model request cancelled"),
                            "model": candidate_model,
                            "preempted": True,
                            "terminal": True,
                            "retryable": False,
                            "error_code": "model_request_cancelled",
                        }
                    if response.get("cancelled") is True:
                        return {**response, "success": False, "model": candidate_model,
                                "terminal": True, "retryable": False, "_cacheable": False}
                    if response.get("timed_out"):
                        return {
                            "success": False,
                            "error": str(response.get("error") or "model request deadline exceeded"),
                            "model": candidate_model,
                            "timed_out": True,
                            "terminal": response.get("terminal") if type(response.get("terminal")) is bool else False,
                            "retryable": response.get("retryable") if type(response.get("retryable")) is bool else True,
                            "error_code": response.get("error_code") or "model_request_timeout",
                            **{key: response[key] for key in (
                                "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response",
                                "request_not_sent", "operation_not_started", "_lah_repetition_loop_detected",
                            ) if type(response.get(key)) is bool},
                        }
                    if "error" in response:
                        missing_basalt = _missing_basalt_before_dispatch(response)
                        retryable = (response["retryable"] if type(response.get("retryable")) is bool
                                     else completed_repetition(response) or is_retryable_local_backend_error(response["error"]))
                        return {
                            "success": False, "error": response["error"], "model": candidate_model,
                            "retryable": retryable, "terminal": not retryable,
                            "_lah_model_load_failed": missing_basalt or (
                                "model failed to load before generation started" in str(response["error"]).lower()
                                and not any(response.get(key) for key in (
                                    "outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
                                    "cancelled", "preempted", "timed_out", "request_sent", "generation_dispatched", "partial",
                                ))
                            ),
                            "error_code": response.get("error_code") or (
                                "model_repetition_detected" if completed_repetition(response) else
                                "local_backend_transport" if retryable else "local_model_error"
                            ),
                            **({"request_not_sent": True} if response.get("request_not_sent") is True else {}),
                            **({"operation_not_started": True} if response.get("operation_not_started") is True else {}),
                            # Preserve contradictory dispatch evidence for the later
                            # pre-dispatch admission check after error projection.
                            **{key: True for key in ("request_sent", "generation_dispatched", "partial", "incomplete",
                                                     "cancelled", "preempted", "timed_out", "in_progress")
                               if response.get(key) is True},
                            **({"admission": response["admission"]} if isinstance(response.get("admission"), dict) else {}),
                            "_lah_retry_count": int(response.get("_lah_retry_count", 0) or 0),
                            "_lah_partial_response": bool(response.get("_lah_partial_response")) and not completed_repetition(response),
                            "_lah_repetition_loop_detected": response.get("_lah_repetition_loop_detected") is True,
                            "outcome_unknown": bool(response.get("outcome_unknown")),
                            "cleanup_unconfirmed": bool(response.get("cleanup_unconfirmed")),
                            "context_recovery": response.get("context_recovery"),
                            **_backend_completion_metadata(response),
                        }
                    raw_text = response.get("response", "")
                    if not isinstance(raw_text, str):
                        return {"success": False, "error": "local model returned a non-text response",
                                "error_code": "invalid_provider_response", "model": candidate_model,
                                "requested_model": requested_model, "terminal": True,
                                "retryable": False, "_cacheable": False}
                    if raw_mode or source == "complete_code":
                        clean_text, parsed_thinking = raw_text, ""
                    else:
                        clean_text, parsed_thinking = postprocess_model_output(raw_text, role=output_role)
                    thinking = response.get("thinking") or parsed_thinking
                    if response.get("done_reason") == "length":
                        return {"success": False, "error": "local model output reached its token limit",
                                "error_code": "model_output_truncated", "model": candidate_model,
                                "status_code": 422,
                                "requested_model": requested_model, "text": clean_text,
                                "output_truncated": True, "stop_reason": "length",
                                "final_response_produced": bool(clean_text.strip()), "final_response_status": "truncated",
                                "terminal": True, "retryable": False, "_cacheable": False,
                                **({"_lah_backend_completed": True} if response.get("done") is True else {}),
                                **{key: response[key] for key in (
                                    "outcome_unknown", "cleanup_unconfirmed", "in_progress", "cancelled",
                                    "preempted", "_lah_partial_response",
                                ) if type(response.get(key)) is bool}}
                    if (response.get("success") is False or response.get("complete") is False or response.get("done") is False
                            or any(response.get(key) is True for key in ("incomplete", "partial", "operation_not_started", "output_truncated"))
                            or response.get("final_response_produced") is False
                            or response.get("final_response_status") in ("empty", "truncated", "incomplete")):
                        return {"success": False, "error": "local model response is incomplete",
                                "error_code": "model_response_incomplete", "status_code": 502,
                                "model": candidate_model, "requested_model": requested_model,
                                "text": clean_text, "incomplete": True, "terminal": True,
                                "retryable": False, "_cacheable": False,
                                **{key: response[key] for key in (
                                    "complete", "done", "partial", "operation_not_started", "output_truncated",
                                    "final_response_produced", "final_response_status",
                                ) if key in response},
                                **_backend_completion_metadata(response)}
                    if not clean_text or (not raw_mode and not clean_text.strip()):
                        return {
                            "success": False, "error": "local model returned empty response",
                            "error_code": "model_empty_response", "model": candidate_model,
                            "requested_model": requested_model, "text": "", "thinking": thinking,
                            "final_response_produced": False, "final_response_status": "empty",
                            "terminal": False, "retryable": True, "_cacheable": False,
                            "_lah_retry_count": int(response.get("_lah_retry_count", 0) or 0),
                            **_backend_completion_metadata(response),
                        }
                    if not _requested_output_matches(output_validator, clean_text):
                        return {"success": False, "terminal": True, "retryable": False, "incomplete": True,
                                "error_code": "output_schema_mismatch", "error": "Model output does not match the requested JSON schema.",
                                "model": candidate_model, "requested_model": requested_model,
                                "text": clean_text, "_cacheable": False,
                                **_backend_completion_metadata(response)}
                    return {
                        "success": True, "model": candidate_model, "requested_model": requested_model,
                        "text": clean_text, "thinking": thinking,
                        "final_response_produced": True,
                        "final_response_status": "produced",
                        "load_duration_ns": measured_usage(response, "load_duration"), "eval_count": measured_usage(response, "eval_count"),
                        "prompt_eval_count": measured_usage(response, "prompt_eval_count"),
                        "backend_eval_count": measured_usage(response, "eval_count"),
                        "backend_prompt_eval_count": measured_usage(response, "prompt_eval_count"),
                        "prompt_eval_duration_ns": measured_usage(response, "prompt_eval_duration"),
                        "eval_duration_ns": measured_usage(response, "eval_duration"), "total_duration_ns": measured_usage(response, "total_duration"),
                        "_lah_retry_count": int(response.get("_lah_retry_count", 0) or 0),
                        "execution_profile": candidate_profile.to_dict(),
                        **({"context_recovery": response["context_recovery"]} if response.get("context_recovery") is not None else {}),
                        "_lah_provider": response.get("_lah_provider", "ollama"),
                        "_lah_cache_origin": "ollama", "fallback_used": candidate_model != requested_model,
                        "_cacheable": candidate_model == requested_model and not response.get("context_recovery"),
                    }

                try:
                    scheduler_options = {"background": True} if source.startswith("preprocess:") else {}
                    scheduler_options["queue_timeout_seconds"] = queue_timeout
                    scheduler_options["cpu_context_tokens"] = candidate_hint.num_ctx
                    scheduler_options["request_context_tokens"] = candidate_hint.num_ctx
                    native_device = getattr(self.runtime, "cpu_route_device_for_model", None)
                    cpu_required = callable(native_device) and native_device(candidate) == "none"
                    cpu_resource = None
                    if cpu_required:
                        from .backend_execution_identity import managed_cpu_execution_resource

                        cpu_prepared, cpu_payload, _ = prepare_candidate(candidate, {"num_gpu": 0})
                        if not cpu_prepared.truncated:
                            cpu_resource = managed_cpu_execution_resource(
                                self.runtime, candidate, cpu_payload, deadline=request_deadline,
                                should_stop=cancel_event.is_set,
                            )
                        candidate_state["cpu_resource"] = cpu_resource
                    if cpu_required and cpu_resource is None:
                        result = {
                            "success": False, "error_code": "cpu_resource_metadata_unavailable",
                            "error": "Managed CPU route identity or current RAM estimate is unavailable",
                            "request_not_sent": True, "operation_not_started": True,
                            "terminal": False, "retryable": True,
                        }
                    else:
                        if cpu_resource is not None:
                            scheduler_options["execution_resource"] = cpu_resource
                            # A cold CPU utilization sample needs a real delta.
                            # Prime outside scheduler locks, once per admission.
                            prime_cpu = getattr(self.scheduler, "prime_cpu_resource_status", None)
                            if callable(prime_cpu) and not cancel_event.is_set():
                                prime_cpu(deadline=request_deadline, should_stop=cancel_event.is_set)
                        remaining_wait = request_deadline - time.monotonic()
                        if cancel_event.is_set() or remaining_wait <= 0:
                            if probe_generation is not None:
                                self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                            return {"success": False, "cancelled": cancel_event.is_set(),
                                    "timed_out": not cancel_event.is_set(), "operation_not_started": True,
                                    "request_not_sent": True, "error_code": "cancelled" if cancel_event.is_set() else "model_request_timeout",
                                    "terminal": True, "retryable": False, "_cacheable": False}
                        if resident_basalt_only:
                            result = self.scheduler.submit_resident_basalt(
                                candidate, source=source, execute=run,
                                context_tokens=candidate_hint.num_ctx,
                                wait_timeout=remaining_wait,
                                cancel_event=cancel_event,
                            )
                        else:
                            result = self.scheduler.submit(
                                candidate, source=source if index == 0 else f"{source}:fallback", execute=run, priority=priority,
                                wait_timeout=remaining_wait,
                                cancel_event=cancel_event, task_strategy=task_strategy, **scheduler_options,
                            )
                except SchedulerCancelledError as exc:
                    if shared_work is not None:
                        shared_work.retain_until(exc.job.done)
                    cleanup_wait = max(0.0, min(0.5, request_deadline - time.monotonic()))
                    if exc.job.done.wait(cleanup_wait):
                        result = {
                            "success": False, "cancelled": True, "preempted": True,
                            "error": str(exc), "model": candidate,
                            "terminal": True, "retryable": False,
                        }
                        worker_result = getattr(exc.job, "result", {})
                        worker_result = worker_result if isinstance(worker_result, dict) else {}
                        if (getattr(exc.job, "gpu_outcome_unknown", False)
                                or getattr(exc.job, "cpu_outcome_unknown", False)
                                or any(worker_result.get(key) is True for key in
                                       ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response"))):
                            result.update(outcome_unknown=True, cleanup_unconfirmed=True, scheduler_job_id=exc.job_id)
                        elif exc.state == "pending" or worker_result.get("operation_not_started") is True:
                            result["operation_not_started"] = True
                    else:
                        result = {
                            "success": False, "error": "model worker cleanup unconfirmed after cancellation",
                            "error_code": "scheduler_cleanup_unconfirmed", "model": candidate,
                            "cleanup_unconfirmed": True, "outcome_unknown": True,
                            "terminal": True, "retryable": False,
                        }
                except SchedulerAdmissionTimeoutError as exc:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    return exc.result(candidate)
                except TimeoutError as exc:
                    draining = getattr(exc, "job", None)
                    if shared_work is not None and getattr(draining, "done", None) is not None:
                        shared_work.retain_until(draining.done)
                    timeout_error = True
                    safe_to_retry = getattr(exc, "retryable", False) is True
                    cancel_event.set()
                    result = {
                        "success": False,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                        "model": candidate,
                        "terminal": False,
                        "retryable": safe_to_retry,
                        "error_code": str(getattr(exc, "error_code", "model_request_timeout")),
                    }
                    job_id = getattr(exc, "job_id", None)
                    if job_id is not None:
                        result["scheduler_job_id"] = int(job_id)
                        if getattr(exc, "outcome_unknown", False):
                            result.update(outcome_unknown=True, retryable=False)
                        # A scheduler wait ending does not settle its physical
                        # execution. Preserve the handle and prevent a second
                        # model attempt while that worker is still draining.
                        if draining is None or not draining.done.is_set():
                            result.update({"outcome_unknown": True, "in_progress": True,
                                           "cleanup_unconfirmed": True, "retryable": False,
                                           "terminal": False})
                    state = getattr(exc, "state", "")
                    if state:
                        result["scheduler_state"] = str(state)
                        scheduler_state = str(state)
                    cancel_requested = True
                except Exception as exc:
                    retryable = getattr(exc, "retryable", None)
                    if retryable is None:
                        retryable = is_retryable_local_backend_error(exc)
                    error_code = getattr(exc, "error_code", None)
                    if not error_code:
                        error_code = (exc.reason if isinstance(exc, QueueFullError) else
                                      "local_backend_transport" if retryable else "local_model_error")
                    result = {
                        "success": False, "error": str(exc), "error_type": type(exc).__name__, "model": candidate,
                        "retryable": bool(retryable), "terminal": not bool(retryable),
                        "error_code": str(error_code),
                    }
                    if getattr(exc, "admission", None):
                        result["admission"] = exc.admission
                    if isinstance(exc, QueueFullError):
                        result["operation_not_started"] = True
                # Preparation can fail in the scheduler before run() is called.
                from .basalt_profiles import UNAVAILABLE_BASALT_FILES
                missing_pack = _missing_basalt_before_dispatch(result)
                if missing_pack:
                    result["_lah_model_load_failed"] = True
                elif isinstance(result.get("error_code"), str) and result["error_code"] in UNAVAILABLE_BASALT_FILES:
                    # An unverified or contradictory admission cannot authorize
                    # another physical dispatch, even if marked retryable.
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    return {**result, "success": False, "outcome_unknown": True,
                            "terminal": False, "retryable": False, "_cacheable": False}
                if mode_pause_result is not None:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    return mode_pause_result
                if result.get("error_code") in {"resident_basalt_unavailable", "queue_limit", "gpu_outcome_unknown", "cpu_outcome_unknown", "opencode_priority", "execution_budget_exceeded", "execution_contract_mismatch", "execution_scope_missing", "execution_scope_blocked"}:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    return result
                if (result.get("error_code") == "magnitude_request_unsupported"
                        and result.get("operation_not_started") is True and result.get("request_not_sent") is True
                        and not any(result.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
                            "request_sent", "generation_dispatched", "partial", "incomplete", "cancelled", "preempted", "timed_out", "_lah_backend_completed"))):
                    # Capability refusal is not a backend health failure, and
                    # must not silently replay a possibly changed dialect.
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    record_attempt_failures(recovered=False)
                    return {**result, "model": candidate, "requested_model": requested_model, "_cacheable": False}
                interrupted = unresolved_result(result, candidate)
                if interrupted is not None:
                    if result.get("cancelled") is True or result.get("preempted") is True:
                        if probe_generation is not None:
                            self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                        record_attempt_failures(recovered=False)
                        return interrupted
                    self.breakers.failure(breaker_key, probe_generation=probe_generation, admission_epoch=breaker_admission.epoch)
                    attempt_failures.append({"error": str(interrupted["error"]),
                                             "error_type": "model_attempt_interrupted", "error_code": "model_attempt_interrupted",
                                             "retryable": False})
                    _record_generation_telemetry(self.telemetry, "record_stage", action=source, stage="model_attempt", model=candidate,
                                                success=False, degraded=index > 0, error_type="model_attempt_interrupted")
                    record_attempt_failures(recovered=False)
                    return interrupted
                if result.get("error_code") == "model_response_incomplete":
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    record_attempt_failures(recovered=False)
                    return result
                if result.get("error_code") == "output_schema_mismatch":
                    # The backend completed; its output failed the caller's
                    # contract. Preserve it without retrying or tripping transport.
                    self.breakers.success(breaker_key, probe_generation=probe_generation, admission_epoch=breaker_admission.epoch)
                    record_attempt_failures(recovered=False)
                    return result
                if result.get("cancelled") is True:
                    # Cancellation belongs to the caller, not to the model.
                    # Never start a replacement attempt or penalize the circuit.
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    record_attempt_failures(recovered=False)
                    return {**result, "success": False, "model": candidate,
                            "terminal": True, "retryable": False, "_cacheable": False}
                if result.get("output_truncated") is True:
                    self.breakers.success(breaker_key, probe_generation=probe_generation, admission_epoch=breaker_admission.epoch)
                    _record_generation_telemetry(self.telemetry, "record_stage", action=source, stage="model_attempt", model=candidate,
                                                success=False, degraded=index > 0, error_type="model_output_truncated")
                    safe_completed_preprocess = (
                        source.startswith("preprocess:")
                        and result.get("_lah_backend_completed") is True
                        and not result.get("outcome_unknown")
                        and not result.get("cleanup_unconfirmed")
                        and not result.get("in_progress")
                        and not result.get("cancelled")
                        and index + 1 < len(candidates)
                    )
                    safe_completed_reasoning = (
                        source == "delegate:reasoning"
                        and result.get("_lah_backend_completed") is True
                        and not result.get("outcome_unknown")
                        and not result.get("cleanup_unconfirmed")
                        and not result.get("in_progress")
                        and not result.get("cancelled")
                        and not result.get("preempted")
                        and not result.get("_lah_partial_response")
                        and index + 1 < len(candidates)
                    )
                    if safe_completed_preprocess or safe_completed_reasoning:
                        attempt_failures.append({
                            "model": candidate,
                            "error": str(result.get("error") or "preprocessing model output was truncated"),
                            "error_type": str(result.get("error_type") or "ModelOutputTruncated"),
                            "error_code": "model_output_truncated",
                            "retryable": False,
                            "_lah_backend_completed": True,
                            "_lah_repetition_loop_detected": False,
                            "admission": {},
                        })
                        errors.append(f"{candidate}: {result.get('error') or 'model output was truncated'}")
                        continue
                    record_attempt_failures(recovered=False)
                    return result
                if result.get("success"):
                    self.breakers.success(breaker_key, probe_generation=probe_generation, admission_epoch=breaker_admission.epoch)
                    if candidate != requested_model:
                        self.fallback_count += 1
                    record_attempt_failures(recovered=True)
                    return result
                repetition_loop = result.get("_lah_repetition_loop_detected") is True
                if result.get("preempted"):
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    preempted_error = True
                    attempt_failures.append({
                        "model": candidate,
                        "error": str(result.get("error") or "model request cancelled"),
                        "error_type": str(result.get("error_type", "")),
                        "error_code": str(result.get("error_code", "")),
                        "retryable": bool(result.get("retryable", False)),
                        "_lah_backend_completed": result.get("_lah_backend_completed") is True,
                        "_lah_repetition_loop_detected": repetition_loop,
                        **{key: result[key] for key in (
                            "preempted", "timed_out", "outcome_unknown", "cleanup_unconfirmed",
                            "in_progress", "_lah_partial_response", "terminal",
                        ) if type(result.get(key)) is bool},
                        "admission": result.get("admission") if isinstance(result.get("admission"), dict) else {},
                        **{key: result[key] for key in ("scheduler_job_id", "scheduler_state") if key in result},
                    })
                    errors.append(f"{candidate}: {result.get('error') or 'model request cancelled'}")
                    break
                if result.get("timed_out"):
                    timeout_error = True
                if result.get("operation_not_started") is True:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                else:
                    self.breakers.failure(breaker_key, probe_generation=probe_generation, admission_epoch=breaker_admission.epoch)
                attempt_error = str(result.get("error", "failed"))
                attempt_retries = int(result.get("_lah_retry_count", 0) or 0)
                not_started = result.get("operation_not_started") is True
                _record_generation_telemetry(
                    self.telemetry, "record_stage", action=source,
                    stage="admission" if not_started else "model_attempt", model=candidate,
                    success=False, degraded=index > 0, retry_count=attempt_retries,
                    error_type="model_admission_rejected" if not_started else "model_attempt_failed",
                )
                attempt_failures.append({
                    "model": candidate,
                    "error": attempt_error,
                    "error_type": str(result.get("error_type", "")),
                    "error_code": str(result.get("error_code", "")),
                    "retryable": bool(result.get("retryable", True)),
                    "_lah_model_load_failed": result.get("_lah_model_load_failed") is True,
                    "_lah_backend_completed": result.get("_lah_backend_completed") is True,
                    "_lah_repetition_loop_detected": repetition_loop,
                    **{key: result[key] for key in (
                        "timed_out", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response", "terminal", "operation_not_started", "request_not_sent",
                    ) if type(result.get(key)) is bool},
                    "admission": result.get("admission") if isinstance(result.get("admission"), dict) else {},
                    **{key: result[key] for key in ("scheduler_job_id", "scheduler_state") if key in result},
                })
                errors.append(f"{candidate}: {attempt_error}")
                # These rejections apply to the shared scheduler, so switching
                # models cannot admit the request and only repeats the denial.
                if (timeout_error or shared_admission_rejection(result)
                        or (result.get("retryable") is False and result.get("_lah_model_load_failed") is not True
                            and not _model_capacity_rejection_before_dispatch(result))):
                    break

            if work_budget_exhausted:
                record_attempt_failures(recovered=False)
                return {
                    "success": False, "error": "; ".join(errors), "model": requested_model,
                    "error_code": "work_model_call_budget_exhausted", "terminal": True,
                    "retryable": False, "_cacheable": False,
                }

            if context_rejected and not attempt_failures and not timeout_error and not circuit_open_error:
                return {"success": False, "error": "; ".join(errors), "model": requested_model,
                        "error_code": "context_budget_exceeded", "operation_not_started": True,
                        "request_not_sent": True, "terminal": True, "retryable": False, "_cacheable": False}

            retryable_error = bool(attempt_failures and attempt_failures[-1].get("retryable") is True)
            # Same exact prompt may be served stale only as a resilience fallback.
            if (use_cache and (attempt_failures[-1].get("retryable") is True if attempt_failures else circuit_open_error)
                    and not execution_scope["independent_assessment"] and not preempted_error
                    and not cancel_requested and not timeout_error and not shared_admission_rejection(result)
                    and bool(resilience.get("serve_stale_on_error", True))):
                try:
                    stale = self.stale_generation_cache.get(cache_key)
                except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError) as cache_exc:
                    logger.debug("Stale generation cache read skipped (%s)", type(cache_exc).__name__)
                    stale = None
                if _completed_generation_cache_result(stale):
                    reused = copy.deepcopy(stale)
                    reused["_lah_cache_origin"] = "stale"
                    reused["_cacheable"] = False
                    reused["stale_fallback"] = True
                    reused["runtime_errors"] = errors[-3:]
                    record_attempt_failures(recovered=True)
                    return reused
            record_attempt_failures(recovered=False)
            failure = {
                "success": False,
                "error": "; ".join(errors) or "all local model attempts failed",
                "model": requested_model,
            }
            if attempt_failures:
                last_failure = attempt_failures[-1]
                failure["error_type"] = last_failure["error_type"]
                if last_failure["error_code"]:
                    failure["error_code"] = last_failure["error_code"]
                for key in ("scheduler_job_id", "scheduler_state"):
                    if key in last_failure:
                        failure[key] = last_failure[key]
                for key in ("_lah_backend_completed", "_lah_repetition_loop_detected"):
                    if last_failure.get(key) is True:
                        failure[key] = True
                if len(attempt_failures) == 1 and last_failure.get("_lah_model_load_failed") is True:
                    failure["_lah_model_load_failed"] = True
                for key in (
                    "preempted", "timed_out", "outcome_unknown", "cleanup_unconfirmed", "in_progress",
                    "_lah_partial_response", "terminal",
                ):
                    if key in last_failure:
                        failure[key] = last_failure[key]
                last_admission = last_failure.get("admission", {})
                for key in ("vram_budget_bytes", "vram_available_bytes", "vram_required_bytes"):
                    value = last_admission.get(key)
                    if type(value) is int and value >= 0:
                        failure[f"last_admission_{key}"] = value
                for key in ("state", "reason"):
                    value = last_admission.get(key)
                    if isinstance(value, str) and value and len(value) <= 80 and all(c.isalnum() or c == "_" for c in value):
                        failure[f"last_admission_{key}"] = value
                if "last_admission_state" in failure or "last_admission_reason" in failure:
                    failure["last_admission_model"] = last_failure["model"]
            if retryable_error:
                failure.update({"terminal": False, "retryable": True})
            elif attempt_failures and attempt_failures[-1].get("retryable") is False:
                failure["retryable"] = False
            if attempt_failures and all(item.get("request_not_sent") is True for item in attempt_failures):
                failure["request_not_sent"] = True
            if attempt_failures and all(item.get("operation_not_started") is True for item in attempt_failures):
                failure.update(operation_not_started=True)
                if not retryable_error:
                    failure.update(terminal=True, retryable=False)
            if circuit_open_error and not preempted_error and not cancel_requested:
                failure.update({
                    "terminal": False,
                    "retryable": True,
                    "error_code": "model_circuit_open",
                    "retry_after_seconds": max(1.0, float(self.breakers.cooldown_seconds)),
                })
            if timeout_error:
                failure.setdefault("error_code", "model_request_timeout")
            if preempted_error:
                failure.setdefault("terminal", True)
                failure["retryable"] = False
                failure["preempted"] = True
                failure.setdefault("error_code", "model_request_cancelled")
            if cancel_requested:
                failure["cancel_requested"] = True
            if scheduler_state:
                failure["scheduler_state"] = scheduler_state
            if any(failure.get(key) is True for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")):
                failure["retryable"] = False
            return failure

        def compute() -> dict[str, Any]:
            if not semantic_query or not allow_semantic_cache:
                return compute_inner()
            # Different phrasings with the same strict semantic scope serialize only on a cache miss.
            # The second request rechecks semantic cache after the first completes, coalescing paraphrases.
            scope_lock = self._semantic_scope_lock(semantic_scope)
            if execution_deadline is not None:
                execution_deadline.check("semantic cache wait")
                acquired = scope_lock.acquire(timeout=execution_deadline.remaining_seconds)
            else:
                acquired = scope_lock.acquire()
            if not acquired:
                raise DeadlineExceededError("semantic cache wait exceeded monotonic deadline")
            try:
                if execution_deadline is not None:
                    execution_deadline.check("semantic cache wait")
                # compute_inner performs the single lookup after taking the lock.
                result = compute_inner()
                if (allow_semantic_cache and _completed_generation_cache_result(result)
                        and not result.get("fallback_used", False) and result.get("_cacheable", True)
                        and not result.get("context_recovery")):
                    clean = {k: v for k, v in result.items() if not str(k).startswith("_lah_")}
                    try:
                        self.semantic_cache.set(semantic_scope, semantic_query, clean)
                    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError) as cache_exc:
                        logger.debug(
                            "Semantic generation cache write skipped (%s)",
                            type(cache_exc).__name__,
                        )
                return result
            finally:
                scope_lock.release()

        shared_cache = getattr(self.generation_cache, "get_or_compute_shared", None)
        independent = bool(execution_scope["independent_assessment"])
        logical_ticket = None
        if (callable(shared_cache) and use_cache and not independent and observer() is None
                and current_request_budget() is None):
            # Physical lifetime belongs to the admitted computation, not the first
            # subscriber's cancellation event or remaining wait time. A detached
            # worker receives a fresh Context and one bounded physical attempt.
            physical_budget = ExecutionBudget.from_request(self.config)
            if request_budget is not None:
                limits = dict(physical_budget.limits)
                limits["timeout_seconds"] = max(limits["timeout_seconds"], request_budget.limits["timeout_seconds"])
                limits["max_input_tokens_per_call"] = max(limits["max_input_tokens_per_call"], model_input_tokens(base_payload))
                limits["max_input_tokens"] = limits["max_input_tokens_per_call"]
                limits["max_output_tokens"] = max_tokens
                limits["max_model_calls"] = 1
                limits["max_retries"] = 0
                limits["max_model_switches"] = 0
                physical_budget = ExecutionBudget(limits)

            def subscribe(work: Any) -> None:
                nonlocal logical_ticket
                if request_budget is not None:
                    logical_ticket = request_budget.reserve(
                        model, model_input_tokens(base_payload), max_tokens,
                        retry=False, physical=False, shared_work_id=work.work_id,
                        **({"_qualified_ordinary_native_context": native_limit} if native_limit is not None else {}),
                    )
                work.capture_trace_identity(current_trace_context())

            subscriber_deadline, subscriber_execution_deadline = request_deadline, execution_deadline
            subscriber_cancel = cancel_event

            def compute_shared(work: Any) -> dict[str, Any]:
                nonlocal cancel_event, request_deadline, execution_deadline, shared_work, sharing_active
                shared_work, sharing_active = work, True
                cancel_event = work.cancel_event
                request_deadline = work.deadline
                execution_deadline = MonotonicDeadline.from_deadline(work.deadline)
                physical_budget.deadline = execution_deadline
                with execution_budget_scope(physical_budget, independent=True):
                    result = compute()
                    result["physical_execution_budget"] = physical_budget.snapshot()
                    result["_lah_observed_attempts"] = (
                        len(observed_attempts)
                        if getattr(self.runtime, "_supports_http_attempt_telemetry", False) is True
                        or getattr(self.runtime, "_single_direct_inference_handoff", False) is True
                        else None
                    )
                    return result

            raw, cache_hit, coalesced = shared_cache(
                cache_key, compute_shared,
                work_timeout_seconds=float(physical_budget.limits["timeout_seconds"]),
                subscriber_timeout_seconds=max(0.001, subscriber_deadline - time.monotonic()),
                cancel_event=request_cancel_event, on_subscribe=subscribe,
            )
            if logical_ticket is not None:
                logical_ticket.complete(output_tokens=measured_usage(raw, "backend_eval_count"),
                                        input_tokens=measured_usage(raw, "backend_prompt_eval_count"),
                                        confirmed=raw.get("success") is True)
            # Shared work owns only the primary attempt. Each subscriber must
            # admit any fallback against its own budget and cancellation scope.
            if (isinstance(raw, dict) and raw.get("success") is False
                    and (raw.get("retryable") is True or raw.get("_lah_model_load_failed") is True
                         or _model_capacity_rejection_before_dispatch(raw))
                    and (not raw.get("operation_not_started") or raw.get("_lah_model_load_failed") is True
                         or _model_capacity_rejection_before_dispatch(raw))
                    and allow_model_fallback and not explicit_model
                    and generation_fallback_models(requested_model)
                    and not any(raw.get(key) for key in (
                        "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out",
                        "preempted", "cancel_requested", "_lah_partial_response",
                    ))
                    and raw.get("error_code") not in {
                        "execution_budget_exceeded", "execution_contract_mismatch", "execution_scope_missing",
                    }
                    and not subscriber_cancel.is_set()):
                cancel_event, request_deadline = subscriber_cancel, subscriber_deadline
                execution_deadline, shared_work, sharing_active = subscriber_execution_deadline, None, False
                raw = compute_inner(skip_primary=True, initial_error=str(raw.get("error") or "primary failed"))
                cache_hit = coalesced = False
        else:
            with resident_relevance_stage("generation_body"):
                raw, cache_hit, coalesced = _generation_cache_dispatch(
                    self.generation_cache, cache_key, compute, compute_inner,
                    use_cache=use_cache and not independent, request_cancel_event=request_cancel_event,
                    wait_timeout_seconds=parent_deadline.remaining_seconds if parent_deadline is not None else None,
                )
        if mode_pause_result is not None:
            return mode_pause_result
        raw = unresolved_result(raw) or raw
        if (output_validator is not None and isinstance(raw, dict) and raw.get("success") is True
                and not _requested_output_matches(output_validator, raw.get("text", ""))):
            raw = {**raw, "success": False, "terminal": True, "retryable": False, "incomplete": True,
                   "error_code": "output_schema_mismatch", "error": "Model output does not match the requested JSON schema.",
                   "_cacheable": False}
        uncertain = isinstance(raw, dict) and any(
            raw.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response")
        )
        if parent_deadline is not None and not uncertain:
            known_unstarted = (isinstance(raw, dict) and raw.get("success") is False
                               and (raw.get("request_not_sent") is True or (raw.get("operation_not_started") is True
                                    and raw.get("request_not_sent") is not False)))
            if known_unstarted:
                # Preserve the typed no-send rejection; a generic deadline error
                # must not erase definitive predispatch authority. Late success
                # remains unusable, and unknown outcomes retain their fence.
                if warm_relevance:
                    record_resident_relevance_reason(raw.get("error_code"))
            else:
                parent_deadline.check("model generation")
        origin = str(raw.get("_lah_cache_origin", "")) if isinstance(raw, dict) else ""
        if not use_cache:
            cache_layer = "disabled"
        elif coalesced:
            cache_layer = "single-flight"
        elif cache_hit:
            cache_layer = "exact"
        elif origin == "semantic":
            cache_layer = "semantic"
            semantic_score = float(raw.get("_lah_semantic_similarity", semantic_score) or 0.0)
        elif origin == "stale":
            cache_layer = "stale-on-error"
        else:
            cache_layer = "ollama"

        if (use_cache and not independent and not cache_hit and not coalesced and origin == "ollama"
                and _completed_generation_cache_result(raw)
                and not raw.get("fallback_used", False) and not raw.get("context_recovery")
                and raw.get("final_response_produced", True)):
            clean_stale = {k: v for k, v in raw.items() if not str(k).startswith("_lah_")}
            try:
                self.stale_generation_cache.set(cache_key, clean_stale)
            except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError) as cache_exc:
                logger.debug(
                    "Stale generation cache write skipped (%s)",
                    type(cache_exc).__name__,
                )

        result = copy.deepcopy(raw)
        if preflight_fallback_candidate is not None:
            result["requested_model"] = requested_model
            result["predispatch_selected_model"] = preflight_fallback_candidate
            result["predispatch_fallback_reason"] = initial_failure["error_code"]
        physical_result = cache_layer in {"ollama", "disabled"} and not coalesced
        def scheduler_timing(key: str) -> float | None:
            value = result.get(key) if physical_result else None
            if type(value) not in (int, float):
                return None
            try:
                value = float(value)
            except OverflowError:
                return None
            return value if math.isfinite(value) and value >= 0 else None

        queue_wait_ms = scheduler_timing("_lah_scheduler_queue_wait_ms")
        service_ms = scheduler_timing("_lah_scheduler_service_ms")
        reported_retries = result.get("_lah_retry_count", result.get("retry_count", 0))
        retry_count = max(0, reported_retries) if physical_result and type(reported_retries) is int else 0
        for internal_key in ["_cacheable", "_lah_observed_attempts", "_lah_cache_origin", "_lah_semantic_similarity", "_lah_scheduler_queue_wait_ms", "_lah_scheduler_service_ms", "_lah_scheduler_background", "_lah_retry_count"]:
            result.pop(internal_key, None)
        result["retry_count"] = retry_count
        # Preserve semantic/stale provenance when another caller shared the result.
        effective_cache_hit = cache_hit or origin in {"semantic", "stale"}
        decision_reason = "cache_disabled" if not use_cache else cache_decision_reason(
            cache_layer, semantic_query=semantic_query, semantic_miss_reason=semantic_miss_reason,
        )
        _record_generation_telemetry(self.telemetry, "record_stage",
            action=source,
            stage="cache_decision",
            success=True,
            error_type=decision_reason,
        )
        trace_observer = observer()
        trace_event = getattr(trace_observer, "event", None)
        if callable(trace_event):
            semantic_hit_reasons = {"exact_l1_hit", "exact_l2_hit", "semantic_hit"}
            try:
                trace_event("cache_decision", {
                    "cache_hit": bool(effective_cache_hit),
                    "cache_layer": cache_layer,
                    "decision": decision_reason,
                    "coalesced": bool(coalesced),
                    "semantic_miss_reason": semantic_miss_reason if semantic_miss_reason not in semantic_hit_reasons else None,
                    "semantic_similarity": round(float(semantic_score), 5) if semantic_miss_reason == "below_threshold" else None,
                })
            except Exception:
                logger.debug("Cache decision trace write failed", exc_info=True)
        result["cache_hit"] = effective_cache_hit
        result["cache_layer"] = cache_layer
        result["semantic_similarity"] = round(float(semantic_score), 5) if cache_layer == "semantic" else None
        result["coalesced"] = coalesced
        if effective_cache_hit or coalesced:
            # These timings belong to the original dispatch, not this caller.
            for key in ("load_duration_ns", "prompt_eval_duration_ns", "eval_duration_ns", "total_duration_ns"):
                result[key] = None
        result["prompt_budget"] = {
            "estimated_tokens": prepared.estimated_tokens, "original_estimated_tokens": prepared.original_tokens,
            "truncated": prepared.truncated,
        }

        full_text = str(result.get("text", ""))
        full_output_tokens = estimate_tokens(full_text)
        provider_usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        raw_cache_read_tokens = result.get("cache_read_tokens", provider_usage.get("cache_read_tokens"))
        cache_read_tokens = (
            raw_cache_read_tokens if type(raw_cache_read_tokens) is int and raw_cache_read_tokens >= 0 else None
        )
        if effective_cache_hit or coalesced:
            # Provider counters belong to the original dispatch.
            cache_read_tokens = None
        if (not internal) and bool(saving.get("compact_responses", True)):
            try:
                result = self.artifacts.compact(result, kind=source)
            except (TimeoutError, sqlite3.Error, OSError):
                # Optional artifact storage must not erase a pending backend's
                # recovery handle when the request deadline has already elapsed.
                limit = max(0, int(self.artifacts.max_inline_chars))
                if isinstance(result.get("text"), str) and len(result["text"]) > limit:
                    result = {**result, "text": result["text"][:limit], "artifact": None,
                              "artifact_unavailable": True, "output_truncated": True}
        result["latency"] = {
            "queue_wait_ms": round(queue_wait_ms, 1) if queue_wait_ms is not None else None,
            "service_ms": round(service_ms, 1) if service_ms is not None else None,
        }
        inline_tokens = estimate_tokens(str(result.get("text", "")))
        compact_saved = max(0, full_output_tokens - inline_tokens)
        cached_compute_tokens = (prepared.estimated_tokens + full_output_tokens) if cache_layer in {"exact", "semantic", "single-flight", "stale-on-error"} else 0
        result["token_saving"] = {
            "compact_output_tokens_avoided_est": compact_saved,
            "delegated_cloud_context_tokens_avoided_est": max(0, int(measured_cloud_context_tokens)),
            # Separate from cloud-context savings: these are tokens the local model
            # did not need to process/generate because a cache/single-flight result
            # was reused. Keeping the metric separate prevents double counting.
            "local_compute_tokens_avoided_est": max(0, int(cached_compute_tokens)),
        }

        success = bool(result.get("success", "error" not in result))
        if self.tuner is not None and cache_layer == "ollama" and success and not coalesced:
            self._observe_tuner_safely(
                str(result.get("model", model)),
                result,
                (time.perf_counter() - started) * 1000,
            )
        error_type = "" if success else "model_request_failed"
        _record_generation_telemetry(self.telemetry, "record",
            action=source, model=str(result.get("model", model)), cache_hit=effective_cache_hit, coalesced=coalesced,
            cache_layer=cache_layer, input_tokens=prepared.estimated_tokens,
            cache_read_tokens=cache_read_tokens, output_tokens=full_output_tokens,
            task_type=source.split(":", 1)[1] if source.startswith("delegate:") else source.split(":", 1)[0],
            avoided_cloud_tokens=max(0, int(measured_cloud_context_tokens)) + compact_saved,
            duration_ms=(time.perf_counter() - started) * 1000, queue_wait_ms=queue_wait_ms, service_ms=service_ms,
            load_duration_ms=(result["load_duration_ns"] / 1_000_000
                              if type(result.get("load_duration_ns")) is int
                              and result.get("load_duration_ns") >= 0
                              and cache_layer == "ollama" and not coalesced else None),
            success=success, fallback_used=bool(result.get("fallback_used", False)), retry_count=retry_count,
            degraded=bool(result.get("stale_fallback", False) or result.get("fallback_used", False)), error_type=error_type,
        )
        if not success:
            _record_generation_telemetry(self.telemetry, "record_error",
                "ollama", source, result.get("error", "model request failed"),
                error_type_override=str(result.get("error_type", "")),
                error_code_override=str(result.get("error_code", "")),
                retryable=bool(result.get("retryable", True)),
            )
        return result

    @staticmethod
    def _conversation_user_prompt(task: str, context: str = "") -> str:
        prompt = f"TASK:\n{task}\n"
        if context:
            prompt += f"\nCONTEXT:\n{context}\n"
        return prompt

    @staticmethod
    def _conversation_transcript(messages: list[dict[str, str]], next_user_prompt: str) -> str:
        rendered = []
        for message in messages:
            role = "USER" if message.get("role") == "user" else "ASSISTANT"
            rendered.append(f"{role}:\n{message.get('content', '')}")
        rendered.append(f"USER:\n{next_user_prompt}")
        return "CONVERSATION:\n\n" + "\n\n".join(rendered)

    def _conversation_prompt_limit(self) -> int:
        cfg = self.config.get("model_conversations", {})
        return max(256, int(cfg.get("max_prompt_tokens", self.config.get("token_saving", {}).get("max_local_input_tokens", 56000))))

    def _conversation_error(self, conversation_id: str, error: str) -> dict[str, Any]:
        active = error == "conversation is already running"
        return {
            "success": False,
            "conversation_id": conversation_id,
            "error": error,
            "terminal": not active,
            "retryable": active,
            "in_progress": active,
        }

    @staticmethod
    def _conversation_cancelled(conversation_id: str) -> dict[str, Any]:
        return {
            "success": False, "conversation_id": conversation_id,
            "error": "conversation generation cancelled for resource release",
            "reason": "cancelled", "cancelled": True, "preempted": True,
            "terminal": True, "retryable": False,
        }

    def _start_conversation(
        self,
        *,
        prompt: str,
        route: dict[str, Any],
        system: str,
        max_tokens: int,
        temperature: float,
        source: str,
        priority: int,
        trace_system: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            return self._conversation_cancelled("")
        if estimate_tokens(prompt) + estimate_tokens(system) > self._conversation_prompt_limit():
            return self._conversation_error("", "conversation prompt limit exceeded")
        conversation = self.conversations.start_reserved({
            "model": route["model"], "system": system,
            "trace_system": system if trace_system is None else trace_system,
            "max_tokens": max_tokens,
            "temperature": temperature, "source": source, "priority": priority,
            "route": dict(route),
        })
        if conversation is None:
            return self._conversation_error("", "conversation capacity reached")
        try:
            result = self._generate(
                route["model"], prompt, system, max_tokens, temperature, source=source, priority=priority,
                internal=True, use_cache=False, trace_system_override=trace_system,
                cancel_event=cancel_event,
                route=route,
            )
        except Exception:
            self.conversations.discard(conversation.conversation_id)
            raise
        if not result.get("success", "error" not in result):
            self.conversations.discard(conversation.conversation_id)
            return result
        if cancel_event is not None and cancel_event.is_set():
            self.conversations.discard(conversation.conversation_id)
            return self._conversation_cancelled(conversation.conversation_id)
        if not _completed_generation_cache_result(result):
            self.conversations.discard(conversation.conversation_id)
            return {**result, "success": False, "error_code": "incomplete_conversation_turn", "retryable": False}
        if not self.conversations.complete(conversation.conversation_id, prompt, str(result.get("text", ""))):
            return self._conversation_error(
                conversation.conversation_id,
                "conversation expired or was lost while model was running",
            )
        result["conversation_id"] = conversation.conversation_id
        result["route"] = dict(route)
        return result

    @request_budgeted
    def continue_conversation(
        self, args: dict[str, Any], *, cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        conversation_id = str(args.get("conversation_id", "")).strip()
        task = str(args.get("task", "")).strip()
        if not conversation_id:
            return self._conversation_error("", "conversation_id is required")
        if not task:
            return self._conversation_error(conversation_id, "task is required")
        if cancel_event is not None and cancel_event.is_set():
            return self._conversation_cancelled(conversation_id)
        conversation, error = self.conversations.reserve(conversation_id)
        if error:
            return self._conversation_error(conversation_id, error)
        assert conversation is not None
        user_prompt = self._conversation_user_prompt(task, str(args.get("context", "")))
        prompt = self._conversation_transcript(conversation.messages, user_prompt)
        settings = conversation.settings
        requested_model = args.get("model")
        if requested_model not in (None, "") and requested_model != settings["model"]:
            self.conversations.abort(conversation_id)
            return {**self._conversation_error(conversation_id, "Conversation uses a different model"),
                    "status_code": 400, "error_code": "conversation_model_mismatch"}
        if estimate_tokens(prompt) + estimate_tokens(str(settings["system"])) > self._conversation_prompt_limit():
            self.conversations.abort(conversation_id)
            return self._conversation_error(conversation_id, "conversation prompt limit exceeded")
        try:
            result = self._generate(
                str(settings["model"]), prompt, str(settings["system"]), int(settings["max_tokens"]),
                float(settings["temperature"]), source=str(settings["source"]), priority=int(settings["priority"]),
                internal=True, use_cache=False,
                trace_system_override=str(settings.get("trace_system", settings["system"])),
                cancel_event=cancel_event,
                route=settings.get("route"),
            )
        except Exception:
            self.conversations.abort(conversation_id)
            raise
        if not result.get("success", "error" not in result):
            self.conversations.abort(conversation_id)
            return result
        if cancel_event is not None and cancel_event.is_set():
            self.conversations.abort(conversation_id)
            return self._conversation_cancelled(conversation_id)
        if not _completed_generation_cache_result(result):
            self.conversations.abort(conversation_id)
            return {**result, "success": False, "error_code": "incomplete_conversation_turn", "retryable": False}
        if not self.conversations.complete(
            conversation_id, user_prompt, str(result.get("text", "")),
        ):
            return self._conversation_error(
                conversation_id,
                "conversation expired or was lost while model was running",
            )
        result["conversation_id"] = conversation_id
        result["route"] = dict(settings["route"])
        return result

