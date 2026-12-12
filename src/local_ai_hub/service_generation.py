from __future__ import annotations

from .trace_context import observer
from .monotonic_deadline import DeadlineExceededError, current_deadline
from .prompt_contracts import MODEL_SUBSTITUTION_CONTRACT_VERSION, can_substitute_model
from .execution_admission import (admit_generation, advisory_text_generation, generation_boundary, installed_policy,
                                 measured_usage, model_input_tokens, qualified_generation_routes, request_budgeted)
from .request_budget import BudgetExceededError, ExecutionBudget, current_execution_budget, execution_budget_scope
from .monotonic_deadline import MonotonicDeadline
from .scheduler import current_execution_timing
from .planner import rank_qualified_routes
from .execution_observations import (admit_execution_estimate, begin_execution_recovery,
                                     execution_context, finish_execution_observation, prefer_scoped_resident)
import uuid

from .services import (
    Any as Any,
    Mapping as Mapping,
    SchedulerCancelledError as SchedulerCancelledError,
    _LinkedCancelEvent as _LinkedCancelEvent,
    __version__ as __version__,
    _backend_completion_metadata as _backend_completion_metadata,
    _generation_cache_dispatch as _generation_cache_dispatch,
    cache_decision_reason as cache_decision_reason,
    capture_job_cancellation as capture_job_cancellation,
    configured_state_dir as configured_state_dir,
    copy as copy,
    estimate_tokens as estimate_tokens,
    fit_text as fit_text,
    generation_cache_key as generation_cache_key,
    is_retryable_local_backend_error as is_retryable_local_backend_error,
    json_dumps as json_dumps,
    logger as logger,
    math as math,
    normalize_context_for_hash as normalize_context_for_hash,
    normalize_query as normalize_query,
    postprocess_model_output as postprocess_model_output,
    re as re,
    reject_retired_tenancy_fields as reject_retired_tenancy_fields,
    sqlite3 as sqlite3,
    stable_hash as stable_hash,
    threading as threading,
    time as time,
)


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
        raw: bool = False,
        stop: list[str] | None = None,
    ) -> dict[str, Any]:
        if type(raw) is not bool or (stop is not None and (not isinstance(stop, list) or len(stop) > 16
                                    or any(type(value) is not str or not 1 <= len(value) <= 256 for value in stop))):
            raise ValueError("raw must be boolean and stop must contain at most 16 bounded strings")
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
        )

        admission_action = source.split(":", 1)[0].strip().replace("-", "_")
        known_actions = {
            "delegate", "preprocess", "reason", "review", "review_diff", "second_opinion",
            "compress", "route", "batch", "embed", "rerank", "transcribe",
            "vision", "assist", "benchmark", "complete_code", "scaffold", "speculative_draft",
            "generate_tests", "solve", "eval_suite", "prompt_eval", "eval_drift",
        }
        if admission_action not in known_actions:
            admission_action = "delegate"
        state_dir = self.config.get("server", {}).get("state_dir")
        if state_dir:
            try:
                mode = load_operational_mode(state_dir)
            except Exception:
                mode = None
            rejection = operational_mode_gate_error(mode, admission_action)
            if rejection is not None:
                return rejection
        trace_system = system if trace_system_override is None else str(trace_system_override)
        from .request_budget import current_request_budget, remaining_request_seconds, reserve_request_call
        mode_pause_result: dict[str, Any] | None = None
        effective_route = dict(route) if isinstance(route, Mapping) else {}
        if cancel_event is None:
            from .client import CURRENT_REQUEST_CANCEL_EVENT
            cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
        request_cancel_event = cancel_event
        if cancel_event is None:
            cancel_event = threading.Event()
        parent_stop = capture_job_cancellation()
        if parent_stop is not None:
            cancel_event = _LinkedCancelEvent(cancel_event, parent_stop)
            request_cancel_event = cancel_event
        if project_settings is not None:
            model, project_payload = self.model_policy.apply_project_settings(
                model,
                {"model": model, "system": system},
                settings=project_settings,
                role=project_role,
            )
            system = str(project_payload.get("system", system))
        saving = self.config.get("token_saving", {})
        if not raw_mode and (saving.get("concise_local_output") is True or saving.get("compress_local_input") is True):
            from .caveman_instructions import compact_local_prompt
            prompt, system = compact_local_prompt(
                prompt, system,
                input_enabled=saving.get("compress_local_input") is True,
                output_enabled=saving.get("concise_local_output") is True,
                structured=format is not None,
            )
        resilience = self.config.get("resilience", {})
        default_request_timeout = float(self.config.get("server", {}).get("request_timeout_seconds", 300)) + 30.0
        request_timeout = max(0.05, float(resilience.get("scheduler_wait_timeout_seconds", default_request_timeout)))
        if request_timeout_seconds is not None:
            if isinstance(request_timeout_seconds, bool):
                raise ValueError("request_timeout_seconds must be finite and positive")
            try:
                timeout_override = float(request_timeout_seconds)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("request_timeout_seconds must be finite and positive") from exc
            if not math.isfinite(timeout_override) or timeout_override <= 0:
                raise ValueError("request_timeout_seconds must be finite and positive")
            request_timeout = min(request_timeout, max(0.05, timeout_override))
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
        max_tokens = max(1 if raw_mode else 64, min(int(max_tokens), int(saving.get("max_local_output_tokens", 8192))))
        if request_budget is not None:
            remaining_output = int(request_budget.limits["max_output_tokens"]) - int(request_budget.snapshot()["usage"]["output_tokens"])
            max_tokens = min(max_tokens, remaining_output)
            if max_tokens < 1:
                return BudgetExceededError("max_output_tokens", request_budget).result()
        role = source.rsplit(":", 1)[-1].lower()
        if source == "second-opinion":
            role = "second-opinion"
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
        fixed_input_tokens = estimate_tokens(system)
        if format is not None:
            fixed_input_tokens += estimate_tokens(json_dumps(format, ensure_ascii=False))
        def prepare_candidate(candidate: str, resource_options: Mapping[str, Any] | None = None) -> tuple[Any, dict[str, Any], Any]:
            hint = self.model_policy.profile(
                candidate, role=role, input_tokens=estimate_tokens(prompt) + fixed_input_tokens,
                output_tokens=max_tokens, background=source.startswith("preprocess:"), vram_free_mb=vram_free,
                context_budget_factor=context_budget_factor,
            )
            candidate_limit = min(int(saving.get("max_local_input_tokens", 56000)),
                                  hint.prompt_budget_tokens) - fixed_input_tokens
            if candidate_limit < 64:
                raise ValueError("context cannot fit the system prompt, output schema and request prompt")
            candidate_prepared = fit_text(prompt, candidate_limit)
            candidate_payload, candidate_profile = self.model_policy.apply_payload(
                candidate, {"model": candidate, "prompt": candidate_prepared.text, "system": system,
                            "stream": False, "keep_alive": self.config.get("ollama", {}).get("keep_alive", "-1"),
                            **({"raw": True, "think": False} if raw_mode else {}),
                            "options": {"num_predict": max_tokens, "temperature": float(temperature),
                                        **dict(resource_options or {}),
                                        **({"stop": list(stop)} if stop is not None else {})}},
                role=role, input_tokens=candidate_prepared.estimated_tokens + fixed_input_tokens,
                output_tokens=max_tokens, background=source.startswith("preprocess:"),
                preserve_explicit_think=raw_mode, vram_free_mb=vram_free,
                context_budget_factor=context_budget_factor,
            )
            if candidate_prepared.estimated_tokens + fixed_input_tokens > candidate_profile.prompt_budget_tokens:
                raise ValueError("selected context cannot fit the prepared prompt and system input")
            if format is not None:
                candidate_payload["format"] = format
            return candidate_prepared, candidate_payload, candidate_profile

        qualification: dict[str, Any] | None = None
        preferred_model = model
        installed = installed_policy(self.config)
        # A caller-selected model is the operator's quality decision. Keep
        # runtime/context admission, but do not require evaluation receipts.
        explicit_model = effective_route.get("model_override") is True
        advisory_text = advisory_text_generation(source, effective_route)
        requires_qualification = installed and not (explicit_model or advisory_text)
        if requires_qualification:
            qualified_routes = qualified_generation_routes(self.config, system=system, source=source, route=effective_route)
            candidates = [model]
            if (allow_model_fallback and effective_route.get("model_override") is not True
                    and not effective_route.get("qualification") and project_settings is None):
                candidates = list(dict.fromkeys([model, *(item["model"] for item in qualified_routes)]))[:8]
            candidate_variants = []
            for candidate in candidates:
                variants = [{}]
                for item in qualified_routes:
                    if item["model"] != candidate:
                        continue
                    parameters = item.get("execution_parameters", {})
                    recorded = parameters.get("options", {}) if isinstance(parameters, Mapping) else {}
                    resources = {}
                    if item.get("device_kind") == "cpu":
                        threads = recorded.get("num_thread", 1)
                        if type(threads) is not int or not 1 <= threads <= 128:
                            continue
                        resources.update(num_gpu=0, num_thread=threads)
                    if recorded.get("native_backend_settings_hash"):
                        resources["native_backend_settings_hash"] = recorded["native_backend_settings_hash"]
                    if resources and resources not in variants:
                        variants.append(resources)
                candidate_variants.extend((candidate, options) for options in variants[:4])
            eligible = []
            rejection = None
            for candidate, resource_options in candidate_variants:
                try:
                    candidate_prepared, candidate_payload, candidate_profile = prepare_candidate(candidate, resource_options)
                except ValueError as error:
                    rejection = {"success": False, "complete": False, "error_code": "context_budget_exceeded",
                                 "error": str(error), "operation_not_started": True, "terminal": True, "retryable": False}
                    continue
                if candidate_prepared.truncated:
                    rejection = {"success": False, "complete": False, "error_code": "qualified_input_truncated",
                                 "error": "The complete input does not fit the active context; narrow the evidence.",
                                 "terminal": True, "retryable": False, "operation_not_started": True}
                    continue
                candidate_admission = admit_generation(
                    self.config, self.runtime, model=candidate, prompt=candidate_prepared.text, system=system,
                    max_tokens=max_tokens, source=source, route=effective_route, payload=candidate_payload,
                )
                if candidate_admission.get("success"):
                    if (candidate_admission["qualification"].get("device_kind") == "cpu"
                            and (candidate_payload.get("options", {}).get("num_gpu") != 0
                                 or type(candidate_payload.get("options", {}).get("num_thread")) is not int)):
                        rejection = {"success": False, "complete": False, "error_code": "model_task_not_qualified",
                                     "error": "The CPU execution needs separately qualified explicit device and thread controls.",
                                     "operation_not_started": True, "terminal": True, "retryable": False}
                        continue
                    eligible.append((candidate, candidate_prepared, candidate_payload, candidate_profile, candidate_admission))
                else:
                    rejection = candidate_admission
            if not eligible:
                return rejection or {"success": False, "error_code": "model_task_not_qualified", "complete": False,
                                     "error": "No qualified candidate fits the complete input.", "operation_not_started": True,
                                     "terminal": True, "retryable": False}
            # All candidates have passed the same task and final-payload gates.
            # A role name never competes with a reviewed quality floor.
            preference = str(effective_route.get("preference") or effective_route.get("mode") or "adaptive")
            ranked = rank_qualified_routes([item[4]["qualification"] for item in eligible], preference)
            selected = next(item for item in eligible if item[4]["qualification"] is ranked[0])
            cheapest = min(eligible, key=lambda item: (item[4]["qualification"]["p95_total_ms"], item[0]))
            selection_reason = "demonstrated_quality_advantage" if selected is not cheapest else "qualified_measured_cost"
            try:
                active = self.scheduler.status().get("active_model")
            except Exception:
                active = None
            resident = next((item for item in eligible if item[0] == active and
                             any(item[4]["qualification"] is row for row in ranked)), None)
            if resident is not None and resident is not selected:
                desired_context = execution_context(
                    self.config, self.runtime, selected[4]["qualification"], selected[2],
                    input_tokens=model_input_tokens(selected[2]), output_tokens=max_tokens, load_state="cold",
                )
                resident_context = execution_context(
                    self.config, self.runtime, resident[4]["qualification"], resident[2],
                    input_tokens=model_input_tokens(resident[2]), output_tokens=max_tokens, load_state="warm",
                )
                if prefer_scoped_resident(getattr(self, "tuner", None), desired_context, resident_context):
                    selected = resident
                    selection_reason = "qualified_scoped_residency"
            model, prepared, base_payload, execution_profile, admitted = selected
            qualification = admitted["qualification"]
            admitted["strategy"]["eligible_candidates"] = list(dict.fromkeys(item[0] for item in eligible))
            admitted["strategy"]["selection_reason"] = selection_reason
            admitted["strategy"]["preference"] = preference
            admitted["strategy"]["quality_comparison"] = "same_corpus_95_percent_intervals_no_regressions"
        else:
            try:
                prepared, base_payload, execution_profile = prepare_candidate(model)
            except ValueError as error:
                if not installed:
                    raise
                return {"success": False, "error_code": "context_budget_exceeded", "error": str(error),
                        "operation_not_started": True, "terminal": True, "retryable": False}
            if installed and prepared.truncated:
                return {"success": False, "error_code": "context_budget_exceeded",
                        "error": "The complete input does not fit the active context; narrow the evidence.",
                        "operation_not_started": True, "terminal": True, "retryable": False}
        options = dict(base_payload.get("options", {}))
        if not semantic_query and prompt:
            clean_first = re.sub(r"^(TASK|QUESTION|INSTRUCTION|PROMPT|Problem|PROBLEM):\s*", "", prompt.strip(), flags=re.I)
            first_line = clean_first.split("\n\n", 1)[0].splitlines()[0] if clean_first else ""
            if len(first_line.strip()) >= 8:
                semantic_query = normalize_query(first_line.strip())
        elif semantic_query:
            semantic_query = normalize_query(semantic_query)

        execution_scope = {
            **execution_profile.cache_scope(), "stream_completion_contract": 3, "raw": raw_mode,
            **({"raw_prompt_identity": stable_hash({"prompt": prompt, "system": system})} if raw_mode else {}),
            "model_substitution_contract": MODEL_SUBSTITUTION_CONTRACT_VERSION,
            **({"qualification_id": qualification["qualification_id"],
                "model_digest": qualification["model_digest"],
                "provider": qualification["provider"], "device": qualification["device"]}
               if qualification is not None else {}),
            "independent_assessment": source.replace("-", "_").split(":", 1)[0] == "second_opinion" or source.endswith(":critic"),
        }
        norm_context_fp = stable_hash(normalize_context_for_hash(semantic_context_fingerprint)) if semantic_context_fingerprint else "no-context"
        cache_key = generation_cache_key(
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
        semantic_scope_data = {
            "model": model, "system": system, "options": options, "think": base_payload.get("think"), "execution": execution_scope,
            "context": norm_context_fp, "source": source.split(":", 1)[0], "app_version": __version__,
            "repository_revision": repository_revision,
        }
        if project_config_digest or project_namespace:
            semantic_scope_data.update({
                "project_config_digest": project_config_digest,
                "project_namespace": project_namespace,
            })
        semantic_scope = stable_hash(semantic_scope_data)
        is_code_bound = (
            admission_action in {
                "review", "review_diff", "solve", "complete_code", "generate_tests", "scaffold",
            }
            or source.startswith("code_")
            or source.startswith("repo:")
            or bool(project_namespace)
            or bool(semantic_context_fingerprint)
        )
        # Compression prompts share a short semantic query (often just "compress")
        # while the source text varies per request. Reusing semantic results here
        # can return a summary of a different document, so only the exact prompt
        # cache is safe for compression.
        allow_semantic_cache = (
            use_cache
            and not raw_mode
            and admission_action not in {"compress", "assist", "second_opinion"}
            and not execution_scope["independent_assessment"]
            and not installed_policy(self.config)
            and not (is_code_bound and not repository_revision)
        )
        started = time.perf_counter()
        cache_layer = "miss"
        semantic_score = 0.0
        semantic_miss_reason = ""
        requested_model = model
        physical_request_id = uuid.uuid4().hex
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
            repetition_completed = completed_repetition(response)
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

        def compute_inner() -> dict[str, Any]:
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
                if isinstance(semantic, dict):
                    reused = copy.deepcopy(semantic)
                    reused["_lah_cache_origin"] = "semantic"
                    reused["_lah_semantic_similarity"] = semantic_score
                    return unresolved_result(reused) or reused
            elif semantic_query:
                semantic_miss_reason = "cache_disabled" if not use_cache else "context_ineligible"

            availability = getattr(self.runtime, "is_online", None)
            if callable(availability):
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

            tier_ranks = {"fast_code": 0, "general": 0, "heavy_code": 1, "reasoning": 2}

            def model_tier_rank(candidate_model: str) -> int:
                return max(
                    (rank for role_name, rank in tier_ranks.items()
                     if str(self.config.get("models", {}).get(role_name, "")) == str(candidate_model or "")),
                    default=0,
                )

            requested_rank = model_tier_rank(requested_model)
            fallback_operation = effective_route.get("task_type")
            if fallback_operation is None:
                source_operation, _, source_detail = source.replace("-", "_").partition(":")
                fallback_operation = (
                    source_detail if source_operation == "delegate" and source_detail else source_operation
                )
                if source_operation == "pipeline" and source_detail in {
                    "explorer", "explorer_fallback", "worker", "worker_refine", "critic",
                }:
                    fallback_operation = "review" if source_detail == "critic" else "solve"
            # Configured role rank and declared task scope are independent.
            # Neither a heavy label nor fast timing establishes qualification.
            candidates = [requested_model]
            if allow_model_fallback and not sharing_active:
                candidates.extend(
                    candidate for candidate in self._fallback_models(requested_model)
                    if model_tier_rank(candidate) >= requested_rank
                    and can_substitute_model(requested_model, candidate, fallback_operation)
                )
            errors: list[str] = []
            attempt_failures: list[dict[str, Any]] = []
            retryable_error = False
            circuit_open_error = False
            timeout_error = False
            preempted_error = False
            cancel_requested = False
            scheduler_state = ""
            work_budget_exhausted = False
            from .work_contracts import reserve_work_model_candidate_attempt

            def record_attempt_failures(*, recovered: bool) -> None:
                for failed in attempt_failures:
                    self.telemetry.record_error(
                        "ollama", f"{source}:model_attempt", failed["error"],
                        error_type_override=failed["error_type"],
                        error_code_override=failed["error_code"],
                        retryable=failed["retryable"], recovered=recovered,
                    )
            for index, candidate in enumerate(candidates):
                if time.monotonic() >= request_deadline:
                    timeout_error = True
                    errors.append("model request deadline exceeded before next attempt")
                    break
                breaker_key = f"model:{candidate}"
                breaker_admission = self.breakers.allow(breaker_key)
                if not breaker_admission:
                    circuit_open_error = True
                    errors.append(f"{candidate}: circuit open")
                    self.telemetry.record_stage(action=source, stage="model_attempt", model=candidate, success=False, degraded=True, error_type="circuit_open")
                    continue
                probe_generation = breaker_admission.probe_generation
                work_attempt_admitted = reserve_work_model_candidate_attempt()
                if work_attempt_admitted is False:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    work_budget_exhausted = True
                    errors.append(f"{candidate}: work model-call budget exhausted")
                    break

                def run(candidate_model: str = candidate) -> dict[str, Any]:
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
                    candidate_role = (
                        str(effective_route.get("resident_execution_role") or role)
                        if candidate_model == str(effective_route.get("model") or "")
                        else role
                    )
                    # A smart->fast resilience fallback may have a smaller context window
                    # than the originally requested model. Re-fit locally instead of
                    # relying on implicit server truncation or turning an outage into OOM.
                    candidate_hint = self.model_policy.profile(
                        candidate_model, role=candidate_role,
                        input_tokens=prepared.estimated_tokens + fixed_input_tokens, output_tokens=max_tokens,
                        background=source.startswith("preprocess:"),
                        vram_free_mb=vram_free,
                        context_budget_factor=context_budget_factor,
                    )
                    candidate_prompt_budget = min(
                        int(saving.get("max_local_input_tokens", 56000)),
                        candidate_hint.prompt_budget_tokens - fixed_input_tokens,
                    )
                    if candidate_prompt_budget < 64:
                        return {
                            "success": False, "model": candidate_model,
                            "error": "context cannot fit the system prompt, output schema and request prompt",
                            "error_code": "context_budget_exceeded", "terminal": True, "retryable": False,
                        }
                    candidate_prepared = fit_text(prepared.text, candidate_prompt_budget)
                    if installed_policy(self.config) and candidate_prepared.truncated:
                        return {"success": False, "complete": False, "error_code": "model_task_not_qualified",
                                "error": "The complete evidence does not fit the candidate context.",
                                "terminal": True, "retryable": False, "operation_not_started": True}
                    budget_call = reserve_request_call(
                        candidate_prepared.estimated_tokens + fixed_input_tokens,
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
                        {"model": candidate_model, "prompt": candidate_prepared.text, "system": system, "stream": False,
                         "keep_alive": self.config.get("ollama", {}).get("keep_alive", "-1"),
                         **({"raw": True, "think": False} if raw_mode else {}),
                         "options": {"num_predict": max_tokens, "temperature": float(temperature),
                                     **({key: value for key, value in base_payload.get("options", {}).items()
                                         if key in {"num_gpu", "num_thread", "native_backend_settings_hash"}}
                                        if candidate_model == requested_model else {}),
                                     **({"stop": list(stop)} if stop is not None else {})}},
                        role=candidate_role,
                        input_tokens=candidate_prepared.estimated_tokens + fixed_input_tokens,
                        output_tokens=max_tokens,
                        background=source.startswith("preprocess:"), preserve_explicit_think=raw_mode,
                        vram_free_mb=vram_free,
                        context_budget_factor=context_budget_factor,
                    )
                    if format:
                        payload["format"] = format
                    trace_observer = observer()
                    trace_payload = dict(payload)
                    if project_settings is not None or trace_system_override is not None:
                        trace_payload["system"] = trace_system
                    def request_candidate_backend() -> dict[str, Any]:
                        if time.monotonic() >= request_deadline:
                            return {"error": "model request deadline exceeded before backend handoff", "timed_out": True}
                        stream = getattr(self.runtime, "request_stream", None)
                        if callable(stream):
                            if trace_observer is not None:
                                trace_observer.model_request(trace_payload)
                            return stream(
                                "/api/generate", payload,
                                trace_observer.output_delta if trace_observer is not None else (lambda _chunk: None),
                                on_thinking=getattr(trace_observer, "thinking_delta", None) if trace_observer is not None else None,
                                timeout=max(0.05, request_deadline - time.monotonic()),
                                deadline=request_deadline,
                                should_stop=cancel_event.is_set,
                            )
                        interruptible = getattr(self.runtime, "request_interruptible", None)
                        if cancel_event is not None and callable(interruptible):
                            if trace_observer is not None:
                                trace_observer.model_request(trace_payload)
                            result = interruptible(
                                "/api/generate", payload, should_stop=cancel_event.is_set,
                                timeout=max(0.05, request_deadline - time.monotonic()),
                                deadline=request_deadline,
                            )
                            if trace_observer is not None and result.get("response"):
                                trace_observer.output_delta(str(result["response"]))
                            return result
                        if trace_observer is not None:
                            trace_observer.model_request(trace_payload)
                            return self.runtime.request_stream(
                                "/api/generate", payload, trace_observer.output_delta,
                                on_thinking=getattr(trace_observer, "thinking_delta", None),
                                timeout=max(0.05, request_deadline - time.monotonic()),
                                deadline=request_deadline,
                                should_stop=cancel_event.is_set,
                            )
                        return self.runtime.request(
                            "/api/generate", payload,
                            **({"timeout": max(0.001, request_deadline - time.monotonic()),
                                "deadline": request_deadline} if parent_deadline is not None else {}),
                        )

                    def request_candidate() -> dict[str, Any]:
                        current_qualification = qualification
                        if requires_qualification:
                            current_admission = admit_generation(
                                self.config, self.runtime, model=candidate_model,
                                prompt=candidate_prepared.text, system=system,
                                max_tokens=max_tokens, source=source, route=effective_route,
                                payload=payload, check_backend=True,
                            )
                            if not current_admission.get("success"):
                                return current_admission
                            current_qualification = current_admission["qualification"]
                        timing = current_execution_timing()
                        observed_context = execution_context(
                            self.config, self.runtime, current_qualification, payload,
                            input_tokens=model_input_tokens(payload), output_tokens=max_tokens,
                            load_state=timing["load_state"] if timing else "cold",
                            concurrency=timing["concurrency"] if timing else 1,
                        )
                        estimate = admit_execution_estimate(
                            getattr(self, "tuner", None), observed_context,
                            remaining_seconds=max(0.0, request_deadline - time.monotonic()),
                        )
                        if not estimate["success"]:
                            return estimate
                        recovery = begin_execution_recovery(self.breakers, observed_context)
                        if recovery is not None and not recovery.allowed:
                            return {"success": False, "incomplete": True, "operation_not_started": True,
                                    "error_code": "execution_scope_blocked", "terminal": True, "retryable": False,
                                    "error": "The serving backend or exact resource shape is awaiting bounded recovery.",
                                    "blocked_scope": recovery.blocked_scope}
                        active_budget = current_execution_budget()
                        ticket = None
                        if active_budget is not None:
                            try:
                                ticket = active_budget.reserve(
                                    candidate_model, model_input_tokens(payload),
                                    max_tokens, retry=index > 0,
                                    shared_work_id=shared_work.work_id if shared_work is not None else "",
                                )
                            except BudgetExceededError as error:
                                if recovery is not None:
                                    self.breakers.abandon_execution(recovery)
                                return error.result()
                        physical_started = time.perf_counter()
                        try:
                            physical_route = (
                                {**effective_route, "advisory_model": candidate_model}
                                if advisory_text and not explicit_model else effective_route
                            )
                            with generation_boundary(self.config, source, physical_route):
                                response = request_candidate_backend()
                        except Exception as error:
                            response = {"success": False, "error": str(error), "error_type": type(error).__name__}
                            raise
                        finally:
                            if "response" in locals():
                                try:
                                    finish_execution_observation(
                                        getattr(self, "tuner", None), self.breakers, observed_context, recovery,
                                        response, (time.perf_counter() - physical_started) * 1000,
                                        physical_id=f"{shared_work.work_id if shared_work is not None else physical_request_id}:{index}",
                                        scheduler_timing=current_execution_timing(),
                                    )
                                except Exception:
                                    logger.debug("Execution observation could not be persisted", exc_info=True)
                        if ticket is not None:
                            confirmed = bool(_backend_completion_metadata(response)) and not any(
                                response.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")
                            ) and not response.get("_lah_retry_count")
                            ticket.complete(input_tokens=measured_usage(response, "prompt_eval_count"),
                                            output_tokens=measured_usage(response, "eval_count"), confirmed=confirmed)
                        return response

                    admission = getattr(self, "inference_admission", None)
                    if callable(admission):
                        # Recheck at backend handoff; scheduler delay can stale the
                        # earlier mode snapshot. Do not hold the mode lock over I/O.
                        with admission(admission_action) as rejection:
                            if rejection is not None:
                                if rejection.get("code") == "operational_mode_blocked":
                                    rejection_mode = OperationalModeSnapshot(
                                        str(rejection.get("operational_mode") or "maintenance"),
                                        int(rejection.get("operational_mode_revision", 0) or 0),
                                        None,
                                        bool(rejection.get("operational_mode_degraded", False)),
                                    )
                                    mode_rejection = operational_mode_gate_error(
                                        rejection_mode, admission_action,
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
                        mode_rejection = operational_mode_gate_error(mode, admission_action)
                        if mode_rejection is not None:
                            mode_pause_result = mode_rejection
                            return mode_rejection
                        response = request_candidate()
                    if response.get("error_code") in {"execution_budget_exceeded", "model_task_not_qualified"}:
                        return response
                    interrupted = unresolved_result(response, candidate_model)
                    if interrupted is not None:
                        return interrupted
                    if (cancel_event is not None and cancel_event.is_set()) or response.get("preempted") is True:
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
                                "_lah_repetition_loop_detected",
                            ) if type(response.get(key)) is bool},
                        }
                    if "error" in response:
                        retryable = is_retryable_local_backend_error(response["error"])
                        return {
                            "success": False, "error": response["error"], "model": candidate_model,
                            "retryable": retryable, "terminal": not retryable,
                            "error_code": "local_backend_transport" if retryable else "local_model_error",
                            "_lah_retry_count": int(response.get("_lah_retry_count", 0) or 0),
                            "_lah_partial_response": bool(response.get("_lah_partial_response")) and not completed_repetition(response),
                            "_lah_repetition_loop_detected": response.get("_lah_repetition_loop_detected") is True,
                            "outcome_unknown": bool(response.get("outcome_unknown")),
                            "cleanup_unconfirmed": bool(response.get("cleanup_unconfirmed")),
                            "context_recovery": response.get("context_recovery"),
                            **_backend_completion_metadata(response),
                        }
                    raw_text = response.get("response", "")
                    clean_text, parsed_thinking = (raw_text, "") if raw_mode else postprocess_model_output(raw_text, role=role)
                    thinking = response.get("thinking") or parsed_thinking
                    if response.get("done_reason") == "length":
                        return {"success": False, "error": "local model output reached its token limit",
                                "error_code": "model_output_truncated", "model": candidate_model,
                                "status_code": 422,
                                "requested_model": requested_model, "text": clean_text,
                                "output_truncated": True, "stop_reason": "length",
                                "final_response_produced": bool(clean_text.strip()), "final_response_status": "truncated",
                                "terminal": True, "retryable": False, "_cacheable": False,
                                **({"_lah_backend_completed": True} if response.get("done") is True else {})}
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
                    return {
                        "success": True, "model": candidate_model, "requested_model": requested_model,
                        "text": clean_text, "thinking": thinking,
                        "final_response_produced": True,
                        "final_response_status": "produced",
                        "load_duration_ns": response.get("load_duration", 0), "eval_count": response.get("eval_count", 0),
                        "prompt_eval_count": response.get("prompt_eval_count", 0),
                        "backend_eval_count": measured_usage(response, "eval_count"),
                        "backend_prompt_eval_count": measured_usage(response, "prompt_eval_count"),
                        "prompt_eval_duration_ns": response.get("prompt_eval_duration", 0),
                        "eval_duration_ns": response.get("eval_duration", 0), "total_duration_ns": response.get("total_duration", 0),
                        "_lah_retry_count": int(response.get("_lah_retry_count", 0) or 0),
                        "execution_profile": candidate_profile.cache_scope(),
                        **({"context_recovery": response["context_recovery"]} if response.get("context_recovery") is not None else {}),
                        "_lah_provider": response.get("_lah_provider", "ollama"),
                        "_lah_cache_origin": "ollama", "fallback_used": candidate_model != requested_model,
                        "_cacheable": candidate_model == requested_model and not response.get("context_recovery"),
                    }

                try:
                    scheduler_options = {"background": True} if source.startswith("preprocess:") else {}
                    scheduled_context = execution_context(
                        self.config, self.runtime, qualification if candidate == requested_model else None,
                        base_payload, input_tokens=model_input_tokens(base_payload), output_tokens=max_tokens,
                        load_state="cold",
                    )
                    estimate = admit_execution_estimate(
                        getattr(self, "tuner", None), scheduled_context,
                        remaining_seconds=max(0.0, request_deadline - time.monotonic()),
                    )
                    if not estimate["success"]:
                        return estimate
                    scheduler_options.update(estimate["scheduler_options"])
                    if candidate == requested_model and qualification is not None and qualification.get("device_kind") == "cpu":
                        performance = qualification.get("performance", {})
                        scheduler_options["execution_resource"] = {
                            **{key: qualification[key] for key in ("device_kind", "provider", "model", "qualification_id",
                                                                  "model_digest", "device", "runtime_version", "execution_settings_hash")},
                            "required_memory_bytes": performance.get("peak_ram_bytes") or performance.get("peak_memory_bytes"),
                            "cpu_threads": base_payload.get("options", {}).get("num_thread"),
                            "payload": base_payload,
                        }
                    result = self.scheduler.submit(
                        candidate, source=source if index == 0 else f"{source}:fallback", execute=run, priority=priority,
                        wait_timeout=max(0.05, request_deadline - time.monotonic()),
                        cancel_event=cancel_event, **scheduler_options,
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
                    else:
                        result = {
                            "success": False, "error": "model worker cleanup unconfirmed after cancellation",
                            "error_code": "scheduler_cleanup_unconfirmed", "model": candidate,
                            "cleanup_unconfirmed": True, "outcome_unknown": True,
                            "terminal": True, "retryable": False,
                        }
                except TimeoutError as exc:
                    draining = getattr(exc, "job", None)
                    if shared_work is not None and getattr(draining, "done", None) is not None:
                        shared_work.retain_until(draining.done)
                    timeout_error = True
                    retryable_error = True
                    cancel_event.set()
                    result = {
                        "success": False,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                        "model": candidate,
                        "terminal": False,
                        "retryable": True,
                        "error_code": str(getattr(exc, "error_code", "model_request_timeout")),
                    }
                    job_id = getattr(exc, "job_id", None)
                    if job_id is not None:
                        result["scheduler_job_id"] = int(job_id)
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
                        error_code = "local_backend_transport" if retryable else "local_model_error"
                    result = {
                        "success": False, "error": str(exc), "error_type": type(exc).__name__, "model": candidate,
                        "retryable": bool(retryable), "terminal": not bool(retryable),
                        "error_code": str(error_code),
                    }
                    if getattr(exc, "admission", None):
                        result["admission"] = exc.admission
                if mode_pause_result is not None:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    return mode_pause_result
                if result.get("error_code") in {"execution_budget_exceeded", "model_task_not_qualified", "execution_estimate_exceeds_deadline", "execution_scope_blocked"}:
                    if probe_generation is not None:
                        self.breakers.abandon_probe(breaker_key, probe_generation=probe_generation)
                    return result
                interrupted = unresolved_result(result, candidate)
                if interrupted is not None:
                    self.breakers.failure(breaker_key, probe_generation=probe_generation)
                    attempt_failures.append({"error": str(interrupted["error"]),
                                             "error_type": "model_attempt_interrupted", "error_code": "model_attempt_interrupted",
                                             "retryable": False})
                    self.telemetry.record_stage(action=source, stage="model_attempt", model=candidate,
                                                success=False, degraded=index > 0, error_type="model_attempt_interrupted")
                    record_attempt_failures(recovered=False)
                    return interrupted
                retryable_error = retryable_error or bool(result.get("retryable", False))
                if result.get("output_truncated") is True:
                    self.breakers.success(breaker_key, probe_generation=probe_generation)
                    self.telemetry.record_stage(action=source, stage="model_attempt", model=candidate,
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
                    if safe_completed_preprocess:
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
                    self.breakers.success(breaker_key, probe_generation=probe_generation)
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
                self.breakers.failure(breaker_key, probe_generation=probe_generation)
                attempt_error = str(result.get("error", "failed"))
                attempt_retries = int(result.get("_lah_retry_count", 0) or 0)
                self.telemetry.record_stage(action=source, stage="model_attempt", model=candidate, success=False, degraded=index > 0, retry_count=attempt_retries, error_type="model_attempt_failed")
                attempt_failures.append({
                    "model": candidate,
                    "error": attempt_error,
                    "error_type": str(result.get("error_type", "")),
                    "error_code": str(result.get("error_code", "")),
                    "retryable": bool(result.get("retryable", True)),
                    "_lah_backend_completed": result.get("_lah_backend_completed") is True,
                    "_lah_repetition_loop_detected": repetition_loop,
                    **{key: result[key] for key in (
                        "timed_out", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response", "terminal",
                    ) if type(result.get(key)) is bool},
                    "admission": result.get("admission") if isinstance(result.get("admission"), dict) else {},
                    **{key: result[key] for key in ("scheduler_job_id", "scheduler_state") if key in result},
                })
                errors.append(f"{candidate}: {attempt_error}")
                if timeout_error:
                    break

            if work_budget_exhausted:
                record_attempt_failures(recovered=False)
                return {
                    "success": False, "error": "; ".join(errors), "model": requested_model,
                    "error_code": "work_model_call_budget_exhausted", "terminal": True,
                    "retryable": False, "_cacheable": False,
                }

            # Same exact prompt may be served stale only as a resilience fallback.
            if use_cache and not execution_scope["independent_assessment"] and not preempted_error and not cancel_requested and not timeout_error and bool(resilience.get("serve_stale_on_error", True)):
                stale = self.stale_generation_cache.get(cache_key)
                if isinstance(stale, dict):
                    reused = copy.deepcopy(stale)
                    reused["_lah_cache_origin"] = "stale"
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
                for key in (
                    "preempted", "timed_out", "outcome_unknown", "cleanup_unconfirmed", "in_progress",
                    "_lah_partial_response", "terminal",
                ):
                    if key in last_failure:
                        failure[key] = last_failure[key]
                last_admission = last_failure.get("admission", {})
                for key in ("state", "reason"):
                    value = last_admission.get(key)
                    if isinstance(value, str) and value and len(value) <= 80 and all(c.isalnum() or c == "_" for c in value):
                        failure[f"last_admission_{key}"] = value
                if "last_admission_state" in failure or "last_admission_reason" in failure:
                    failure["last_admission_model"] = last_failure["model"]
            if retryable_error:
                failure.update({"terminal": False, "retryable": True})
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
            nonlocal semantic_score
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
                semantic, semantic_score = self.semantic_cache.get(semantic_scope, semantic_query)
                if isinstance(semantic, dict):
                    reused = copy.deepcopy(semantic)
                    reused["_lah_cache_origin"] = "semantic"
                    reused["_lah_semantic_similarity"] = semantic_score
                    return unresolved_result(reused) or reused
                result = compute_inner()
                if allow_semantic_cache and isinstance(result, dict) and result.get("success", "error" not in result) and not result.get("fallback_used", False) and result.get("_cacheable", True) and not result.get("context_recovery"):
                    clean = {k: v for k, v in result.items() if not str(k).startswith("_lah_")}
                    try:
                        self.semantic_cache.set(semantic_scope, semantic_query, clean)
                    except (OSError, sqlite3.Error, ValueError) as cache_exc:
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
                        physical=False, shared_work_id=work.work_id,
                    )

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
                    return result

            raw, cache_hit, coalesced = shared_cache(
                cache_key, compute_shared,
                work_timeout_seconds=float(physical_budget.limits["timeout_seconds"]),
                subscriber_timeout_seconds=parent_deadline.remaining_seconds if parent_deadline is not None else request_timeout,
                cancel_event=request_cancel_event, on_subscribe=subscribe,
            )
            if logical_ticket is not None:
                logical_ticket.complete(output_tokens=measured_usage(raw, "backend_eval_count"),
                                        input_tokens=measured_usage(raw, "backend_prompt_eval_count"),
                                        confirmed=raw.get("success") is True)
        else:
            raw, cache_hit, coalesced = _generation_cache_dispatch(
                self.generation_cache, cache_key, compute, compute_inner,
                use_cache=use_cache and not independent, request_cancel_event=request_cancel_event,
                wait_timeout_seconds=parent_deadline.remaining_seconds if parent_deadline is not None else None,
            )
        if mode_pause_result is not None:
            return mode_pause_result
        raw = unresolved_result(raw) or raw
        uncertain = isinstance(raw, dict) and any(
            raw.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response")
        )
        if parent_deadline is not None and not uncertain:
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

        if use_cache and not independent and isinstance(raw, dict) and raw.get("success", "error" not in raw) and origin != "stale" and not raw.get("fallback_used", False) and not raw.get("context_recovery") and raw.get("final_response_produced", True):
            clean_stale = {k: v for k, v in raw.items() if not str(k).startswith("_lah_")}
            try:
                self.stale_generation_cache.set(cache_key, clean_stale)
            except (OSError, sqlite3.Error, ValueError) as cache_exc:
                logger.debug(
                    "Stale generation cache write skipped (%s)",
                    type(cache_exc).__name__,
                )

        result = copy.deepcopy(raw)
        queue_wait_ms = float(result.get("_lah_scheduler_queue_wait_ms", 0) or 0) if cache_layer == "ollama" else 0.0
        service_ms = float(result.get("_lah_scheduler_service_ms", 0) or 0) if cache_layer == "ollama" else 0.0
        retry_count = int(result.get("_lah_retry_count", 0) or 0) if cache_layer == "ollama" else 0
        for internal_key in ["_lah_cache_origin", "_lah_semantic_similarity", "_lah_scheduler_queue_wait_ms", "_lah_scheduler_service_ms", "_lah_scheduler_background", "_lah_retry_count"]:
            result.pop(internal_key, None)
        # Preserve semantic/stale provenance when another caller shared the result.
        effective_cache_hit = cache_hit or origin in {"semantic", "stale"}
        decision_reason = "cache_disabled" if not use_cache else cache_decision_reason(
            cache_layer, semantic_query=semantic_query, semantic_miss_reason=semantic_miss_reason,
        )
        self.telemetry.record_stage(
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
        if qualification is not None:
            if preferred_model != model:
                result["preferred_model"] = preferred_model
            result["qualification_id"] = qualification["qualification_id"]
            result["strategy"] = admitted["strategy"]
        result["prompt_budget"] = {
            "estimated_tokens": prepared.estimated_tokens, "original_estimated_tokens": prepared.original_tokens,
            "truncated": prepared.truncated,
        }

        full_text = str(result.get("text", ""))
        full_output_tokens = estimate_tokens(full_text)
        provider_usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        try:
            cache_read_tokens = max(0, int(
                result.get("cache_read_tokens", provider_usage.get("cache_read_tokens", 0)) or 0
            ))
        except (TypeError, ValueError, OverflowError):
            cache_read_tokens = 0
        if (not internal) and bool(saving.get("compact_responses", True)):
            result = self.artifacts.compact(result, kind=source)
        result["latency"] = {
            "queue_wait_ms": round(max(0.0, queue_wait_ms), 1),
            "service_ms": round(max(0.0, service_ms), 1),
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
        self.telemetry.record(
            action=source, model=str(result.get("model", model)), cache_hit=effective_cache_hit, coalesced=coalesced,
            cache_layer=cache_layer, input_tokens=prepared.estimated_tokens,
            cache_read_tokens=cache_read_tokens, output_tokens=full_output_tokens,
            task_type=source.split(":", 1)[1] if source.startswith("delegate:") else source.split(":", 1)[0],
            avoided_cloud_tokens=max(0, int(measured_cloud_context_tokens)) + compact_saved,
            duration_ms=(time.perf_counter() - started) * 1000, queue_wait_ms=queue_wait_ms, service_ms=service_ms,
            load_duration_ms=float(result.get("load_duration_ns", 0) or 0) / 1_000_000,
            success=success, fallback_used=bool(result.get("fallback_used", False)), retry_count=retry_count,
            degraded=bool(result.get("stale_fallback", False) or result.get("fallback_used", False)), error_type=error_type,
        )
        if not success:
            self.telemetry.record_error(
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
        if not self.conversations.complete(conversation.conversation_id, prompt, str(result.get("text", ""))):
            return self._conversation_error(
                conversation.conversation_id,
                "conversation expired or was lost while model was running",
            )
        result["conversation_id"] = conversation.conversation_id
        result["route"] = dict(route)
        return result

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

