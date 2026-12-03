"""Orchestration for local vision requests."""

from __future__ import annotations

import base64
import threading
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any
from .execution_admission import (admit_generation, generation_boundary, installed_policy,
                                 capability_rejection, measured_usage, model_input_tokens,
                                 qualified_generation_routes, request_budgeted)
from .request_budget import BudgetExceededError, current_execution_budget
from .scheduler import QueueFullError, SchedulerCancelledError

from .frontend_review import build_coder_context, compare_screens
from .vision_contracts import (
    VISION_MAX_RUNTIME_OUTPUT_CHARS,
    bound_vision_result,
    parse_vision_result,
)
from .vision_inputs import _retired_field_error, prepare_vision_inputs
from .vision_payload import vision_success_payload
from .vision_request import build_vision_request, select_vision_model, vision_request_timeout
from .vision_runtime import vision_capability_error, vision_generation_error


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
    ) -> None:
        self.config = config if isinstance(config, dict) else {}
        self.runtime = runtime
        self.artifacts = artifacts
        self.model_policy = model_policy
        self.repo_tools = repo_tools
        self.scheduler = scheduler
        if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, (int, float)):
            tokens = 1200
        else:
            try:
                import math
                tokens = int(max_output_tokens) if math.isfinite(max_output_tokens) else 1200
            except Exception:
                tokens = 1200
        self.max_output_tokens = max(64, tokens)

    def is_vision_enabled(self) -> bool:
        features = self.config.get("features", {})
        if isinstance(features, dict):
            return bool(features.get("vision", True))
        return True

    def configured_vision_model(self) -> str:
        models = self.config.get("models", {})
        if isinstance(models, dict):
            return str(models.get("vision", "qwen3-vl:4b") or "qwen3-vl:4b").strip()
        return "qwen3-vl:4b"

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
    def default_schema() -> dict[str, Any]:
        return {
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
            return self._run({**inherited, **comparison_args}, cancel_event=cancel_event, purpose_override="compare")

        return compare_screens(screenshots[0], screenshots[1], review=review)

    @request_budgeted
    def run(
        self,
        args: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        return self._run(args, cancel_event=cancel_event)

    def _run(
        self,
        args: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
        purpose_override: str | None = None,
    ) -> dict[str, Any]:
        """Run vision phases while preserving their established order and contracts."""
        features = self.config.get("features", {})
        if isinstance(features, dict) and not bool(features.get("vision", True)):
            return {
                "success": False,
                "unsupported": True,
                "terminal": True,
                "retryable": False,
                "error_code": "vision_disabled",
                "error": "Vision capability is disabled. Enable features.vision explicitly.",
            }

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
        purpose = str(purpose_override or args.get("operation") or "describe")
        if args.get("baseline_screenshot_artifact_id"):
            purpose = "compare"
        model, model_error = select_vision_model(args, self.config)
        if model_error:
            return model_error
        from .model_capability_matrix import VISION_PURPOSES, load_assist_manifest, select_vision_route
        manifest = load_assist_manifest(self.config)
        route = select_vision_route(
            manifest, purpose=VISION_PURPOSES.get(purpose, ""), model=model,
        )
        if route is None:
            capability = manifest.get("capabilities", {}).get("vision", {})
            reason = capability.get("reason", "insufficient_vision_task_evidence") if isinstance(capability, dict) else "insufficient_vision_task_evidence"
            return {
                "success": False, "unsupported": True, "terminal": True, "retryable": False,
                "error_code": "vision_unqualified",
                "error": "Vision task lacks current model, task-purpose, host and enforceable serving evidence.",
                "capability_reason": reason,
            }
        if args.get("baseline_screenshot_artifact_id"):
            return self._compare_artifacts(args, cancel_event)
        image_path = str(args.get("image", args.get("image_path", "")))
        prompt = str(args.get("prompt", args.get("task", "Describe this image in detail.")))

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
            default_schema=(self.default_schema() if bool(self.config.get("ollama", {}).get("enabled", False)) else None),
            image_size=image_size,
        )
        if isinstance(request_plan, dict):
            return request_plan
        payload = request_plan.payload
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
        route = {"image_count": len(payload.get("images", [])),
                 "language": str(args.get("language") or "en"), "modality": "vision"}
        qualification = None
        if installed_policy(self.config):
            # Only resource settings of this already selected model may vary.
            # Images, prompt, schema and complete-input limits stay unchanged.
            variants: list[dict[str, Any]] = [{}]
            for candidate in qualified_generation_routes(
                self.config, system=str(payload.get("system", "")), source="vision", route=route,
            ):
                if candidate.get("model") != model or candidate.get("device_kind") != "cpu":
                    continue
                parameters = candidate.get("execution_parameters", {})
                options = parameters.get("options", {}) if isinstance(parameters, Mapping) else {}
                if not isinstance(options, Mapping):
                    continue
                threads = options.get("num_thread", 1)
                if type(threads) is not int or not 1 <= threads <= 128:
                    continue
                resources = {"num_gpu": 0, "num_thread": threads}
                if options.get("native_backend_settings_hash"):
                    resources["native_backend_settings_hash"] = options["native_backend_settings_hash"]
                if resources not in variants:
                    variants.append(resources)
                if len(variants) >= 4:
                    break
            admitted = capability_rejection("No qualified vision execution fits the complete input.")
            for resources in variants:
                candidate_payload = {**payload, "options": {**payload.get("options", {}), **resources}}
                admitted = admit_generation(
                    self.config, self.runtime, model=model,
                    prompt=str(candidate_payload.get("prompt", "")), system=str(candidate_payload.get("system", "")),
                    max_tokens=int(candidate_payload.get("options", {}).get("num_predict", self.max_output_tokens)),
                    source="vision", payload=candidate_payload, route=route,
                )
                if not admitted.get("success"):
                    continue
                selected = admitted["qualification"]
                if (selected.get("device_kind") == "cpu"
                        and (type(candidate_payload["options"].get("num_gpu")) is not int
                             or candidate_payload["options"]["num_gpu"] != 0
                             or type(candidate_payload["options"].get("num_thread")) is not int
                             or not 1 <= candidate_payload["options"]["num_thread"] <= 128)):
                    admitted = capability_rejection("CPU vision needs separately qualified device and thread controls.")
                    continue
                payload, qualification = candidate_payload, selected
                break
            if qualification is None:
                return admitted
        try:
            if is_cancelled():
                return self.cancelled_result(model)
            capability_response = self.runtime.request(
                "/api/show",
                {"name": model},
                timeout=min(timeout, 1.0),
            )
            capability_error = vision_capability_error(capability_response, model)
            if is_cancelled():
                return self.cancelled_result(model)
            if capability_error:
                return capability_error
            def generate() -> dict[str, Any]:
                remaining_timeout = min(timeout, budget.deadline.remaining_seconds) if budget is not None else timeout
                if installed_policy(self.config):
                    current = admit_generation(
                        self.config, self.runtime, model=model, prompt=str(payload.get("prompt", "")),
                        system=str(payload.get("system", "")), max_tokens=payload["options"]["num_predict"],
                        source="vision", payload=payload, check_backend=True,
                        route=route,
                    )
                    if not current.get("success"):
                        return current
                ticket = None
                if budget is not None:
                    try:
                        ticket = budget.reserve(model, model_input_tokens(payload),
                                                int(payload.get("options", {}).get("num_predict", self.max_output_tokens)),
                                                kind="vision")
                    except BudgetExceededError as error:
                        return error.result()
                with generation_boundary(self.config, "vision", route):
                    if cancel_event is not None:
                        has_interruptible = callable(getattr(type(self.runtime), "request_interruptible", None))
                        if not has_interruptible:
                            # A runtime without interrupt support can still honor
                            # cancellation after generation by discarding its result.
                            res = self.runtime.request("/api/generate", payload, timeout=remaining_timeout, **deadline_options)
                        else:
                            interruptible = self.runtime.request_interruptible
                            res = interruptible("/api/generate", payload, should_stop=cancel_event.is_set, timeout=remaining_timeout, **deadline_options)
                    else:
                        res = self.runtime.request("/api/generate", payload, timeout=remaining_timeout, **deadline_options)
                if ticket is not None:
                    ticket.complete(input_tokens=measured_usage(res, "prompt_eval_count"),
                                    output_tokens=measured_usage(res, "eval_count"),
                                    confirmed=res.get("done") is True and not res.get("_lah_retry_count") and not any(res.get(key) for key in
                                        ("outcome_unknown", "cleanup_unconfirmed", "in_progress")))
                return res

            if self.scheduler is not None:
                scheduler_options = {}
                if qualification is not None and qualification.get("device_kind") == "cpu":
                    performance = qualification.get("performance", {})
                    scheduler_options["execution_resource"] = {
                        **{key: qualification[key] for key in (
                            "device_kind", "provider", "model", "qualification_id", "model_digest", "device",
                            "runtime_version", "execution_settings_hash",
                        )},
                        "required_memory_bytes": performance.get("peak_ram_bytes") or performance.get("peak_memory_bytes"),
                        "cpu_threads": payload["options"]["num_thread"], "payload": payload,
                    }
                res = self.scheduler.submit(model, source="vision", execute=generate, priority=5,
                                            wait_timeout=timeout, cancel_event=cancel_event, **scheduler_options)
            elif installed_policy(self.config):
                return {"success": False, "operation_not_started": True, "terminal": True, "retryable": False,
                        "error_code": "vision_resource_admission_unavailable",
                        "error": "Vision requires the shared resource scheduler."}
            else:
                res = generate()
            if res.get("error_code") in {"execution_budget_exceeded", "model_task_not_qualified"}:
                return res
            if any(res.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response")):
                return {"success": False, "complete": False, "model": model,
                        "error": str(res.get("error") or "Vision worker cleanup is unconfirmed.")[:2000],
                        "terminal": res.get("terminal") is True, "retryable": False,
                        **{key: res[key] for key in ("error_code", "job_id", "scheduler_job_id", "scheduler_state", "admission",
                            "outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response", "timed_out") if key in res}}
            if is_cancelled() and not any(res.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")):
                return self.cancelled_result(model)
            generation_error = vision_generation_error(res, model)
            if generation_error:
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
        except SchedulerCancelledError as exc:
            done = exc.job.done.is_set()
            return {"success": False, "cancelled": True, "terminal": done, "retryable": False,
                    "in_progress": not done, "outcome_unknown": not done, "cleanup_unconfirmed": not done,
                    "scheduler_job_id": exc.job_id, "scheduler_state": exc.state, "error": str(exc)}
        except Exception as exc:
            if isinstance(exc, TimeoutError) and getattr(exc, "job_id", None) is not None:
                return {"success": False, "timed_out": True, "terminal": False, "retryable": False,
                        "in_progress": True, "outcome_unknown": True, "error": str(exc),
                        "scheduler_job_id": exc.job_id, "scheduler_state": getattr(exc, "state", "unknown")}
            if is_cancelled():
                return self.cancelled_result(model)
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
