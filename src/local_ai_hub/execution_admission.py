"""Adapters for the shared planner and request budget at inference boundaries."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import json
import time
from typing import Any, Callable, Iterator

from .budget import estimate_tokens
from .model_capability_matrix import load_execution_manifest
from .request_budget import (
    BudgetExceededError, ExecutionBudget, ScopedExecutionBudget, current_execution_budget, execution_budget_scope,
)
from .monotonic_deadline import DeadlineExceededError

_TRANSPORT_POLICY: ContextVar[tuple[Mapping[str, Any], str, Mapping[str, Any]] | None] = ContextVar(
    "qualified_transport_policy", default=None,
)
_QUALIFICATION_TRANSPORT: ContextVar[tuple[str, str | None, str, str, Callable[[Any], bool] | None] | None] = ContextVar(
    "explicit_qualification_transport", default=None,
)


def _qualification_payload_identity(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps({key: value for key, value in payload.items()
                                     if key not in {"stream", "keep_alive"}}, sort_keys=True,
                                    ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@contextmanager
def qualification_boundary(config: Mapping[str, Any], *, endpoint: str,
                           payload: Mapping[str, Any], provider: str | None = None,
                           provider_authority: Callable[[Any], bool] | None = None) -> Iterator[None]:
    """Allow one reserved payload from an explicit offline evaluation owner.

    A client flag cannot establish this context. Another provider, model,
    payload or ledger cannot inherit it, and results still need independent
    review before they establish a model's qualification.
    """
    del config
    budget = current_execution_budget()
    if budget is None or endpoint not in {"/api/generate", "/api/chat"}:
        raise ValueError("explicit qualification requires a bounded physical reservation")
    budget.check("explicit qualification")
    if budget.snapshot()["usage"]["physical_calls"] < 1:
        raise ValueError("explicit qualification requires a physical reservation")
    token = _QUALIFICATION_TRANSPORT.set((endpoint, provider, _qualification_payload_identity(payload), budget.budget_id, provider_authority))
    try:
        yield
    finally:
        _QUALIFICATION_TRANSPORT.reset(token)


def qualification_transport_active() -> bool:
    """Only explicit evaluation needs a physical identity at dispatch."""
    return _QUALIFICATION_TRANSPORT.get() is not None


def _pure_model_load(endpoint: str, payload: Mapping[str, Any]) -> bool:
    if endpoint != "/api/generate" or set(payload) - {"model", "prompt", "stream", "keep_alive", "options"}:
        return False
    options = payload.get("options", {})
    return (isinstance(payload.get("model"), str) and bool(payload["model"].strip())
            and payload.get("prompt") == "" and isinstance(options, Mapping)
            and type(options.get("num_predict")) is int and options["num_predict"] == 0)


def explicit_ollama_qualification_matches(endpoint: str, payload: Mapping[str, Any]) -> bool:
    """Recognize only a server-owned, already-reserved explicit Ollama evaluation.

    This is not transport admission: the existing admit_transport check still
    validates the exact provider, budget, payload, and optional owner authority.
    Pure model-load requests never have this exception.
    """
    evaluation = _QUALIFICATION_TRANSPORT.get()
    budget = current_execution_budget()
    if evaluation is None or budget is None or _pure_model_load(endpoint, payload):
        return False
    expected_endpoint, provider, expected_payload, budget_id, _authority = evaluation
    if endpoint != expected_endpoint or provider != "ollama" or budget.budget_id != budget_id:
        return False
    try:
        return _qualification_payload_identity(payload) == expected_payload
    except (TypeError, ValueError):
        return False


def explicit_evaluation_request(
    runtime: Any,
    payload: Mapping[str, Any],
    *,
    on_delta: Any = None,
    on_request_attempt: Any = None,
    context_budget_factor: float = 1.0,
    vram_free_mb: int | None = None,
    native_benchmark_context: int | None = None,
    native_benchmark_provider: str | None = None,
    native_benchmark_authority: Callable[[Any], bool] | None = None,
) -> dict[str, Any]:
    """Execute one opted-in benchmark attempt under its existing request ledger.

    Ordinary generation never calls this helper. Hardware/suite measurements do
    not create quality receipts or bypass the scheduler's resource ownership.
    """
    budget = current_execution_budget()
    if budget is None:
        return {"success": False, "error": "Explicit evaluation requires a request budget",
                "error_code": "invalid_execution_budget", "terminal": True, "retryable": False,
                "operation_not_started": True}
    model = payload.get("model")
    output = payload.get("options", {}).get("num_predict")
    if not isinstance(model, str) or not model or type(output) is not int or output < 1:
        raise ValueError("evaluation requires an explicit model and finite positive output limit")
    try:
        from .model_policy import resource_device_for_model
        applied, profile = runtime.model_policy.apply_payload(
            model, dict(payload), role="benchmark", task_strategy="generic", input_tokens=model_input_tokens(payload),
            output_tokens=output, preserve_explicit_think=True,
            context_budget_factor=context_budget_factor,
            vram_free_mb=vram_free_mb, resource_device=resource_device_for_model(runtime, model),
            **({"resident_context_tokens": native_benchmark_context,
                "native_benchmark_context": native_benchmark_context} if native_benchmark_context is not None else {}))
        if native_benchmark_context is not None and (
            native_benchmark_provider not in {"magnitude", "basalt-cuda"}
            or not callable(native_benchmark_authority) or not native_benchmark_authority(runtime)
            or payload["options"].get("num_ctx") != native_benchmark_context
            or applied["options"].get("num_ctx") != native_benchmark_context
        ):
            return {"success": False, "error": "Exact native benchmark context exceeds the active policy",
                    "error_code": "benchmark_context_unavailable", "terminal": True, "retryable": False,
                    "operation_not_started": True, "request_not_sent": True}
        if model_input_tokens(applied) > profile.prompt_budget_tokens:
            return capability_rejection("The complete evaluation input exceeds the active context.")
        ticket = budget.reserve(model, model_input_tokens(applied), output)
    except BudgetExceededError as exc:
        return {**exc.result(), "operation_not_started": True, "request_not_sent": True}
    except Exception as exc:
        return {"success": False, "error": f"Evaluation admission failed: {type(exc).__name__}",
                "error_code": "evaluation_admission_failed", "terminal": True,
                "retryable": False, "operation_not_started": True, "request_not_sent": True}
    from .client import CURRENT_REQUEST_CANCEL_EVENT
    from .async_jobs import current_job_should_stop
    cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    with qualification_boundary(getattr(runtime, "config", {}), endpoint="/api/generate", payload=applied,
                                provider=native_benchmark_provider, provider_authority=native_benchmark_authority):
        request_kwargs = {
            "timeout": budget.deadline.remaining_seconds,
            "deadline": budget.deadline.deadline,
            "should_stop": lambda: bool((cancel is not None and cancel.is_set()) or current_job_should_stop()),
        }
        if (callable(on_request_attempt)
                and getattr(runtime, "_supports_http_attempt_telemetry", False) is True):
            request_kwargs["on_request_attempt"] = on_request_attempt
        result = runtime.request_stream(
            "/api/generate", applied, on_delta or (lambda _value: None),
            **request_kwargs)
    if not isinstance(result, dict):
        raise TypeError("generation response must be a mapping")
    ticket.complete(input_tokens=measured_usage(result, "prompt_eval_count"),
                    output_tokens=measured_usage(result, "eval_count"),
                    confirmed=result.get("done") is True and not result.get("_lah_retry_count") and not any(
                        result.get(key) for key in ("outcome_unknown", "in_progress", "cleanup_unconfirmed")))
    return result


def model_input_tokens(payload: Mapping[str, Any]) -> int:
    """Estimate tokens over the complete packed input; settle actual usage later."""
    if isinstance(payload.get("messages"), list):
        # Ollama transports images as base64 alongside message text. Encoded
        # bytes are not text tokens; the backend handles image tokenization.
        messages = [
            {**message, "images": ["<image>"] * len(message["images"])}
            if isinstance(message, Mapping) and isinstance(message.get("images"), list)
            else message
            for message in payload["messages"]
        ]
        total = estimate_tokens(json.dumps(messages, ensure_ascii=False)) + 32
        if isinstance(payload.get("system"), str) and payload["system"]:
            total += estimate_tokens(payload["system"])
    else:
        total = estimate_tokens(str(payload.get("system", ""))) + estimate_tokens(str(payload.get("prompt", ""))) + 32
    for field in ("format", "tools"):
        if payload.get(field) is not None:
            total += estimate_tokens(json.dumps(payload[field], ensure_ascii=False))
    return total


def measured_usage(result: Mapping[str, Any], field: str) -> int | None:
    value = result.get(field)
    return value if type(value) is int and value >= 0 else None


def advisory_text_generation(source: str, route: Mapping[str, Any]) -> bool:
    """Advisory text stages can use their configured model without a quality score."""
    task_type = route.get("task_type")
    if source.startswith("delegate:"):
        source_task_type = source.partition(":")[2]
        return (
            source_task_type in {"general", "reasoning", "review", "code"}
            and task_type == source_task_type
            and isinstance(route.get("model"), str) and bool(route["model"])
            and route.get("advisory_model") == route.get("model")
            and route.get("local_only") is True
            and not any(route.get(key) for key in ("qualification", "task_kind", "purpose"))
        )
    if source == "second-opinion":
        return (
            task_type in {"general", "reasoning", "review", "code"}
            and isinstance(route.get("model"), str) and bool(route["model"])
            and route.get("advisory_model") == route.get("model")
            and route.get("local_only") is True
            and not any(route.get(key) for key in ("qualification", "task_kind", "purpose"))
        )
    if source.startswith("assist:"):
        kind = source.partition(":")[2]
        return (
            kind in {"classify", "extract", "summarize"}
            and route.get("task_kind") == kind
            and isinstance(route.get("purpose"), str) and bool(route["purpose"])
            and isinstance(route.get("model"), str) and bool(route["model"])
            and route.get("advisory_model") == route.get("model")
            and route.get("local_only") is True
            and not route.get("qualification")
        )
    if source == "speculative-draft":
        return (
            route.get("task_type") == "code"
            and route.get("purpose") == "local_ai_task.speculative_draft"
            and isinstance(route.get("model"), str) and bool(route["model"])
            and route.get("advisory_model") == route.get("model")
            and route.get("local_only") is True
            and not any(route.get(key) for key in ("qualification", "task_kind"))
        )
    code_purpose = {"complete_code": "complete_code", "scaffold": "scaffold"}.get(source)
    if code_purpose is not None:
        return (
            route.get("task_kind") == "code_generation"
            and route.get("purpose") == code_purpose
            and route.get("domain") == "code"
            and isinstance(route.get("language"), str) and bool(route["language"])
            and route.get("prompt_contract") in (
                ("qwen-fim-v1", "code-insertion-v1") if source == "complete_code" else ("code-scaffold-v1",)
            )
            and route.get("recipe_version") == "direct-v1"
            and isinstance(route.get("advisory_model"), str) and bool(route["advisory_model"])
            and route.get("local_only") is True
            and not route.get("qualification")
        )
    return (
        source in {
            "pipeline:explorer", "pipeline:explorer-fallback", "pipeline:worker",
            "pipeline:worker-refine", "pipeline:critic", "delegate:reasoning",
        }
        and route.get("modality", "text") == "text"
        and route.get("recipe_version", "direct-v1") == "direct-v1"
        and not any(route.get(key) for key in ("qualification", "task_kind", "purpose"))
    )


def advisory_local_vision_generation(source: str, route: Mapping[str, Any]) -> bool:
    """Allow the bounded vision operation without a performance-evaluation receipt."""
    model = route.get("model")
    return (
        source == "vision"
        and route.get("modality") == "vision"
        and route.get("local_only") is True
        and isinstance(model, str) and bool(model)
        and route.get("advisory_model") == model
        and type(route.get("image_count")) is int
        and route["image_count"] > 0
    )


@contextmanager
def generation_boundary(config: Mapping[str, Any], source: str, route: Mapping[str, Any] | None = None) -> Iterator[None]:
    """Carry the admitted task to the final physical provider and retry boundary."""
    token = _TRANSPORT_POLICY.set((config, source, dict(route or {})))
    try:
        yield
    finally:
        _TRANSPORT_POLICY.reset(token)


def admit_transport(runtime: Any, endpoint: str, payload: Mapping[str, Any], *,
                    provider: str, device_kind: str = "") -> dict[str, Any] | None:
    policy = _TRANSPORT_POLICY.get()
    if endpoint not in {"/api/generate", "/api/chat"}:
        return None
    if provider == "ollama" and _pure_model_load(endpoint, payload):
        return None
    def reject(code: str, message: str) -> dict[str, Any]:
        return {"success": False, "complete": False, "error_code": code, "error": message,
                "operation_not_started": True, "terminal": True, "retryable": False}

    # Qualification reserves an exact physical attempt; it does not change the
    # route's data-sharing policy. Enforce local-only against the final provider
    # before allowing the reserved-attempt shortcut below.
    if policy is not None:
        _config, _source, route = policy
        if route.get("local_only") is True:
            basalt = getattr(runtime, "basalt", None)
            owns_basalt = (provider == "basalt-cuda" and basalt is not None
                           and basalt.supports(str(payload.get("model", ""))))
            magnitude = getattr(runtime, "magnitude", None)
            owns_magnitude = (provider == "magnitude" and magnitude is not None
                              and magnitude.supports(str(payload.get("model", ""))))
            if not (provider == "ollama" or provider.startswith("llama.cpp") or owns_basalt or owns_magnitude):
                return reject("external_dispatch_not_allowed", "This operation is configured for the local inference backend.")

    evaluation = _QUALIFICATION_TRANSPORT.get()
    budget = current_execution_budget()
    if evaluation is not None and budget is not None:
        expected_endpoint, expected_provider, expected_payload, expected_budget, provider_authority = evaluation
        if (endpoint == expected_endpoint and _qualification_payload_identity(payload) == expected_payload
                and budget.budget_id == expected_budget):
            budget.check("explicit qualification transport")
            if provider_authority is not None and not provider_authority(runtime):
                return capability_rejection("The admitted native benchmark owner changed before dispatch.")
            if expected_provider is None:
                # The runtime selects its actual configured backend inside this
                # adapter. Pin that first physical identity, then require it for
                # every later admission under the same evaluation scope.
                _QUALIFICATION_TRANSPORT.set((endpoint, provider, expected_payload, expected_budget, provider_authority))
                return None
            if provider == expected_provider:
                return None
        return capability_rejection("An evaluation cannot change its reserved payload or provider.")
    if policy is None:
        config = getattr(runtime, "config", {})
        if isinstance(config, Mapping) and installed_policy(config):
            return {
                "success": False, "complete": False, "incomplete": True,
                "error_code": "execution_scope_missing",
                "error": "Installed inference must enter through a Hub-owned execution scope.",
                "operation_not_started": True, "terminal": True, "retryable": False,
                "next_action": "Start the request through the configured Hub service.",
            }
        return None
    _config, source, route = policy

    basalt = getattr(runtime, "basalt", None)
    owns_basalt = (provider == "basalt-cuda" and basalt is not None
                    and basalt.supports(str(payload.get("model", ""))))
    if source == "context-relevance":
        from .monotonic_deadline import current_resident_relevance_deadline
        deadline = current_resident_relevance_deadline()
        # Resident-only work needs a fresh inventory. Ordinary dispatch checks
        # worker readiness and identity at the provider, without another health read.
        if deadline is not None and (deadline.is_expired or not owns_basalt or basalt is None
                or not basalt.ready_for_model(str(payload.get("model", "")))):
            return {**reject("resident_basalt_unavailable", "Exact resident Basalt is unavailable."),
                    "request_not_sent": True}
    if (advisory_local_vision_generation(source, route)
            and endpoint == "/api/generate" and not payload.get("tools")):
        if payload.get("model") != route["model"]:
            return reject("model_route_mismatch", "The selected vision model does not match the physical request.")
        images = payload.get("images")
        if (not isinstance(images, list) or len(images) != route["image_count"]
                or any(not isinstance(image, str) or not image for image in images)):
            return reject("vision_input_changed", "The selected image set changed before provider dispatch.")
        options = payload.get("options", {})
        context = options.get("num_ctx") if isinstance(options, Mapping) else None
        output = options.get("num_predict") if isinstance(options, Mapping) else None
        if budget is None or budget.snapshot()["usage"]["physical_calls"] < 1:
            return reject("invalid_execution_budget", "Local vision inference needs a reserved request budget.")
        budget.check("bounded local vision inference")
        if type(context) is not int or type(output) is not int or output < 1 or model_input_tokens(payload) + output > context:
            return reject("context_budget_exceeded", "Vision prompt and output do not fit the active model context.")
        return None
    expected_model = route.get("model") if route.get("model_override") is True else route.get("advisory_model")
    if isinstance(expected_model, str) and payload.get("model") != expected_model:
        return reject("model_route_mismatch", "The selected model does not match the configured request route.")
    options = payload.get("options", {})
    context = options.get("num_ctx") if isinstance(options, Mapping) else None
    output = options.get("num_predict") if isinstance(options, Mapping) else None
    if context is not None and (type(context) is not int or context < 1):
        return reject("invalid_model_context", "The model context must be a positive integer.")
    if output is not None and (type(output) is not int or output < 1):
        return reject("invalid_output_budget", "The requested output must be a positive integer.")
    if context is not None and output is not None and model_input_tokens(payload) + output > context:
        from .model_policy import explicit_basalt_context_limit
        # Native fit-max-tokens uses the real tokenizer; a positive output ceiling
        # is not an entitlement to exceed the fixed context or ledger.
        native_fit = (source.startswith("proxy:") and owns_basalt
                      and context == explicit_basalt_context_limit(runtime, str(payload.get("model", "")), context)
                      and model_input_tokens(payload) < context and output <= context)
        if not native_fit:
            return reject("context_budget_exceeded", "Input and output do not fit the active model context.")
    if budget is not None:
        budget.check("local inference")
    return None


def _native_proxy_budget_config(config: Mapping[str, Any], runtime: Any, payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """Widen inherited defaults only for the exact measured native route."""
    from .model_policy import explicit_basalt_context_limit, explicit_mini_context_limit
    model = payload.get("model")
    if not isinstance(model, str):
        return config
    options = payload.get("options", {})
    requested = options.get("num_ctx") if isinstance(options, Mapping) else None
    output_fit_limit = explicit_basalt_context_limit(runtime, model, requested)
    limit = output_fit_limit or explicit_mini_context_limit(runtime, model, requested)
    if limit is None:
        return config
    section = config.get("execution_budget", {})
    if not isinstance(section, Mapping) or not isinstance(section.get("limits", {}), Mapping):
        return config  # Normal configuration validation will reject it.
    limits = dict(section.get("limits", {}))
    explicit = config.get("_explicit_execution_budget_limits")
    explicit = set(explicit) if isinstance(explicit, (list, tuple)) else set(limits)
    keys: tuple[str, ...] = ("max_input_tokens_per_call", "max_input_tokens")
    if output_fit_limit is not None:
        keys += ("max_output_tokens",)
    for key in keys:
        if key not in explicit:
            limits[key] = max(limit, limits.get(key, 0))
    return {**config, "execution_budget": {**section, "limits": limits}}


def request_budgeted(function: Callable[..., Any]) -> Callable[..., Any]:
    """Share one server-owned ledger through nested SDK/HTTP/MCP service calls."""
    if getattr(function, "_request_budget_wrapped", False):
        return function
    from inspect import signature

    parameters = signature(function)

    @wraps(function)
    def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        started_monotonic, started_wall = time.monotonic(), time.time()
        # Portable source builders and isolated mixins have no resolved runtime.
        # LocalAIServices always resolves this marker during construction.
        config = getattr(self, "config", {})
        config = config if isinstance(config, Mapping) else {}
        budget = current_execution_budget()
        payload = args[0] if args and isinstance(args[0], Mapping) else kwargs.get("args", {})
        if not isinstance(payload, Mapping):
            payload = {}
        native_proxy_action = None
        if function.__module__ == "local_ai_hub.service_commands" and function.__name__ == "proxy_request":
            supplied = parameters.bind_partial(self, *args, **kwargs).arguments
            proxy_payload = supplied.get("payload")
            if isinstance(proxy_payload, Mapping):
                payload = proxy_payload
                endpoint = supplied.get("endpoint")
                if endpoint in {"/api/chat", "/api/generate"} and not _pure_model_load(endpoint, payload):
                    native_proxy_action = "chat" if endpoint == "/api/chat" else "generate"
                    options = payload.get("options")
                    if isinstance(options, Mapping) and type(options.get("num_predict")) is int and options["num_predict"] > 0:
                        payload = {**payload, "max_tokens": options["num_predict"]}
        if budget is None and "max_tokens" in parameters.parameters and "max_tokens" not in payload:
            # Direct generation calls can pass the output ceiling positionally
            # instead of using a request object.
            supplied_tokens = parameters.bind_partial(self, *args, **kwargs).arguments.get("max_tokens")
            if supplied_tokens is not None:
                payload = {**payload, "max_tokens": supplied_tokens}
        if budget is None and function.__module__ == "local_ai_hub.tool_agent" and function.__name__ == "run_profile":
            supplied = parameters.bind_partial(self, *args, **kwargs).arguments
            payload = {**payload, "profile": supplied.get("profile_name"), "root": supplied.get("root")}
        if budget is None and function.__module__ == "local_ai_hub.benchmark" and function.__name__ == "run":
            supplied = parameters.bind_partial(self, *args, **kwargs).arguments
            if "num_tokens" in supplied:
                payload = {**payload, "max_tokens": supplied["num_tokens"]}
        if "execution_budget" not in payload and kwargs.get("execution_budget") is not None:
            payload = {**payload, "execution_budget": kwargs["execution_budget"]}
        report_budget = payload.get("execution_budget") is not None
        if (not installed_policy(config) and budget is None
                and payload.get("execution_budget") is None):
            return function(self, *args, **kwargs)
        try:
            workflow = function.__name__ if function.__name__ in {
                "delegate", "reason", "review", "second_opinion", "task_scaffold", "review_diff", "vision", "transcribe", "benchmark",
            } else native_proxy_action
            if function.__name__ == "prepare_resident_vision":
                workflow = "resident_vision_prepare"
            # Auxiliary entry points have their own bounded cold-start phases.
            # Nested calls continue to share the enclosing request deadline.
            if (function.__module__, function.__name__) in {
                ("local_ai_hub.embeddings", "encode"),
                ("local_ai_hub.embeddings", "prepare_document_chunking"),
                ("local_ai_hub.service_repository", "embed"),
                ("local_ai_hub.reranker", "rerank"),
                ("local_ai_hub.app_laya_runtime", "evaluate_laya_context_source"),
                ("local_ai_hub.app_laya_runtime", "evaluate_laya_decision"),
            }:
                workflow = ("laya_advice" if function.__module__ == "local_ai_hub.app_laya_runtime"
                            else "auxiliary_inference")
            if function.__module__ == "local_ai_hub.http_post_context" and function.__name__ == "_run_adaptive_context_pack":
                workflow = "context"
            if function.__name__ == "solve_repo":
                workflow = "solve_repo"
            elif function.__name__ == "compress":
                workflow = "compress"
            elif function.__name__ in {"assist", "speculative_draft", "complete_code", "batch_delegate", "continue_conversation"}:
                workflow = function.__name__
            elif function.__name__ == "delegate_repo":
                workflow = "delegate"
            elif function.__name__ == "generate_tests":
                workflow = "generate_tests"
            elif function.__module__ == "local_ai_hub.tool_agent" and function.__name__ == "run":
                workflow = "tool_agent"
            elif function.__module__ == "local_ai_hub.tool_agent" and function.__name__ == "run_profile":
                workflow = "delegate"
            elif function.__module__ == "local_ai_hub.benchmark" and function.__name__ == "run":
                workflow = "hardware_benchmark"
            elif function.__name__ == "delegate_profile":
                workflow = "delegate"
            budget_config = (_native_proxy_budget_config(config, getattr(self, "runtime", None), payload)
                             if native_proxy_action is not None and budget is None
                             and not supplied.get("model_route_requested") else config)
            ordinary_native_direct = (function.__module__ == "local_ai_hub.service_generation"
                                      and function.__name__ == "_generate")
            if budget is None:
                budget = ExecutionBudget.from_request(
                    budget_config, payload, action=workflow, _ordinary_native_direct=ordinary_native_direct)
            elif payload.get("execution_budget") is not None:
                # Validate nested requests against the same server policy. Apply
                # only explicitly requested limits to the shared ledger, retaining
                # its identity, usage, and any already stricter ceilings.
                try:
                    requested_budget = ExecutionBudget.from_request(
                        budget_config, payload, action=workflow, _ordinary_native_direct=ordinary_native_direct)
                except ValueError as error:
                    raise ValueError(f"execution_budget: {error}") from error
                budget = ScopedExecutionBudget(budget, {
                    name: requested_budget.limits[name] for name in payload["execution_budget"]
                }, started_monotonic=started_monotonic, started_wall=started_wall)
            with execution_budget_scope(budget, independent=True):
                budget.check(function.__name__)
                result = function(self, *args, **kwargs)
                if isinstance(result, dict) and report_budget:
                    result.setdefault("execution_budget", budget.snapshot())
                return result
        except BudgetExceededError as error:
            return error.result()
        except DeadlineExceededError as error:
            return {"success": False, "complete": False, "incomplete": True,
                    "error": str(error), "error_code": "request_deadline_exceeded",
                    "terminal": True, "retryable": False,
                    **({"execution_budget": budget.snapshot()} if budget is not None and report_budget else {})}
        except ValueError as error:
            if str(error).startswith(("execution_budget", "server.request_timeout_seconds")):
                return {"success": False, "complete": False, "error": str(error),
                        "error_code": "invalid_execution_budget", "status_code": 400,
                        "terminal": True, "retryable": False, "operation_not_started": True}
            raise
    setattr(wrapped, "_request_budget_wrapped", True)
    return wrapped


def capability_rejection(reason: str, *, decision: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"success": False, "complete": False, "incomplete": True,
            "error_code": "execution_contract_mismatch", "error": reason,
            "terminal": True, "retryable": False, "operation_not_started": True,
            "next_action": "Adjust the request to match the available context, provider, and execution identity.",
            **({"strategy": dict(decision)} if decision is not None else {})}


def installed_policy(config: Mapping[str, Any]) -> bool:
    """Distinguish a resolved installation from a portable source/test catalog."""
    return "_execution_manifest" in config or "_capability_evidence_path" in config


def capability_snapshot(config: Mapping[str, Any], manifest: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """One compact operator projection used by status, desktop and clients."""
    from .features import FeatureSet, evaluation_routes
    from .model_capability_matrix import TASK_ACTIONS
    from .operation_contracts import operation_actions, operation_enabled

    manifest = load_execution_manifest(config) if manifest is None else manifest
    features = FeatureSet({**config, "_execution_manifest": manifest})
    configured_actions = {
        tool: set(operation_actions(tool, features)) if operation_enabled(features, tool) else set()
        for tool in {tool for operations in TASK_ACTIONS.values() for tool, _action in operations}
    }
    configured_kinds = [
        kind for kind, operations in TASK_ACTIONS.items()
        if any(action in configured_actions[tool] for tool, action in operations)
    ]
    for kind, enabled in (
        # Reranking is a mode of search, not a public MCP action.
        ("reranking", features.reranking_enabled and "search" in configured_actions.get("local_ai_rag", set())),
        ("preprocess", features.preprocessing),
        ("embedding", features.embedding_retrieval_enabled),
        ("laya_advice", features.laya),
    ):
        if enabled and kind not in configured_kinds:
            configured_kinds.append(kind)
    tasks = {}
    for kind, cell in manifest.get("tasks", {}).items():
        routes = evaluation_routes(cell)
        tasks[kind] = {
            "state": cell["state"], "reason": cell["reason"], "quality": cell.get("quality", "unknown"),
            "configured": kind in configured_kinds,
            "route_count": len(routes),
            "routes": [{key: route.get(key) for key in (
                "model", "model_digest", "provider", "device", "device_kind", "purpose", "language",
                "domain", "modality", "limits", "receipt_id", "p95_total_ms",
            )} for route in routes[:8]],
            "routes_truncated": len(routes) > 8,
        }
    return {"schema_version": manifest["schema_version"], "generation_id": manifest["generation_id"],
            "profile": manifest["profile"], "tasks": tasks,
            "available_kinds": configured_kinds, "evaluated_kinds": manifest["available_kinds"],
            "provider_readiness": "not_checked",
            "resource_admission": "checked_per_request", "qualification_is_deployment": False}
