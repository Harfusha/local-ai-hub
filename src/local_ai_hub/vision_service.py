"""Orchestration for local vision requests."""

from __future__ import annotations

import base64
import math
import os
import threading
import time
from dataclasses import asdict
from typing import Any
from .execution_admission import generation_boundary, installed_policy, measured_usage, model_input_tokens, request_budgeted
from .request_budget import BudgetExceededError, current_execution_budget
from .monotonic_deadline import current_deadline
from .scheduler import QueueFullError, SchedulerAdmissionTimeoutError, SchedulerCancelledError, SchedulerTimeoutError
from .service_cancellation import resolve_request_cancel_event

from .frontend_review import build_coder_context, compare_screens
from .vision_contracts import (
    VISION_MAX_RUNTIME_OUTPUT_CHARS,
    bound_vision_result,
    parse_vision_result,
)
from .vision_inputs import _retired_field_error, prepare_vision_inputs
from .vision_payload import vision_success_payload
from .vision_request import build_vision_request, select_vision_model, vision_feature_error, vision_request_timeout
from .vision_runtime import (vision_capability_error, vision_generation_error,
                             vision_incomplete_error, vision_receipt_incomplete)
from .telemetry_attempts import inference_attempt_callback


def _metadata_timeout(limit: float, deadline: float | None = None) -> float:
    parent = current_deadline()
    if parent is not None:
        deadline = min(deadline, parent.deadline) if deadline is not None else parent.deadline
    return max(0.0, min(limit, deadline - time.monotonic())) if deadline is not None else limit


def _metadata_stopped() -> dict[str, Any]:
    return {"success": False, "error_code": "model_request_timeout", "timed_out": True,
            "request_not_sent": True, "operation_not_started": True, "terminal": True, "retryable": False}


class VisionService:
    """Coordinate existing vision phases using explicit service dependencies."""

    def __init__(
        self,
        *,
        config: dict[str, Any] | None,
        runtime: Any,
        artifacts: Any,
        model_policy: Any,
        repo_tools: Any,
        max_output_tokens: int,
        scheduler: Any = None,
        context_budget_factor: float = 1.0,
        telemetry: Any = None,
    ) -> None:
        self.config = config if isinstance(config, dict) else {}
        self.runtime = runtime
        self.artifacts = artifacts
        self.model_policy = model_policy
        self.repo_tools = repo_tools
        self.scheduler = scheduler
        self.context_budget_factor = context_budget_factor
        self.telemetry = telemetry
        if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, (int, float)):
            tokens = 1200
        else:
            try:
                import math
                tokens = int(max_output_tokens) if math.isfinite(max_output_tokens) else 1200
            except Exception:
                tokens = 1200
        self.max_output_tokens = max(1, tokens)

    def is_vision_enabled(self) -> bool:
        features = self.config.get("features", {})
        if isinstance(features, dict):
            return bool(features.get("vision", True))
        return True

    def configured_vision_model(self) -> str:
        model, error = select_vision_model({}, self.config)
        return model if error is None else ""

    def _runtime_cpu_resource(
        self, model: str, payload: dict[str, Any], show: dict[str, Any], *,
        deadline: float | None = None, should_stop: Any | None = None,
    ) -> dict[str, Any] | None:
        options = payload.get("options")
        if not isinstance(options, dict) or type(options.get("num_gpu")) is not int or options["num_gpu"] != 0:
            return None
        if self.scheduler is None:
            return {"success": False, "error_code": "cpu_scheduler_unavailable",
                    "error": "CPU vision needs the shared resource scheduler", "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False}
        native_route = getattr(self.runtime, "cpu_route_device_for_model", None)
        if callable(native_route) and native_route(model) == "none":
            from .backend_execution_identity import managed_cpu_execution_resource

            resource = managed_cpu_execution_resource(self.runtime, model, payload, deadline=deadline, should_stop=should_stop)
            if resource is None:
                return {"success": False, "error_code": "cpu_resource_metadata_unavailable",
                        "error": "Managed CPU route identity or current RAM estimate is unavailable",
                        "request_not_sent": True, "operation_not_started": True, "terminal": False, "retryable": True}
            return resource
        threads = options.get("num_thread")
        if type(threads) is not int or not 1 <= threads <= 256:
            threads = max(1, min(4, os.cpu_count() or 1))
            options["num_thread"] = threads
        timeout = _metadata_timeout(1.5, deadline)
        if timeout <= 0:
            return _metadata_stopped()
        if callable(should_stop) and should_stop():
            return {**self.cancelled_result(model), "request_not_sent": True, "operation_not_started": True}
        tags = self.runtime.request("/api/tags", {}, timeout=timeout)
        if _metadata_timeout(1.5, deadline) <= 0:
            return _metadata_stopped()
        if callable(should_stop) and should_stop():
            return {**self.cancelled_result(model), "request_not_sent": True, "operation_not_started": True}
        rows = tags.get("models") if isinstance(tags, dict) else None
        tag = next((row for row in rows if isinstance(row, dict)
                    and row.get("name", row.get("model")) == model), None) if isinstance(rows, list) else None
        size = tag.get("size") if isinstance(tag, dict) else None
        digest = tag.get("digest") if isinstance(tag, dict) else None
        digest = digest.removeprefix("sha256:") if isinstance(digest, str) else None
        model_info = show.get("model_info") if isinstance(show, dict) else None
        architecture = model_info.get("general.architecture") if isinstance(model_info, dict) else None
        if type(size) is not int or size <= 0 or not isinstance(architecture, str) or not architecture.strip():
            return {"success": False, "error_code": "cpu_resource_metadata_unavailable",
                    "error": "Ollama did not provide model size and architecture for CPU admission",
                    "request_not_sent": True, "operation_not_started": True, "terminal": False, "retryable": True}
        prefix = architecture.strip() + "."
        def positive_int(key: str) -> int | None:
            value = model_info.get(prefix + key) if isinstance(model_info, dict) else None
            return value if type(value) is int and value > 0 else None
        layers = positive_int("block_count")
        width = positive_int("embedding_length")
        heads = positive_int("attention.head_count")
        kv_heads = positive_int("attention.head_count_kv") or heads
        context = options.get("num_ctx")
        if (layers is None or width is None or heads is None or kv_heads is None or kv_heads > heads
                or type(context) is not int or context <= 0):
            return {"success": False, "error_code": "cpu_resource_metadata_unavailable",
                    "error": "Ollama did not provide a complete CPU context-memory estimate",
                    "request_not_sent": True, "operation_not_started": True, "terminal": False, "retryable": True}
        # Weights use the actual local file size with runtime headroom. KV uses
        # fp16 K+V at the requested context and the model's GQA head ratio.
        kv_bytes = math.ceil(context * layers * width * 4 * (kv_heads / heads))
        required_memory = math.ceil(size * 1.25) + kv_bytes + 256 * 1024**2
        from .model_capability_matrix import execution_settings_identity
        return {"route_kind": "runtime_cpu", "model": model, "provider": "ollama", "device_kind": "cpu",
                "model_digest": digest, "model_size_bytes": size,
                "required_memory_bytes": required_memory, "cpu_threads": threads,
                "execution_settings_hash": execution_settings_identity(payload), "payload": payload}

    @staticmethod
    def cancelled_result(model_name: str = "") -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": False,
            "reason": "cancelled",
            "cancelled": True,
            "terminal": True,
            "retryable": False,
            "error_code": "cancelled",
            "error": "Vision request was cancelled.",
        }
        clean_model = str(model_name or "").replace("\x00", "").strip()
        if clean_model:
            result["model"] = clean_model
        return result

    @staticmethod
    def default_schema(*, image_only: bool = False) -> dict[str, Any]:
        schema = {
            "type": "object",
            "required": ["summary", "findings", "unknowns", "recommended_checks"],
            "properties": {
                "summary": {"type": "string", "minLength": 1, "pattern": r"\S"},
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": [
                            "id", "severity", "category", "problem", "observed",
                            "hypothesized", "uncertainty", "confidence", "element_ids",
                            "bbox", "evidence", "likely_cause", "fix_hint",
                            "needs_runtime_check", "observation_facts",
                        ],
                        "properties": {
                            "id": {"type": "string", "minLength": 1, "pattern": r"\S"},
                            "severity": {
                                "type": "string",
                                "enum": ["blocker", "high", "medium", "low", "info"],
                            },
                            "category": {
                                "type": "string",
                                "enum": [
                                    "layout", "responsive", "accessibility",
                                    "interaction", "visual-regression", "runtime",
                                ],
                            },
                            "problem": {"type": "string", "minLength": 1, "pattern": r"\S"},
                            "observed": {"type": "string", "minLength": 1, "pattern": r"\S"},
                            "hypothesized": {"type": "string", "minLength": 1, "pattern": r"\S"},
                            "uncertainty": {"type": "array", "items": {"type": "string"}},
                            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                            "element_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "pattern": r"\S"}},
                            "bbox": {
                                "anyOf": [
                                    {
                                        "type": "array",
                                        "items": {"type": "number"},
                                        "minItems": 4,
                                        "maxItems": 4,
                                    },
                                    {"type": "null"},
                                ],
                            },
                            "evidence": {"type": "array", "items": {"type": "string", "minLength": 1, "pattern": r"\S"}, "minItems": 1},
                            "likely_cause": {"type": "string"},
                            "fix_hint": {"type": "string"},
                            "needs_runtime_check": {"type": "boolean"},
                            "observation_facts": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "required": ["source", "element_id", "field", "value"],
                                    "properties": {
                                        "source": {
                                            "type": "string",
                                            "enum": [
                                                "dom", "accessibility",
                                                "computed_styles", "runtime",
                                            ],
                                        },
                                        "element_id": {"type": "string", "minLength": 1, "pattern": r"\S"},
                                        "field": {"type": "string", "minLength": 1, "pattern": r"\S"},
                                        "value": {
                                            "anyOf": [
                                                {"type": "string"},
                                                {"type": "number"},
                                                {"type": "boolean"},
                                            ],
                                        },
                                    },
                                    "additionalProperties": False,
                                },
                            },
                        },
                        "additionalProperties": False,
                    },
                },
                "unknowns": {"type": "array", "items": {"type": "string"}},
                "recommended_checks": {"type": "array", "items": {"type": "string"}},
            },
            "additionalProperties": False,
        }
        if image_only:
            fields = schema['properties']['findings']['items']['properties']
            fields['element_ids']['maxItems'] = 0
            fields['observation_facts']['maxItems'] = 0
            fields['bbox'] = {'type': 'array', 'items': {'type': 'number'}, 'minItems': 4, 'maxItems': 4}
        return schema

    def _compare_artifacts(
        self, args: dict[str, Any], cancel_event: threading.Event | None
    ) -> dict[str, Any]:
        if args.get("cloud_fallback"):
            return {"success": False, "terminal": True, "retryable": False,
                    "error_code": "visual_comparison_local_only",
                    "error": "Screenshot comparison uses the configured local vision model only"}
        screenshots: list[bytes] = []
        for reference in (
            args.get("baseline_screenshot_artifact_id"),
            args.get("screenshot_artifact_id") or args.get("image_artifact_id"),
        ):
            if not isinstance(reference, str) or not reference.strip():
                return {"success": False, "terminal": True, "retryable": False,
                        "error_code": "visual_comparison_input_invalid",
                        "error": "Comparison requires baseline and candidate screenshot artifact IDs"}
            prepared = prepare_vision_inputs(
                args={"image_artifact_id": reference}, image_path="", prompt="Compare screenshots",
                artifacts=self.artifacts,
            )
            if isinstance(prepared, dict):
                return prepared
            screenshots.append(base64.b64decode(prepared.images[0], validate=True))

        def review(comparison_args: dict[str, Any]) -> dict[str, Any]:
            inherited = {
                key: args[key]
                for key in ("model", "max_tokens", "root", "cloud_fallback", "operation")
                if key in args
            }
            return self.run({**inherited, **comparison_args}, cancel_event=cancel_event)

        return compare_screens(screenshots[0], screenshots[1], review=review)

    def _prepare_resident_ollama(self, model: str, *, cancel_event: threading.Event | None) -> dict[str, Any]:
        """Preload an exact local Ollama vision model without sending an image or prompt."""
        ollama = self.config.get("ollama", {})
        llama = self.config.get("llama_cpp", {})
        request_stream = getattr(self.runtime, "request_stream", None)
        if (not isinstance(ollama, dict) or ollama.get("enabled") is not True
                or not callable(request_stream)):
            return {"success": False, "role": "vision", "model": model,
                    "error_code": "resident_vision_unsupported",
                    "error": "A local Ollama vision preload route is unavailable.",
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False}
        managed_models = llama.get("managed_model_logicals", [])
        managed_entries = llama.get("models", {})
        if (model in managed_models if isinstance(managed_models, list) else False) or (
                isinstance(managed_entries, dict) and model in managed_entries):
            return {"success": False, "role": "vision", "model": model,
                    "error_code": "resident_vision_unsupported",
                    "error": "The selected vision model is routed through managed llama.cpp, not Ollama.",
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False}
        keep_alive = ollama.get("keep_alive", "5m")
        if (isinstance(keep_alive, bool) or not isinstance(keep_alive, (str, int, float))
                or not str(keep_alive).strip() or str(keep_alive).strip() == "0"):
            return {"success": False, "role": "vision", "model": model,
                    "error_code": "resident_vision_timeout_invalid",
                    "error": "Ollama keep_alive must be a positive duration for resident vision.",
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False}
        timeout = llama.get("model_load_timeout_seconds", 60)
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0):
            return {"success": False, "role": "vision", "model": model,
                    "error_code": "resident_vision_timeout_invalid",
                    "error": "The configured model-load timeout is invalid.",
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False}
        timeout = float(timeout)
        budget = current_execution_budget()
        wait_timeout = budget.deadline.remaining_seconds if budget is not None else 900.0
        caller_cap = getattr(self.scheduler, "max_caller_wait_timeout", None)
        if caller_cap is not None:
            if (isinstance(caller_cap, bool) or not isinstance(caller_cap, (int, float))
                    or not math.isfinite(caller_cap) or caller_cap <= 0):
                return {"success": False, "role": "vision", "model": model,
                        "error_code": "resident_vision_timeout_invalid",
                        "error": "The scheduler caller wait limit is invalid.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False}
            wait_timeout = min(wait_timeout, float(caller_cap))
        if wait_timeout <= 0:
            return {"success": False, "role": "vision", "model": model,
                    "error_code": "resident_vision_timeout_invalid",
                    "error": "The resident vision preparation deadline expired.",
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False}
        timeout = min(timeout, wait_timeout)
        stopped = cancel_event.is_set if cancel_event is not None else (lambda: False)

        def prepare() -> dict[str, Any]:
            if stopped():
                return {"success": False, "role": "vision", "model": model,
                        "error_code": "cancelled", "error": "Resident vision preload was cancelled.",
                        "cancelled": True, "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False}
            deadline_state = current_deadline()
            deadline = (deadline_state.deadline if deadline_state is not None
                        else time.monotonic() + timeout)
            response = request_stream(
                "/api/generate",
                {"model": model, "stream": False, "keep_alive": keep_alive},
                None,
                timeout=timeout,
                should_stop=stopped,
                deadline=deadline,
                single_attempt=True,
                force_ollama=True,
            )
            if not isinstance(response, dict) or response.get("_lah_provider") != "ollama":
                return {"success": False, "role": "vision", "model": model,
                        "error_code": "resident_vision_prepare_failed",
                        "error": "Ollama did not confirm the local vision preload.",
                        "outcome_unknown": True, "terminal": True, "retryable": False}
            if response.get("error") or response.get("model") != model or response.get("done") is not True:
                not_sent = response.get("request_not_sent") is True or response.get("operation_not_started") is True
                return {"success": False, "role": "vision", "model": model,
                        "error_code": "vision_model_unavailable" if not_sent else "resident_vision_prepare_failed",
                        "error": str(response.get("error") or "Ollama did not confirm the configured vision model as loaded."),
                        "operation_not_started": not_sent, "request_not_sent": not_sent,
                        "outcome_unknown": not not_sent, "terminal": True, "retryable": False}
            return {"success": True, "role": "vision", "model": model,
                    "resident": True, "provider": "ollama", "keep_alive": keep_alive,
                    "load_duration_ns": response.get("load_duration"),
                    "terminal": True, "retryable": False}

        try:
            return self.scheduler.submit(
                model, source="vision:resident-prepare", execute=prepare,
                priority=5, wait_timeout=wait_timeout, cancel_event=cancel_event,
            )
        except QueueFullError as exc:
            return {"success": False, "role": "vision", "model": model,
                    "error_code": exc.reason, "error": str(exc),
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": exc.terminal, "retryable": exc.retryable}
        except SchedulerAdmissionTimeoutError as exc:
            return exc.result(model)
        except (SchedulerCancelledError, SchedulerTimeoutError) as exc:
            pending = exc.state == "pending"
            return {"success": False, "role": "vision", "model": model,
                    "error_code": exc.error_code, "error": str(exc),
                    "operation_not_started": pending, "request_not_sent": pending,
                    "outcome_unknown": not pending, "terminal": True, "retryable": False}
        except Exception:
            return {"success": False, "role": "vision", "model": model,
                    "error_code": "resident_vision_prepare_failed",
                    "error": "Resident vision preload failed; inspect the local Hub status before retrying.",
                    "outcome_unknown": True, "terminal": True, "retryable": False}

    def prepare_resident(self, args: Any, *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        """Explicitly load and verify the configured resident-only vision route."""
        def unstarted(code: str, message: str, *, model: str = "") -> dict[str, Any]:
            return {"success": False, "role": "vision", "error_code": code, "error": message,
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False,
                    **({"model": model} if model else {})}

        if not isinstance(args, dict) or set(args) != {"role"} or args.get("role") != "vision":
            return unstarted("invalid_request", "Resident preparation accepts only role=vision.")
        if not self.is_vision_enabled():
            return unstarted("vision_disabled", "Vision is disabled in the active Hub configuration.")
        llama = self.config.get("llama_cpp", {})
        if not isinstance(llama, dict):
            return unstarted("resident_vision_unsupported", "The vision route configuration is unavailable.")
        model, error = select_vision_model({}, self.config)
        if error is not None or not model:
            return unstarted("vision_model_unavailable", "No configured vision model is available.")
        if self.scheduler is None or not callable(getattr(self.scheduler, "submit", None)):
            return unstarted("resident_vision_scheduler_unavailable", "The shared scheduler is unavailable.", model=model)
        routes = llama.get("models", {})
        managed_models = llama.get("managed_model_logicals", [])
        route_entry = routes.get(model) if isinstance(routes, dict) else None
        native_vision_route = (
            llama.get("mode") == "on"
            and isinstance(managed_models, list)
            and model in managed_models
            and isinstance(route_entry, dict)
            and isinstance(route_entry.get("mmproj_filename"), str)
        )
        if llama.get("explicit_model_loads") is not True and not native_vision_route:
            return self._prepare_resident_ollama(model, cancel_event=cancel_event)
        native_router = getattr(self.runtime, "llama_cpp", None)
        ensure_model = getattr(native_router, "ensure_model", None)
        candidate_fn = getattr(type(self.runtime), "managed_vision_candidate", None)
        preflight = getattr(self.runtime, "managed_vision_preflight", None)
        managed = getattr(self.runtime, "llama_cpp_managed", None)
        ensure_running = getattr(self.runtime, "ensure_running", None)
        explicit_identity = getattr(managed, "explicit_vision_load_identity", None)
        if not all(callable(value) for value in (ensure_model, candidate_fn, preflight, ensure_running, explicit_identity)):
            return unstarted("resident_vision_unsupported", "The exact managed native vision load path is unavailable.", model=model)
        model_entries = llama.get("models")
        entry = model_entries.get(model) if isinstance(model_entries, dict) else None
        context_tokens = entry.get("context_length") if isinstance(entry, dict) else None
        if type(context_tokens) is not int or not 1 <= context_tokens <= 131072:
            return unstarted("resident_vision_context_unavailable", "The configured vision context is not valid for resident admission.", model=model)
        timeout = llama.get("model_load_timeout_seconds", 600)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            return unstarted("resident_vision_timeout_invalid", "The configured model-load timeout is invalid.", model=model)
        timeout = float(timeout)
        budget = current_execution_budget()
        wait_timeout = budget.deadline.remaining_seconds if budget is not None else 900.0
        caller_cap = getattr(self.scheduler, "max_caller_wait_timeout", None)
        if caller_cap is not None:
            if (isinstance(caller_cap, bool) or not isinstance(caller_cap, (int, float))
                    or not math.isfinite(caller_cap) or caller_cap <= 0):
                return unstarted("resident_vision_timeout_invalid", "The scheduler caller wait limit is invalid.", model=model)
            wait_timeout = min(wait_timeout, float(caller_cap))
        if wait_timeout <= 0:
            return unstarted("resident_vision_timeout_invalid", "The resident vision preparation deadline expired.", model=model)
        timeout = min(timeout, wait_timeout)
        stopped = cancel_event.is_set if cancel_event is not None else (lambda: False)

        if stopped():
            return {**unstarted("cancelled", "Resident vision preparation was cancelled before loading.", model=model),
                    "cancelled": True}

        # A managed vision server may already have the exact model loaded before
        # the scheduler records a foreground owner. Verify that live generation
        # directly so resident-only preparation does not request a second GPU
        # admission for a model that is already resident.
        try:
            existing_candidate = candidate_fn(self.runtime, model)
            if isinstance(existing_candidate, dict) and existing_candidate.get("success") is not False:
                probe_deadline = (
                    budget.deadline.deadline if budget is not None
                    else time.monotonic() + min(timeout, wait_timeout)
                )
                existing_preflight = preflight(
                    model, existing_candidate, resident_context_tokens=context_tokens,
                    should_stop=stopped, deadline=probe_deadline,
                )
                if existing_preflight is None:
                    if stopped():
                        return {**unstarted("cancelled", "Resident vision preparation was cancelled before loading.", model=model),
                                "cancelled": True}
                    return {"success": True, "role": "vision", "model": model,
                            "context_tokens": context_tokens, "resident": True,
                            "load_performed": False, "terminal": True, "retryable": False}
        except Exception:
            # The normal scheduler-owned preparation path below retains its
            # detailed failure handling if this read-only residency probe fails.
            pass

        def prepare() -> dict[str, Any]:
            deadline_state = current_deadline()
            deadline = deadline_state.deadline if deadline_state is not None else None
            if stopped():
                return {**unstarted("cancelled", "Resident vision preparation was cancelled before loading.", model=model),
                        "cancelled": True}
            load_started = False
            try:
                candidate = candidate_fn(self.runtime, model)
                if not isinstance(candidate, dict) or candidate.get("success") is False:
                    return unstarted("resident_vision_unsupported", "The exact configured managed vision route could not be verified.", model=model)
                if not ensure_running(should_stop=stopped, deadline=deadline):
                    status = getattr(managed, "startup_failure_status", lambda: {})()
                    status = status if isinstance(status, dict) else {}
                    reason = status.get("reason")
                    result = unstarted("native_explicit_load_unavailable", "The managed native vision runtime could not establish its configured generation.", model=model)
                    if status.get("attempted") is True and status.get("cleanup_confirmed") is not True:
                        result.pop("operation_not_started", None)
                        result.pop("request_not_sent", None)
                        result.update(outcome_unknown=True, cleanup_unconfirmed=True)
                    if isinstance(reason, str):
                        result["startup_reason"] = reason
                    return result
                if explicit_identity(model) is None:
                    result = {"success": False, "role": "vision", "model": model,
                              "error_code": "native_explicit_load_unavailable",
                              "error": "The Hub does not own the exact explicit-load vision process generation.",
                              "load_attempted": False, "terminal": True, "retryable": False}
                    status = getattr(managed, "startup_failure_status", lambda: {})()
                    if not isinstance(status, dict) or status.get("attempted") is not True:
                        result.update(operation_not_started=True, request_not_sent=True)
                    else:
                        result["runtime_started"] = True
                    return result
                already_loaded = preflight(model, candidate, resident_context_tokens=context_tokens,
                                           should_stop=stopped, deadline=deadline)
                if already_loaded is None:
                    return {"success": True, "role": "vision", "model": model,
                            "context_tokens": context_tokens, "resident": True,
                            "load_performed": False, "terminal": True, "retryable": False}
                if not isinstance(already_loaded, dict) or already_loaded.get("error_code") != "resident_vision_unavailable":
                    if isinstance(already_loaded, dict):
                        return {**already_loaded, "role": "vision", "model": model,
                                "operation_not_started": True, "request_not_sent": True,
                                "terminal": True, "retryable": False}
                    return unstarted("resident_vision_preflight_failed",
                                     "The configured vision route could not be verified before loading.", model=model)
                load_started = True
                loaded = ensure_model(model, timeout=timeout, should_stop=stopped, deadline=deadline)
                verified = preflight(model, candidate, resident_context_tokens=context_tokens,
                                     should_stop=stopped, deadline=deadline)
                if verified is None:
                    if stopped():
                        return {"success": False, "role": "vision", "model": model,
                                "error_code": "cancelled",
                                "error": "Resident vision preparation was cancelled after the model reached resident state.",
                                "cancelled": True, "load_attempted": True, "outcome_unknown": False,
                                "context_tokens": context_tokens, "resident": True,
                                "load_performed": loaded is True, "terminal": True, "retryable": False}
                    if deadline is not None and time.monotonic() >= deadline:
                        return {"success": False, "role": "vision", "model": model,
                                "error_code": "deadline_exceeded",
                                "error": "Resident vision preparation reached its deadline after the model became resident.",
                                "load_attempted": True, "outcome_unknown": False,
                                "context_tokens": context_tokens, "resident": True,
                                "load_performed": loaded is True, "terminal": True, "retryable": False}
                    return {"success": True, "role": "vision", "model": model,
                            "context_tokens": context_tokens, "resident": True,
                            "load_performed": loaded is True, "terminal": True, "retryable": False}
                return {"success": False, "role": "vision", "model": model,
                        "error_code": (verified.get("error_code") if isinstance(verified, dict) else None)
                            or "resident_vision_unavailable",
                        "error": "The native vision route did not confirm the requested model as resident.",
                        "load_attempted": True, "outcome_unknown": loaded is not True,
                        "terminal": True, "retryable": False}
            except Exception:
                if not load_started:
                    return unstarted("resident_vision_prepare_failed", "The exact native vision route could not be verified before loading.", model=model)
                return {"success": False, "role": "vision", "model": model,
                        "error_code": "resident_vision_prepare_failed",
                        "error": "Resident vision preparation failed; inspect the local Hub status before retrying.",
                        "load_attempted": True, "outcome_unknown": True,
                        "terminal": True, "retryable": False}

        try:
            return self.scheduler.submit(model, source="vision:resident-prepare", execute=prepare,
                                         priority=5, wait_timeout=wait_timeout,
                                         cancel_event=cancel_event, request_context_tokens=context_tokens)
        except QueueFullError as exc:
            admission = exc.admission
            vram_fields = {key: value for key, value in admission.items() if key.startswith("vram_")}
            error = str(exc)
            required_bytes = admission.get("vram_incremental_required_bytes")
            available_bytes = admission.get("vram_admission_budget_bytes", admission.get("vram_available_bytes"))
            if (
                exc.reason == "vram_budget"
                and isinstance(required_bytes, int) and not isinstance(required_bytes, bool)
                and isinstance(available_bytes, int) and not isinstance(available_bytes, bool)
            ):
                error = (
                    f"{error} (model requires {required_bytes / 1048576:.1f} MiB; "
                    f"{available_bytes / 1048576:.1f} MiB is available to this load)"
                )
            return {"success": False, "role": "vision", "model": model,
                    "operation_not_started": True, "request_not_sent": True,
                    "terminal": exc.terminal, "retryable": exc.retryable,
                    "error_code": exc.reason, "error": error, **vram_fields}
        except SchedulerAdmissionTimeoutError as exc:
            return exc.result(model)
        except (SchedulerCancelledError, SchedulerTimeoutError) as exc:
            pending = exc.state == "pending"
            return {"success": False, "role": "vision", "model": model,
                    "error_code": exc.error_code, "error": str(exc),
                    "terminal": pending or (isinstance(exc, SchedulerCancelledError) and exc.job.done.is_set()),
                    "retryable": False,
                    **({"operation_not_started": True, "request_not_sent": True} if pending else
                       {"in_progress": True, "outcome_unknown": True})}

    @request_budgeted
    def run(
        self,
        args: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Run vision phases while preserving their established order and contracts."""
        feature_error = vision_feature_error(self.config)
        if feature_error is not None:
            return feature_error
        if self.scheduler is None and installed_policy(self.config):
            return {"success": False, "operation_not_started": True, "terminal": True,
                    "retryable": False, "error_code": "vision_resource_admission_unavailable",
                    "error": "Vision needs the shared resource scheduler in an installed Hub."}

        cancel_event = resolve_request_cancel_event(cancel_event)

        def is_cancelled() -> bool:
            return cancel_event is not None and cancel_event.is_set()

        if is_cancelled():
            return self.cancelled_result()
        if not isinstance(args, dict):
            return {
                "success": False,
                "terminal": True,
                "retryable": False,
                "error_code": "invalid_request",
                "error": "Vision request must be an object.",
            }
        field_error = _retired_field_error(args)
        if field_error:
            return {
                "success": False,
                "terminal": True,
                "retryable": False,
                "error_code": "invalid_request",
                "error": field_error,
            }
        resident_context: int | None = None
        resident_candidate = None
        def resident_error(code: str, message: str) -> dict[str, Any]:
            return {"success": False, "error_code": code, "error": message,
                    "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}

        if "resident_only" in args:
            scope = args["resident_only"]
            if (not isinstance(scope, dict) or set(scope) != {"role", "context_tokens"}
                    or scope.get("role") != "vision" or type(scope.get("context_tokens")) is not int
                    or not 1 <= scope["context_tokens"] <= 131072):
                return resident_error("invalid_request", "Resident-only vision requires its exact role and positive context.")
            resident_context = scope["context_tokens"]
            # Comparison can recursively invoke another request; never drop the
            # strict scope. This initial contract covers one describe request.
            if (args.get("baseline_screenshot_artifact_id") or args.get("operation", "describe") != "describe"
                    or args.get("cloud_fallback")):
                return resident_error("resident_vision_unsupported", "Resident-only vision supports a single local describe request.")
            if not callable(getattr(self.scheduler, "submit_resident_vision", None)):
                return resident_error("resident_vision_unsupported", "The native resident vision scheduler is unavailable.")

        operation = args.get("operation")
        if "operation" in args and (
            not isinstance(operation, str)
            or operation not in {"fix", "review", "describe"}
        ):
            return {
                "success": False,
                "terminal": True,
                "retryable": False,
                "error_code": "invalid_request",
                "error": "Vision operation must be one of: fix, review, describe.",
            }
        if args.get("baseline_screenshot_artifact_id"):
            return self._compare_artifacts(args, cancel_event)
        image_path = str(args.get("image", args.get("image_path", "")))
        prompt = str(args.get("prompt", args.get("task", "Describe this image in detail.")))
        model, model_error = select_vision_model(args, self.config)
        if model_error:
            return {**model_error, "operation_not_started": True, "request_not_sent": True, "retryable": False} if resident_context is not None else model_error
        if resident_context is not None:
            candidate_fn = getattr(type(self.runtime), "managed_vision_candidate", None)
            if model != self.configured_vision_model() or not callable(candidate_fn):
                return resident_error("resident_vision_unsupported", "Only the exact configured managed vision route supports resident-only dispatch.")
            try:
                resident_candidate = candidate_fn(self.runtime, model)
            except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
                return resident_error("resident_vision_unavailable", "The managed vision route could not be verified.")
            if resident_candidate is None:
                return resident_error("resident_vision_unsupported", "An owned native vision route is not configured.")
            if resident_candidate.get("success") is False:
                return {**resident_candidate, "model": model, "retryable": False}

        prepared_inputs = prepare_vision_inputs(
            args=args,
            image_path=image_path,
            prompt=prompt,
            artifacts=self.artifacts,
        )
        if isinstance(prepared_inputs, dict):
            return prepared_inputs
        if is_cancelled():
            return self.cancelled_result(model)
        images = prepared_inputs.images
        image_artifact_id = prepared_inputs.image_artifact_id
        bundle_artifact_id = prepared_inputs.bundle_artifact_id
        bundle_context = prepared_inputs.bundle_context
        frontend_bundle = prepared_inputs.frontend_bundle
        model_context = prepared_inputs.model_context
        image_size = prepared_inputs.image_size

        request_plan = build_vision_request(
            args=args,
            model=model,
            images=images,
            prompt=prompt,
            bundle_context=bundle_context,
            model_context=model_context,
            model_policy=self.model_policy,
            max_output_tokens=self.max_output_tokens,
            default_schema=(self.default_schema(image_only=model_context is None) if bool(self.config.get("ollama", {}).get("enabled", False)) else None),
            image_size=image_size,
            context_budget_factor=self.context_budget_factor,
        )
        if isinstance(request_plan, dict):
            return request_plan
        payload = request_plan.payload
        if resident_context is not None:
            requested_context = payload.get("options", {}).get("num_ctx", resident_context)
            if type(requested_context) is not int or requested_context <= 0 or requested_context > resident_context:
                return resident_error("resident_vision_unavailable", "The requested vision context does not fit the resident-only scope.")
        prompt_context = request_plan.prompt_context
        schema = request_plan.schema
        timeout = vision_request_timeout(self.config)
        budget = current_execution_budget()
        deadline_options: dict[str, Any] = {}
        if budget is not None:
            budget.check("vision preparation")
            timeout = min(timeout, budget.deadline.remaining_seconds)
            deadline_options["deadline"] = budget.deadline.deadline
            remaining_output = int(budget.limits["max_output_tokens"]) - budget.snapshot()["usage"]["output_tokens"]
            if remaining_output < 1:
                return BudgetExceededError("max_output_tokens", budget).result()
            payload["options"]["num_predict"] = min(payload["options"]["num_predict"], remaining_output)
        route = {
            "image_count": len(payload.get("images", [])),
            "language": str(args.get("language") or "en"),
            "modality": "vision",
            "model": model,
            "advisory_model": model,
            "local_only": True,
        }
        generation_started = threading.Event()
        try:
            if is_cancelled():
                return self.cancelled_result(model)
            candidate_fn = getattr(type(self.runtime), "managed_vision_candidate", None)
            candidate = resident_candidate
            if resident_context is None:
                candidate = candidate_fn(self.runtime, model) if callable(candidate_fn) else None
            if candidate is not None:
                if candidate.get("success") is False:
                    return {**candidate, "model": model}
                if self.scheduler is None or payload.get("options", {}).get("num_gpu") == 0:
                    return {"success": False, "model": model, "error_code": "managed_vision_scheduler_required",
                            "error": "Managed CUDA vision requires the shared GPU scheduler.", "terminal": True,
                            "retryable": False, "operation_not_started": True, "request_not_sent": True}
                capability_response, capability_error = {}, None
            else:
                metadata_timeout = _metadata_timeout(1.0, budget.deadline.deadline if budget is not None else None)
                if metadata_timeout <= 0:
                    return _metadata_stopped()
                capability_response = self.runtime.request(
                    "/api/show", {"name": model}, timeout=min(timeout, metadata_timeout),
                )
                if _metadata_timeout(1.0, budget.deadline.deadline if budget is not None else None) <= 0:
                    return _metadata_stopped()
                capability_error = vision_capability_error(capability_response, model)
            if is_cancelled():
                return self.cancelled_result(model)
            # A failed metadata probe cannot prove incompatibility. Let the
            # admitted generation establish availability; CPU admission still
            # requires its actual memory metadata below.
            if capability_error and capability_error.get("error_code") != "vision_preflight_failed":
                return capability_error
            cpu_resource = self._runtime_cpu_resource(
                model, payload, capability_response,
                deadline=budget.deadline.deadline if budget is not None else None,
                should_stop=is_cancelled,
            )
            if isinstance(cpu_resource, dict) and cpu_resource.get("success") is False:
                return cpu_resource
            if cpu_resource is not None:
                prime_cpu = getattr(self.scheduler, "prime_cpu_resource_status", None)
                if callable(prime_cpu):
                    prime_cpu(deadline=budget.deadline.deadline if budget is not None else None, should_stop=is_cancelled)
                if is_cancelled():
                    return {**self.cancelled_result(model), "operation_not_started": True}
            def generate() -> dict[str, Any]:
                from .llama_cpp import scoped_managed_vision_proof
                proof: dict[str, Any] = {}
                remaining_timeout = min(timeout, budget.deadline.remaining_seconds) if budget is not None else timeout
                if candidate is not None:
                    deadline = min(time.monotonic() + remaining_timeout, budget.deadline.deadline) if budget is not None else time.monotonic() + remaining_timeout
                    error = self.runtime.managed_vision_preflight(model, candidate, deadline=deadline, should_stop=is_cancelled, proof=proof,
                        **({"resident_context_tokens": resident_context} if resident_context is not None else {}))
                    if error is not None:
                        return error
                    if is_cancelled():
                        return {**self.cancelled_result(model), "operation_not_started": True, "request_not_sent": True}
                    remaining_timeout = deadline - time.monotonic()
                    if remaining_timeout <= 0:
                        return {"success": False, "error_code": "vision_preflight_failed",
                                "error": "Managed vision deadline expired before dispatch.", "timed_out": True,
                                "terminal": True, "retryable": False, "operation_not_started": True, "request_not_sent": True}
                ticket = None
                if budget is not None:
                    try:
                        ticket = budget.reserve(model, model_input_tokens(payload),
                                                int(payload.get("options", {}).get("num_predict", self.max_output_tokens)),
                                                kind="vision")
                    except BudgetExceededError as error:
                        return error.result()
                with scoped_managed_vision_proof(proof if candidate is not None else None), generation_boundary(self.config, "vision", route):
                    attempt_callback = inference_attempt_callback(
                        self.runtime, self.telemetry, action="vision", model=model,
                    )
                    attempt_kwargs = {"on_request_attempt": attempt_callback} if attempt_callback is not None else {}
                    generation_started.set()
                    if cancel_event is not None:
                        has_interruptible = callable(getattr(type(self.runtime), "request_interruptible", None))
                        if not has_interruptible:
                            # A runtime without interrupt support can still honor
                            # cancellation after generation by discarding its result.
                            res = self.runtime.request(
                                "/api/generate", payload, timeout=remaining_timeout, should_stop=is_cancelled,
                                **deadline_options, **attempt_kwargs,
                            )
                        else:
                            interruptible = self.runtime.request_interruptible
                            res = interruptible(
                                "/api/generate", payload, should_stop=cancel_event.is_set,
                                timeout=remaining_timeout, **deadline_options, **attempt_kwargs,
                            )
                    else:
                        res = self.runtime.request(
                            "/api/generate", payload, timeout=remaining_timeout,
                            **deadline_options, **attempt_kwargs,
                        )
                if ticket is not None:
                    ticket.complete(input_tokens=measured_usage(res, "prompt_eval_count"),
                                    output_tokens=measured_usage(res, "eval_count"),
                                    confirmed=res.get("done") is True and not res.get("_lah_retry_count")
                                        and not vision_receipt_incomplete(res))
                return res

            if resident_context is not None:
                if cpu_resource is not None:
                    return resident_error("resident_vision_unsupported", "Resident-only vision requires the owned CUDA route.")
                res = self.scheduler.submit_resident_vision(model, execute=generate, context_tokens=resident_context,
                    wait_timeout=timeout, cancel_event=cancel_event)
            elif self.scheduler is not None:
                res = self.scheduler.submit(model, source="vision", execute=generate, priority=5,
                                            wait_timeout=timeout, cancel_event=cancel_event,
                                            execution_resource=cpu_resource)
            else:
                res = generate()
            if res.get("error_code") == "execution_budget_exceeded":
                return res
            incomplete = vision_incomplete_error(res, model, cancelled=is_cancelled())
            if incomplete is not None:
                return incomplete
            if is_cancelled():
                return self.cancelled_result(model)
            generation_error = vision_generation_error(res, model)
            if generation_error:
                if resident_context is not None:
                    generation_error["retryable"] = False
                    if type(res.get("request_not_sent")) is bool:
                        generation_error["request_not_sent"] = res["request_not_sent"]
                return generation_error
            raw_output = res.get("response", "")
            if len(raw_output) > VISION_MAX_RUNTIME_OUTPUT_CHARS:
                raw_artifact_id = ""
                try:
                    raw_artifact_id = str(self.artifacts.put(raw_output[:VISION_MAX_RUNTIME_OUTPUT_CHARS], kind="vision-output"))
                except Exception:
                    pass
                return {
                    "success": False,
                    "model": model,
                    "terminal": True,
                    "retryable": False,
                    "error": "Vision runtime output exceeds the bounded response limit.",
                    "raw_output_artifact_id": raw_artifact_id,
                }
            raw_artifact_id = ""
            try:
                raw_artifact_id = str(self.artifacts.put(raw_output, kind="vision-output"))
            except Exception:
                pass
            dom_context = model_context.dom if model_context is not None else {}
            dom_elements = dom_context.get("elements", []) if isinstance(dom_context, dict) else []
            valid_element_ids = {
                str(element["element_id"])
                for element in dom_elements
                if isinstance(element, dict)
                and isinstance(element.get("element_id"), (str, int, float))
                and not isinstance(element.get("element_id"), bool)
                and str(element["element_id"])
            } if isinstance(dom_elements, list) else set()
            parsed = parse_vision_result(
                raw_output,
                strict_output_shape=bool(
                    self.config.get("ollama", {}).get("enabled", False)
                    and not isinstance(schema, dict)
                ),
                require_observation_fields=model_context is not None,
                valid_element_ids=valid_element_ids,
                observation_sources=(
                    model_context.observation_sources if model_context is not None else None
                ),
                image_size=image_size,
                custom_schema=schema if isinstance(schema, dict) else None,
            )
            if parsed.terminal:
                return {
                    "success": False,
                    "degraded": True,
                    "model": model,
                    "terminal": True,
                    "retryable": False,
                    "error": parsed.error or {"code": "malformed_vision_output", "message": "Vision output is invalid."},
                    "error_code": "vision_output_invalid",
                    "raw_output_artifact_id": raw_artifact_id,
                }
            parsed = bound_vision_result(parsed)
            result = vision_success_payload(
                model=model,
                raw_output=raw_output,
                parsed=parsed,
                prompt_context=prompt_context,
                image_artifact_id=image_artifact_id,
                bundle_artifact_id=bundle_artifact_id,
                raw_output_artifact_id=raw_artifact_id,
                identity_verified=candidate is not None,
                model_sha256=candidate.get("model_sha256") if candidate is not None else None,
                mmproj_sha256=candidate.get("mmproj_sha256") if candidate is not None else None,
            )
            if frontend_bundle:
                repo_context = None
                root = str(args.get("root") or "").strip()
                if "operation" in args:
                    fix_requested = args["operation"] == "fix"
                else:
                    fix_requested = any(
                        marker in prompt.casefold()
                        for marker in (
                            "fix", "repair", "implement", "change", "correct",
                            "oprav", "upravit", "sprav", "implementuj", "změň", "změnit",
                        )
                    )
                if root and fix_requested and self.repo_tools is not None:
                    findings = asdict(parsed).get("findings", [])
                    query = " ".join(
                        [
                            prompt,
                            *[str(item.get("finding_id", "")) for item in findings],
                            *[str(element_id) for item in findings for element_id in item.get("element_ids", [])],
                            *[str(item.get("fix_hint", "")) for item in findings],
                        ]
                    ).strip()
                    try:
                        context_result = self.repo_tools.context_pack(root, query, max_tokens=2600)
                        if isinstance(context_result, dict) and context_result.get("success", True):
                            repo_context = context_result
                    except Exception:
                        repo_context = None
                coder_context = build_coder_context(
                    asdict(parsed), frontend_bundle, repo_context=repo_context
                )
                if coder_context.get("terminal"):
                    return {
                        "success": False,
                        "model": model,
                        "terminal": True,
                        "retryable": False,
                        "error": coder_context.get("error", {}).get("message", "Invalid coder context"),
                        "error_code": coder_context.get("error", {}).get("code", "invalid_coder_context"),
                    }
                result["coder_context"] = coder_context
            return result
        except BudgetExceededError as exc:
            return exc.result()
        except QueueFullError as exc:
            return {"success": False, "model": model, "operation_not_started": True,
                    "terminal": exc.terminal, "retryable": exc.retryable, "error_code": exc.reason,
                    "admission": dict(exc.admission), "error": str(exc)}
        except SchedulerAdmissionTimeoutError as exc:
            result = exc.result(model)
            return {**result, "retryable": False} if resident_context is not None else result
        except (SchedulerCancelledError, SchedulerTimeoutError) as exc:
            cancelled = isinstance(exc, SchedulerCancelledError)
            pending = exc.state == "pending"
            done = pending or (cancelled and exc.job.done.is_set())
            return {"success": False, "model": model, "error_code": exc.error_code,
                    ("cancelled" if cancelled else "timed_out"): True, "terminal": done, "retryable": False,
                    "in_progress": not done, "outcome_unknown": not done, "cleanup_unconfirmed": not done,
                    **({"operation_not_started": True, "request_not_sent": True} if pending else {}),
                    "scheduler_job_id": exc.job_id, "scheduler_state": exc.state, "error": str(exc),
                    **({"wait_reason": exc.wait_reason} if isinstance(getattr(exc, "wait_reason", None), str) else {})}
        except Exception as exc:
            if isinstance(exc, TimeoutError) and getattr(exc, "job_id", None) is not None:
                return {"success": False, "timed_out": True, "terminal": False, "retryable": False,
                        "in_progress": True, "outcome_unknown": True, "error": str(exc),
                        "scheduler_job_id": exc.job_id, "scheduler_state": getattr(exc, "state", "unknown")}
            if generation_started.is_set():
                # A transport exception cannot establish whether inference ran.
                return {"success": False, "model": model, "outcome_unknown": True,
                        "cleanup_unconfirmed": True, "terminal": False, "retryable": False,
                        "error_code": "vision_outcome_unknown",
                        "error": "Vision generation outcome is unknown; do not repeat automatically."}
            if is_cancelled():
                return self.cancelled_result(model)
            if resident_context is not None:
                return resident_error("resident_vision_unavailable", "Resident vision could not be admitted before dispatch.")
            detail = str(exc).lower()
            transient = isinstance(exc, (TimeoutError, ConnectionError, OSError)) or any(
                marker in detail for marker in ("timeout", "timed out", "connection", "network", "handoff", "temporarily", "unavailable")
            )
            return {
                "success": False,
                "model": model,
                "terminal": not transient,
                "retryable": transient,
                "error": "Vision service temporarily unavailable; retry the request." if transient else "Vision runtime failed; inspect the configured local backend and vision model.",
            }
