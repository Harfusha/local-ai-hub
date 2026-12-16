"""Adapters for the shared planner and request budget at inference boundaries."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import json
from typing import Any, Callable

from .budget import estimate_tokens
from .model_capability_matrix import execution_settings_identity, load_execution_manifest
from .planner import AdaptivePlanner, generation_task
from .request_budget import BudgetExceededError, ExecutionBudget, current_execution_budget, execution_budget_scope
from .monotonic_deadline import DeadlineExceededError

_TRANSPORT_POLICY: ContextVar[tuple[Mapping[str, Any], str, Mapping[str, Any]] | None] = ContextVar(
    "qualified_transport_policy", default=None,
)
_QUALIFICATION_TRANSPORT: ContextVar[tuple[str, str, str, str] | None] = ContextVar(
    "explicit_qualification_transport", default=None,
)


def _qualification_payload_identity(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps({key: value for key, value in payload.items()
                                     if key not in {"stream", "keep_alive"}}, sort_keys=True,
                                    ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@contextmanager
def qualification_boundary(config: Mapping[str, Any], *, endpoint: str,
                           payload: Mapping[str, Any], provider: str = "ollama"):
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
    token = _QUALIFICATION_TRANSPORT.set((endpoint, provider, _qualification_payload_identity(payload), budget.budget_id))
    try:
        yield
    finally:
        _QUALIFICATION_TRANSPORT.reset(token)


def _pure_model_load(endpoint: str, payload: Mapping[str, Any]) -> bool:
    if endpoint != "/api/generate" or set(payload) - {"model", "prompt", "stream", "keep_alive", "options"}:
        return False
    options = payload.get("options", {})
    return (isinstance(payload.get("model"), str) and bool(payload["model"].strip())
            and payload.get("prompt") == "" and isinstance(options, Mapping)
            and type(options.get("num_predict")) is int and options["num_predict"] == 0)


def explicit_evaluation_request(
    runtime: Any,
    payload: Mapping[str, Any],
    *,
    on_delta: Any = None,
    context_budget_factor: float = 1.0,
    vram_free_mb: int | None = None,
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
    applied, profile = runtime.model_policy.apply_payload(
        model, dict(payload), role="benchmark", input_tokens=model_input_tokens(payload),
        output_tokens=output, preserve_explicit_think=True,
        context_budget_factor=context_budget_factor,
        vram_free_mb=vram_free_mb)
    if model_input_tokens(applied) > profile.prompt_budget_tokens:
        return capability_rejection("The complete evaluation input exceeds the active context.")
    ticket = budget.reserve(model, model_input_tokens(applied), output)
    from .client import CURRENT_REQUEST_CANCEL_EVENT
    from .async_jobs import current_job_should_stop
    cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    with qualification_boundary(getattr(runtime, "config", {}), endpoint="/api/generate", payload=applied):
        result = runtime.request_stream(
            "/api/generate", applied, on_delta or (lambda _value: None),
            timeout=budget.deadline.remaining_seconds, deadline=budget.deadline.deadline,
            should_stop=lambda: bool((cancel is not None and cancel.is_set()) or current_job_should_stop()))
    ticket.complete(input_tokens=measured_usage(result, "prompt_eval_count"),
                    output_tokens=measured_usage(result, "eval_count"),
                    confirmed=result.get("done") is True and not result.get("_lah_retry_count") and not any(
                        result.get(key) for key in ("outcome_unknown", "in_progress", "cleanup_unconfirmed")))
    return result


def model_input_tokens(payload: Mapping[str, Any]) -> int:
    """Estimate tokens over the complete packed input; settle actual usage later."""
    if isinstance(payload.get("messages"), list):
        total = estimate_tokens(json.dumps(payload["messages"], ensure_ascii=False)) + 32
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
            and route.get("prompt_contract") == (
                "qwen-fim-v1" if source == "complete_code" else "code-scaffold-v1"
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
def generation_boundary(config: Mapping[str, Any], source: str, route: Mapping[str, Any] | None = None):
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
    evaluation = _QUALIFICATION_TRANSPORT.get()
    budget = current_execution_budget()
    if evaluation is not None and budget is not None:
        if evaluation == (endpoint, provider, _qualification_payload_identity(payload), budget.budget_id):
            budget.check("explicit qualification transport")
            return None
        return capability_rejection("An evaluation cannot change its reserved payload or provider.")
    if policy is None:
        return None
    _config, source, route = policy
    def reject(code: str, message: str) -> dict[str, Any]:
        return {"success": False, "complete": False, "error_code": code, "error": message,
                "operation_not_started": True, "terminal": True, "retryable": False}

    if route.get("local_only") is True and not (provider == "ollama" or provider.startswith("llama.cpp")):
        return reject("external_dispatch_not_allowed", "This operation is configured for the local inference backend.")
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
        return reject("context_budget_exceeded", "Input and output do not fit the active model context.")
    if budget is not None:
        budget.check("local inference")
    return None


def request_budgeted(function: Callable[..., Any]) -> Callable[..., Any]:
    """Share one server-owned ledger through nested SDK/HTTP/MCP service calls."""
    @wraps(function)
    def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        # Portable source builders and isolated mixins have no resolved runtime.
        # LocalAIServices always resolves this marker during construction.
        config = getattr(self, "config", {})
        config = config if isinstance(config, Mapping) else {}
        budget = current_execution_budget()
        payload = args[0] if args and isinstance(args[0], Mapping) else kwargs.get("args", {})
        if not isinstance(payload, Mapping):
            payload = {}
        if "execution_budget" not in payload and kwargs.get("execution_budget") is not None:
            payload = {"execution_budget": kwargs["execution_budget"]}
        if (not installed_policy(config) and budget is None
                and payload.get("execution_budget") is None):
            return function(self, *args, **kwargs)
        try:
            budget = budget or ExecutionBudget.from_request(config, payload)
            with execution_budget_scope(budget):
                budget.check(function.__name__)
                result = function(self, *args, **kwargs)
                if isinstance(result, dict):
                    result.setdefault("execution_budget", budget.snapshot())
                return result
        except BudgetExceededError as error:
            return error.result()
        except DeadlineExceededError as error:
            return {"success": False, "complete": False, "incomplete": True,
                    "error": str(error), "error_code": "request_deadline_exceeded",
                    "terminal": True, "retryable": False,
                    **({"execution_budget": budget.snapshot()} if budget is not None else {})}
        except ValueError as error:
            if str(error).startswith(("execution_budget", "server.request_timeout_seconds")):
                return {"success": False, "complete": False, "error": str(error),
                        "error_code": "invalid_execution_budget", "status_code": 400,
                        "terminal": True, "retryable": False, "operation_not_started": True}
            raise
    return wrapped


def capability_rejection(reason: str, *, decision: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"success": False, "complete": False, "incomplete": True,
            "error_code": "execution_contract_mismatch", "error": reason,
            "terminal": True, "retryable": False, "operation_not_started": True,
            "next_action": "Adjust the request to match the available context, provider, and execution identity.",
            **({"strategy": dict(decision)} if decision is not None else {})}


def qualified_generation_routes(config: Mapping[str, Any], *, system: str,
                                source: str, route: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """A small candidate set from exact task evidence, before payload admission.

    This is planning only. Each candidate's final payload is checked again by
    admit_generation and the selected physical backend rechecks that decision.
    """
    route = route or {}
    task = generation_task(source, route)
    manifest = load_execution_manifest(config)
    prompt_contract = str(route.get("prompt_contract") or hashlib.sha256(system.encode()).hexdigest())
    cell = manifest["tasks"].get(task.task_kind, {})
    matching = [item for item in cell.get("routes", ()) if
                item.get("purpose") == task.purpose and item.get("language") == task.language
                and item.get("domain") == task.domain and item.get("modality") == task.modality
                and item.get("prompt_contract") == prompt_contract
                and item.get("recipe_version") == str(route.get("recipe_version") or "direct-v1")
                and (not route.get("provider") or item.get("provider") == route["provider"])
                and (not route.get("device_kind") or item.get("device_kind") == route["device_kind"])]
    matching.sort(key=lambda item: (item["p95_total_ms"], item["model"]))
    return matching


def qualified_generation_candidates(config: Mapping[str, Any], *, model: str, system: str,
                                    source: str, route: Mapping[str, Any] | None = None) -> list[str]:
    matching = qualified_generation_routes(config, system=system, source=source, route=route)
    return list(dict.fromkeys([model, *(item["model"] for item in matching)]))[:8]


def admit_generation(
    config: Mapping[str, Any], runtime: Any, *, model: str, prompt: str,
    system: str, max_tokens: int, source: str,
    route: Mapping[str, Any] | None = None, payload: Mapping[str, Any] | None = None,
    check_backend: bool = False,
) -> dict[str, Any]:
    """Re-read qualification; a cached/client decision never authorizes a run.

    The returned decision is provisional until the scheduler and the final
    backend handoff both admit it. No model is downloaded or evaluated here.
    """
    route = route or {}
    task = generation_task(source, route)
    manifest = load_execution_manifest(config)
    budget = current_execution_budget()
    expected_prompt = str(route.get("prompt_contract") or hashlib.sha256(system.encode("utf-8")).hexdigest())
    expected_settings = execution_settings_identity(payload) if payload is not None else None
    tasks = dict(manifest.get("tasks", {}))
    cell = dict(tasks.get(task.task_kind, {}))
    cell["routes"] = [candidate for candidate in cell.get("routes", ())
                      if candidate.get("prompt_contract") == expected_prompt
                      and candidate.get("recipe_version") == str(route.get("recipe_version") or "direct-v1")
                      and (expected_settings is None or candidate.get("execution_settings_hash") == expected_settings)
                      and (not route.get("provider") or candidate.get("provider") == route["provider"])
                      and (not route.get("device_kind") or candidate.get("device_kind") == route["device_kind"])]
    tasks[task.task_kind] = cell
    manifest = {**manifest, "tasks": tasks}
    actual_input = model_input_tokens(payload or {"system": system, "prompt": prompt})
    decision = AdaptivePlanner(dict(config)).decide(
        task, manifest=manifest, input_tokens=actual_input,
        output_tokens=max_tokens, model=model, budget=budget, envelope=route,
        preference=str(route.get("preference") or route.get("mode") or "adaptive"),
    )
    value = decision.as_dict()
    if not decision.eligible or decision.route is None:
        return capability_rejection(decision.reason, decision=value)
    qualified = decision.route
    if qualified.get("prompt_contract") != expected_prompt:
        return capability_rejection("The actual prompt contract has no matching qualification.", decision=value)
    if qualified.get("recipe_version") != str(route.get("recipe_version") or "direct-v1"):
        return capability_rejection("The selected recipe has no matching qualification.", decision=value)
    if payload is not None and qualified.get("execution_settings_hash") != execution_settings_identity(payload):
        return capability_rejection("The actual model settings differ from the qualified execution.", decision=value)
    if payload is not None:
        context = payload.get("options", {}).get("num_ctx")
        limits = qualified["limits"]
        if (type(context) is not int or context > limits["max_context_tokens"]
                or context < actual_input + max_tokens + limits.get("context_reserve_tokens", 0)):
            return capability_rejection("The actual allocated context is outside the measured execution envelope.", decision=value)
    if check_backend:
        identity_reader = getattr(runtime, "execution_identity", None)
        if not callable(identity_reader):
            return capability_rejection("The serving backend cannot verify its complete execution identity.", decision=value)
        try:
            actual_identity = identity_reader(model, provider=str(qualified["provider"]), payload=payload)
        except Exception:
            actual_identity = None
        if not isinstance(actual_identity, Mapping) or any(
            actual_identity.get(field) != qualified.get(field)
            for field in ("model_digest", "provider", "quantization", "tokenizer_digest", "template_digest", "runtime_version", "device", "device_kind")
        ):
            return capability_rejection("The serving backend identity differs from the measured execution.", decision=value)
        allocated = actual_identity.get("allocated_context_tokens")
        if str(qualified.get("provider", "")).startswith("llama.cpp"):
            measured_allocation = qualified.get("performance", {}).get("max_context_tokens")
            if (type(allocated) is not int or type(measured_allocation) is not int
                    or not 0 < allocated <= measured_allocation
                    or actual_input + max_tokens + qualified["limits"].get("context_reserve_tokens", 0)
                    > actual_identity.get("max_context_tokens", 0)):
                return capability_rejection("The native server allocation is outside its measured envelope.", decision=value)
        if qualified.get("provider") == "ollama":
            reader = getattr(runtime, "model_digest", None)
            try:
                actual_digest = reader(model) if callable(reader) else None
            except Exception:
                actual_digest = None
            if actual_digest != qualified.get("model_digest"):
                return capability_rejection("The installed model artifact changed; refresh its qualification.", decision=value)
        if budget is not None and float(qualified["p95_total_ms"]) > budget.deadline.remaining_seconds * 1000:
            return capability_rejection("The measured execution no longer fits after backend admission.", decision=value)
    return {"success": True, "strategy": value, "qualification": qualified}


def installed_policy(config: Mapping[str, Any]) -> bool:
    """Distinguish a resolved installation from a portable source/test catalog."""
    return "_execution_manifest" in config or "_capability_evidence_path" in config


def capability_snapshot(config: Mapping[str, Any], manifest: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """One compact operator projection used by status, desktop and clients."""
    manifest = load_execution_manifest(config) if manifest is None else manifest
    tasks = {}
    for kind, cell in manifest.get("tasks", {}).items():
        routes = cell.get("routes", ())
        tasks[kind] = {
            "state": cell["state"], "reason": cell["reason"], "quality": cell.get("quality", "unknown"),
            "route_count": len(routes),
            "routes": [{key: route.get(key) for key in (
                "model", "model_digest", "provider", "device", "device_kind", "purpose", "language",
                "domain", "modality", "limits", "receipt_id", "p95_total_ms",
            )} for route in routes[:8]],
            "routes_truncated": len(routes) > 8,
        }
    return {"schema_version": manifest["schema_version"], "generation_id": manifest["generation_id"],
            "profile": manifest["profile"], "tasks": tasks,
            "available_kinds": manifest["available_kinds"],
            "resource_admission": "checked_per_request", "qualification_is_deployment": False}
