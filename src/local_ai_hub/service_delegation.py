from __future__ import annotations

import ast
import logging
import math
import os
import re
import shlex
import shutil
import subprocess
import threading
import time

_GENERATED_REVIEW_SCHEMA = object()
from pathlib import Path
from typing import Any

from .async_jobs import current_job_should_stop
from .cache import _completed_cache_result, stable_hash
from .execution_admission import request_budgeted
from .prompt_contracts import build_prompt
from .repository_scope import reject_retired_tenancy_fields
from .service_cancellation import _LinkedCancelEvent, resolve_request_cancel_event
from .speculative_lint import apply_path_coverage, normalize_changed_paths

logger = logging.getLogger("local_ai_hub.services")


def reason_request_error(args: dict[str, Any]) -> dict[str, Any] | None:
    """Reject malformed public reason input before either delivery path starts."""
    if "task" in args:
        code, error = "invalid_reason_input", "reason accepts problem; task is not an alias"
    else:
        problem = args.get("problem", "")
        if not isinstance(problem, str):
            code, error = "invalid_reason_input", "problem must be a string"
        elif not problem.strip():
            code, error = "empty_reason_input", "reason requires a non-empty problem"
        else:
            return None
    return {
        "success": False, "status_code": 400, "terminal": True, "retryable": False,
        "operation_not_started": True, "outcome_unknown": False,
        "error_code": code, "error": error,
    }


class ServiceDelegationMixin:
    def _request_laya_model_route(
        self,
        args: dict[str, Any],
        route: dict[str, Any],
        task: str,
        context: str,
        *,
        project_settings: Any = None,
        cancel_event: Any = None,
        decision_receipt: dict[str, bool] | None = None,
    ) -> str | None:
        """Apply a safe typed model-route advisory to a repository request."""
        from .laya_usage import record_laya_usage
        cancel_event = resolve_request_cancel_event(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            return None
        if route.get("model_override") is True or str(args.get("model", "")).strip():
            record_laya_usage(self, "model_route", "not_eligible", "explicit_model")
            return None
        root_value = args.get("root")
        if not isinstance(root_value, str) or not root_value.strip():
            record_laya_usage(self, "model_route", "not_eligible", "no_repository")
            return None
        available_routes = getattr(self, "_available_laya_model_route_options", None)
        evaluate_laya = getattr(self, "evaluate_laya_advisory", None)
        if not callable(available_routes) or not callable(evaluate_laya):
            return None

        try:
            canonical_root = str(Path(root_value).expanduser().resolve(strict=True))
            if not Path(canonical_root).is_dir():
                return None
        except (OSError, ValueError):
            return None

        evidence_ids = args.get("evidence_ids")
        if isinstance(evidence_ids, (list, tuple)):
            evidence_ids = list(dict.fromkeys(
                item.strip() for item in evidence_ids
                if isinstance(item, str) and item.strip()
            ))[:64]
        else:
            evidence_ids = []
        # Optional advice must not initiate a new repository retrieval.
        if not evidence_ids:
            record_laya_usage(self, "model_route", "not_eligible", "no_evidence")
            return None
        if not self.laya_advisory_available():
            record_laya_usage(self, "model_route", "not_eligible", "runtime_unavailable")
            return None

        evidence_store = getattr(self, "evidence_store", None)
        get_many = getattr(evidence_store, "get_many", None)
        if not callable(get_many):
            return None
        try:
            verified_rows = get_many(evidence_ids, verify=True, root=canonical_root)
            if type(verified_rows) is not list or len(verified_rows) != len(evidence_ids):
                record_laya_usage(self, "model_route", "not_eligible", "unverified_evidence")
                return None
            if not all(
                type(row) is dict
                and row.get("success") is True
                and row.get("evidence_id") == evidence_id
                and row.get("root") == canonical_root
                and row.get("stale") is False
                for row, evidence_id in zip(verified_rows, evidence_ids, strict=True)
            ):
                record_laya_usage(self, "model_route", "not_eligible", "unverified_evidence")
                return None
        except Exception:
            record_laya_usage(self, "model_route", "not_eligible", "unverified_evidence")
            return None

        task_type = str(route.get("task_type", "general"))
        complexity = str(route.get("complexity", "fast"))
        from .router import foreground_route_role
        current_role = foreground_route_role(route)
        available = available_routes(current_role, project_settings=project_settings)
        options = [option for option in ("fast", "smart", "generic") if option in available]
        baseline_suggestion = {
            "fast_code": "fast", "heavy_code": "smart",
            "reasoning": "smart", "general": "generic",
        }[current_role]
        if len(options) < 2 or baseline_suggestion not in options:
            record_laya_usage(self, "model_route", "not_eligible", "no_alternatives")
            return None

        decision = {
            "action": "evaluate_decision",
            **({"task_id": args["task_id"]} if isinstance(args.get("task_id"), str) and args["task_id"].strip() else {}),
            "decision": {
                "category": "model_route",
                "evidence_ids": evidence_ids,
                "options": options,
                "state": {
                    "task_type": task_type,
                    "complexity": complexity,
                    "semantic_required": "true" if route.get("semantic_required") is True else "false",
                    "context_present": "true" if context.strip() else "false",
                },
                "training_content": {
                    "task_input": task.encode("utf-8", errors="replace")[:4096].decode("utf-8", errors="ignore"),
                },
            },
        }
        if cancel_event is not None and cancel_event.is_set():
            return None
        from .client import CURRENT_REQUEST_CANCEL_EVENT

        # The isolated Laya worker checks request cancellation while waiting.
        # Link the caller token for this advisory without changing its parent.
        token = CURRENT_REQUEST_CANCEL_EVENT.set(cancel_event) if cancel_event is not None else None
        try:
            suggestion = evaluate_laya(
                decision,
                root=canonical_root,
                baseline={
                    "method": "model_router_classify",
                    "suggestion": baseline_suggestion,
                    "evidence_id": evidence_ids[0],
                },
            )
        except Exception as exc:
            logger.debug("Laya request-route fallback: %s", type(exc).__name__)
            return None
        finally:
            if token is not None:
                CURRENT_REQUEST_CANCEL_EVENT.reset(token)

        if cancel_event is not None and cancel_event.is_set():
            return None
        # The evaluator can choose any distinct installed option offered above.
        # Model names and role labels do not establish a quality ordering.
        if suggestion == "smart":
            target_role = current_role if current_role in {"heavy_code", "reasoning"} else "heavy_code"
        elif suggestion == "fast":
            target_role = "fast_code"
        elif suggestion == "generic":
            target_role = "general"
        else:
            return None
        try:
            selected_model = self.router.model_for_role(target_role)
            if project_settings is not None:
                selected_model, _ = self.model_policy.apply_project_settings(
                    selected_model, {"model": selected_model},
                    settings=project_settings, role=target_role,
                )
        except Exception:
            return None
        if not isinstance(selected_model, str) or not selected_model.strip():
            return None
        if decision_receipt is not None:
            decision_receipt["observed"] = True
        if selected_model == str(route.get("model", "")):
            record_laya_usage(self, "model_route", "accepted_unchanged", "same_as_baseline")
            return None
        route["model"] = selected_model
        route["laya_model_route"] = suggestion
        route["advisory_execution_role"] = target_role
        record_laya_usage(self, "model_route", "applied", "changed_route")
        return suggestion

    def _fast_plain_text_candidate(self, args: dict[str, Any], route: dict[str, Any], *,
                                   project_context: Any, laya_decided: bool) -> str | None:
        """Opt-in candidate for exactly a bounded plain-text Fast code advisory."""
        from .basalt_profiles import MINICPM_PROFILE, experimental_mini
        from .basalt_routes import configured_basalt_routes, is_basalt_model_id
        routing = self.config.get("routing", {})
        candidate = routing.get("fast_plain_text_model") if isinstance(routing, dict) else None
        if not isinstance(candidate, str) or not experimental_mini(candidate):
            return None
        if (laya_decided or routing.get("prefer_resident_model") is True
                or route.get("model_override") is True or route.get("resident_optimization")
                or route.get("advisory_execution_role") or route.get("laya_model_route")
                or args.get("model") or args.get("conversation") or args.get("profile")
                or args.get("format") is not None or args.get("json_schema") is not None
                or any(key in args for key in ("tools", "tool_choice", "images", "response_format", "raw", "thinking_budget_tokens", "reasoning_effort"))
                or args.get("delivery", "sync") != "sync"
                or type(args.get("max_tokens")) is not int or args["max_tokens"] <= 0
                or route.get("task_type") != "code" or route.get("complexity") != "fast"
                or route.get("semantic_required") is not False
                or route.get("exceeds_fast_context_limit") is not False
                or type(route.get("input_chars")) is not int
                or args.get("operation", "code") not in ("code", "delegate")):
            return None
        # A supplied root with unresolved or project-local settings is not
        # permission to change its chosen model. Use the existing resolution;
        # never reopen a project's files just to test this optional route.
        if args.get("root") or args.get("cwd"):
            resolution = getattr(project_context, "resolution", None)
            if (getattr(resolution, "active_sources", None) != ("defaults",)
                    or getattr(resolution, "error_codes", None) != ()):
                return None
        original = route.get("model")
        if (not isinstance(original, str) or not original or original == candidate
                or original != self.router.model_for_role("fast_code") or is_basalt_model_id(original)):
            return None
        native_routes = configured_basalt_routes(self.config)
        configured = native_routes.get(candidate)
        if (original in native_routes or not configured
                or configured.get("context_tokens") not in (32768, 65536)):
            return None
        resilience = self.config.get("resilience", {})
        mappings = resilience.get("model_fallbacks", {}) if isinstance(resilience, dict) else {}
        if (not isinstance(mappings, dict) or mappings.get(candidate) != [original]
                or tuple(self._fallback_models(candidate)) != (original,)):
            return None
        provider = getattr(getattr(self.runtime, "fast", self.runtime), "basalt", None)
        route_lookup = getattr(provider, "route_for_model", None)
        if not callable(route_lookup):
            return None
        try:
            native_route = route_lookup(candidate)
            native = native_route.native
            if (native_route.logical_model != candidate or native.native_profile != MINICPM_PROFILE
                    or native.context != configured["context_tokens"] or native.kv != "fp16"
                    or native.vision or native_route.allow_tools or native_route.allow_images):
                return None
        except (AttributeError, TypeError, ValueError, RuntimeError, OSError):
            return None
        return candidate

    def _fast_plain_text_fits(self, candidate: str, package: Any, args: dict[str, Any]) -> bool:
        """One conservative pure preselection check; physical admission remains downstream."""
        from .budget import estimate_tokens
        from .caveman_instructions import caveman_flags, compact_local_prompt
        from .execution_admission import model_input_tokens
        from .request_budget import current_execution_budget
        try:
            max_tokens = args["max_tokens"]
            saving = self.config.get("token_saving", {})
            if max_tokens > int(saving.get("max_local_output_tokens", 32768)):
                return False
            input_enabled, output_enabled = caveman_flags(self.config, candidate)
            prompt, system = compact_local_prompt(
                package.user, package.system, input_enabled=input_enabled,
                output_enabled=output_enabled, structured=False,
            )
            payload, profile = self.model_policy.apply_payload(
                candidate, {"model": candidate, "prompt": prompt, "system": system, "think": False,
                            "stream": False, "options": {"num_predict": max_tokens,
                                                          "temperature": float(args.get("temperature", 0.15))}},
                role="code", task_strategy="fast",
                input_tokens=estimate_tokens(prompt) + estimate_tokens(system), output_tokens=max_tokens,
                preserve_explicit_think=True,
                # Unknown physical headroom is conservatively handled by the
                # normal policy; never add a GPU probe to candidate selection.
            )
            input_count = model_input_tokens(payload)
            if input_count > min(profile.prompt_budget_tokens, int(saving.get("max_local_input_tokens", 56000))):
                return False
            budget = current_execution_budget()
            if budget is None:
                return False
            view = budget.snapshot()
            limits, usage = view["limits"], view["usage"]
            return bool(not view["cancelled"] and view["remaining_seconds"] > 0
                        and input_count <= limits["max_input_tokens_per_call"]
                        and usage["input_tokens"] + input_count <= limits["max_input_tokens"]
                        and usage["output_tokens"] + max_tokens <= limits["max_output_tokens"]
                        and usage["model_calls"] + 1 <= limits["max_model_calls"]
                        and usage["model_switches"] + int(bool(view["last_model"]) and view["last_model"] != candidate)
                            <= limits["max_model_switches"])
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RuntimeError, OSError):
            return False

    def _resolve_local_task_project(self, root: Any) -> tuple[Any | None, str, str, str]:
        root_value = str(root or "").strip()
        if not root_value:
            return None, "", "", ""
        try:
            from .project_config import resolve_project_context
            from .state_paths import configured_state_dir

            project = resolve_project_context(
                root_value,
                configured_state_dir(getattr(self, "config", {}), create=False),
            )
        except (OSError, ValueError) as project_exc:
            logger.debug(
                "Project task context unavailable (%s)",
                type(project_exc).__name__,
            )
            return None, "", "", ""

        snapshot = self.repo_tools.git_snapshot(root_value)
        revision = str(getattr(snapshot, "repository_revision", "") or "")[:200]
        namespace = str(project.coordination_id or "")
        return project, project.config_digest, namespace, revision

    @request_budgeted
    def delegate(
        self, args: dict[str, Any], *, cancel_event: threading.Event | None = None,
        laya_checked: bool = False, advisory_execution_role: str | None = None,
    ) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        cancel_event = resolve_request_cancel_event(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "operation_not_started": True, "reason": "cancelled"}
        if "prompt" in args:
            return {"success": False, "error": "delegate accepts task; prompt is not an alias"}
        if bool(args.get("conversation", False)):
            if str(args.get("profile", "")).strip():
                return self._conversation_error("", "conversations do not support profiles")
            if str(args.get("delivery", "sync")).strip().lower() != "sync":
                return self._conversation_error("", "conversations require delivery=sync")
        if str(args.get("profile", "")).strip():
            return self.delegate_profile(args, **({"cancel_event": cancel_event} if cancel_event is not None else {}))
        project_context, project_config_digest, project_namespace, project_revision = self._resolve_local_task_project(
            args.get("root") or args.get("cwd", "")
        )
        project_settings = project_context.settings if project_context is not None else None
        project_error_codes = getattr(getattr(project_context, "resolution", None), "error_codes", ())
        if not isinstance(project_error_codes, (list, tuple)):
            project_error_codes = ()
        project_warning = ""
        if project_error_codes:
            safe_codes = [
                code[:80] for code in (str(value) for value in project_error_codes[:8])
                if re.fullmatch(r"[A-Za-z0-9_.-]+", code)
            ]
            code_summary = ", ".join(safe_codes)
            project_warning = "Project settings invalid; defaults used" + (f" (codes: {code_summary})" if code_summary else ".")

        def attach_project_warning(result: dict[str, Any]) -> dict[str, Any]:
            if project_warning:
                warnings = result.get("warnings", [])
                warnings = list(warnings) if isinstance(warnings, (list, tuple)) else []
                warnings.append(project_warning)
                result["warnings"] = warnings
            return result

        task = args.get("task", "")
        context_value = args.get("context", "")
        if not isinstance(task, str):
            return {"success": False, "error": "task must be a string"}
        if not isinstance(context_value, str):
            return {"success": False, "error": "context must be a string"}
        if bool(args.get("conversation", False)):
            task = task.strip()
            if not task:
                return self._conversation_error("", "task is required")
        context = context_value
        task_type_override = str(args.get("task_type", "auto"))
        complexity_override = str(args.get("complexity", "auto"))
        route = self.router.classify(task, context, task_type_override, complexity_override)
        try:
            if advisory_execution_role is not None:
                if not laya_checked or advisory_execution_role not in {"fast_code", "heavy_code", "reasoning", "general"}:
                    raise ValueError("Invalid advisory execution role")
                selected = self.router.model_for_role(advisory_execution_role)
                if project_settings is not None:
                    selected, _ = self.model_policy.apply_project_settings(
                        selected, {"model": selected}, settings=project_settings, role=advisory_execution_role,
                    )
                if not selected or selected != args.get("model"):
                    raise ValueError("Advisory model no longer matches the configured role")
                route = {**route, "model": selected, "model_override": True,
                         "advisory_execution_role": advisory_execution_role}
            else:
                route = self.router.apply_model_override(route, str(args.get("model", "")))
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "model_override_not_configured",
                    "status_code": 400, "terminal": True, "retryable": False}
        if route.get("model_override") is not True:
            route = self._resident_optimize(route, task_type_override, complexity_override)
        task_type = route["task_type"]
        routing = self.config.get("routing", {})
        fast_plain_opted_in = bool(isinstance(routing, dict) and routing.get("fast_plain_text_model"))
        route_decision = {} if fast_plain_opted_in else None
        laya_model_route = None if laya_checked or route.get("model_tier") == "max" or route.get("fallback_used") is True else self._request_laya_model_route(
            args, route, task, context, project_settings=project_settings, cancel_event=cancel_event,
            **({"decision_receipt": route_decision} if route_decision is not None else {}),
        )
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "operation_not_started": True, "reason": "cancelled"}
        from .router import foreground_route_role
        project_role = foreground_route_role(route)
        if project_settings is not None and route.get("model_override") is not True:
            route["model"], _project_payload = self.model_policy.apply_project_settings(
                route["model"], {"model": route["model"]},
                settings=project_settings, role=project_role,
            )
        operation = str(args.get("operation") or task_type).strip().lower()

        def delegate_package(model: str):
            return build_prompt(
                operation=operation,
                model=model,
                role=task_type,
                profile=str(getattr(self, "config", {}).get("_hardware", {}).get("profile", "auto")),
                task=task,
                context=context,
                changed_paths=args.get("changed_paths") or (),
                evidence_ids=args.get("evidence_ids") or (),
                acceptance_criteria=args.get("acceptance_criteria") or (),
                repository_revision=str(args.get("repository_revision", "")),
                static_facts=str(args.get("static_facts", "")),
            )

        candidate = (self._fast_plain_text_candidate(
            args, route, project_context=project_context,
            laya_decided=laya_checked or bool(route_decision and route_decision.get("observed")) or laya_model_route is not None,
        ) if fast_plain_opted_in else None)
        package = delegate_package(candidate or route["model"])
        if candidate is not None:
            if self._fast_plain_text_fits(candidate, package, args):
                route = {**route, "original_model": route["model"], "model": candidate,
                         "fast_plain_text_model": candidate}
            else:
                package = delegate_package(route["model"])
        system = package.system
        trace_system = system
        # Keep the compact transcript and response style, but retain supplied
        # typed metadata in the user turn so follow-ups do not lose evidence.
        prompt = (
            self._conversation_user_prompt(task, context) + package.conversation_metadata
            if bool(args.get("conversation", False)) else package.user
        )
        auto_output = "max_tokens" not in args and not args.get("conversation")
        max_tokens = int(args.get("max_tokens", 8192 if task_type == "review" else 4096))
        temperature = float(args.get("temperature", 0.15))
        source = f"delegate:{task_type}"
        priority = int(args.get("priority", 5))
        # Delegation is a local advisory answer. Keep it usable without a
        # model-quality receipt; the final transport still enforces the exact
        # selected model, local provider, request budget and context envelope.
        route["advisory_model"] = str(route.get("model") or "")
        route["local_only"] = True
        if bool(args.get("conversation", False)):
            if project_settings is not None:
                _conversation_model, project_payload = self.model_policy.apply_project_settings(
                    route["model"], {"model": route["model"], "system": system},
                    settings=project_settings, role=project_role, preserve_model=True,
                )
                system = str(project_payload.get("system", system))
            result = self._start_conversation(
                prompt=prompt, route=route, system=system, max_tokens=max_tokens,
                temperature=temperature, source=source, priority=priority, trace_system=trace_system,
                cancel_event=cancel_event,
            )
            return attach_project_warning(result)
        format_val = args.get("json_schema")
        if format_val is None:
            format_val = args.get("format")
        result = self._generate(
            route["model"], prompt, system,
            max_tokens, temperature, source=source, priority=priority,
            semantic_query=task, semantic_context_fingerprint=stable_hash(context),
            format=format_val,
            validate_output_schema=args.get("_generated_review_schema") is not _GENERATED_REVIEW_SCHEMA,
            project_settings=project_settings,
            project_role=project_role,
            project_config_digest=project_config_digest,
            project_namespace=project_namespace,
            repository_revision=project_revision or str(args.get("repository_revision", "")),
            use_cache=project_context is None or bool(project_namespace),
            route=route,
            **({"adaptive_output": True} if auto_output else {}),
            **({"cancel_event": cancel_event} if cancel_event is not None else {}),
        )
        result = dict(result)
        # Reasoning traces are internal diagnostics, not user-facing answers.
        result.pop("thinking", None)
        if cancel_event is not None and cancel_event.is_set() and result.get("success") is True:
            return attach_project_warning({"success": False, "cancelled": True, "reason": "cancelled", "route": route})
        if result.get("cancelled") is True:
            result["route"] = route
            return attach_project_warning(result)
        if laya_model_route is not None:
            result["laya_model_route"] = laya_model_route
        if isinstance(result, dict) and result.get("success", "error" not in result):
            result["advisory_only"] = True
        result["route"] = route
        return attach_project_warning(result)

    def delegate_profile(
        self, args: dict[str, Any], *, cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        profile_name = str(args.get("profile", "")).strip()
        cancel_event = resolve_request_cancel_event(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "operation_not_started": True, "reason": "cancelled"}
        if not self.profile_catalog.enabled:
            return {"success": False, "unsupported": True, "error": "Ollama subagent profiles disabled"}
        requested_model = args.get("model")
        if requested_model is None:
            requested_model = ""
        if type(requested_model) is not str:
            return {"success": False, "operation_not_started": True, "error": "model must be a configured model tag"}
        if requested_model:
            try:
                requested_model = self.router.apply_model_override({}, requested_model).get("model", "")
            except ValueError as exc:
                return {"success": False, "operation_not_started": True, "error": str(exc)}
        root = str(args.get("root", "")).strip()
        task = str(args.get("task", ""))
        candidate = str(args.get("candidate", ""))
        context = str(args.get("context", ""))
        if not task.strip() and candidate and args.get("operation") == "review":
            task = "Review the supplied code for actionable defects."
        # The named profile uses the same typed prompt metadata as ordinary
        # delegation; it does not change repository or tool authorization.
        prompt_metadata = {
            "changed_paths": args.get("changed_paths") or (),
            "evidence_ids": args.get("evidence_ids") or (),
            "acceptance_criteria": args.get("acceptance_criteria") or (),
            "repository_revision": str(args.get("repository_revision", "")),
            "static_facts": str(args.get("static_facts", "")),
        }
        if root:
            if self.tool_agent is None:
                return {"success": False, "unsupported": True, "error": "read-only Ollama tool agent unavailable"}
            return self.tool_agent.run_profile(
                profile_name,
                task,
                root,
                workspace=args.get("workspace"),
                seed_context="\n\n".join(part for part in (context, "CANDIDATE:\n" + candidate if candidate else "") if part),
                priority=int(args.get("priority", 5)),
                **({"prompt_metadata": prompt_metadata} if any(prompt_metadata.values()) else {}),
                **({"model_override": requested_model} if requested_model else {}),
                **({"cancel_event": cancel_event} if cancel_event is not None else {}),
            )

        # Repository profiles resolve their model in run_profile.
        try:
            profile, _available = self.profile_catalog.resolve_for_runtime(
                profile_name, self.runtime, **({"model_override": requested_model} if requested_model else {}),
            )
        except ValueError as exc:
            return {"success": False, "unsupported": True, "error": str(exc)}

        selected_model = profile.model
        package = build_prompt(
            operation=str(args.get("operation") or profile.role or "delegate"),
            model=selected_model,
            profile=str(getattr(self, "config", {}).get("_hardware", {}).get("profile", "auto")),
            task=task,
            context=context + (f"\nCANDIDATE:\n{candidate}" if candidate else ""),
            **prompt_metadata,
        )
        result = self._generate(
            selected_model,
            package.user,
            self.profile_catalog.system_contract(profile, task, prompt=package.system),
            int(args.get("max_tokens", 0) or profile.max_tokens),
            profile.temperature,
            source=f"profile:{profile.name}", priority=int(args.get("priority", 5)),
            route={"model_override": True},
            semantic_query=task,
            semantic_context_fingerprint=stable_hash(context + candidate),
            **({"cancel_event": cancel_event} if cancel_event is not None else {}),
        )
        if cancel_event is not None and cancel_event.is_set() and result.get("success") is True:
            return {"success": False, "cancelled": True, "reason": "cancelled"}
        result.update({
            "profile": profile.name,
            "language": self.profile_catalog.detect_language(task),
            "advisory_only": profile.advisory_only,
            "declared_model": profile.declared_model,
            "resolved_model": selected_model,
            "model_fallback": False if requested_model else profile.model_fallback,
            "model_fallback_reason": "" if requested_model else profile.model_fallback_reason,
            "tools_used": [],
        })
        return result

    @request_budgeted
    def review(self, args: dict[str, Any], *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        if "context" in args:
            return {"success": False, "error": "review accepts code; context is not an alias"}
        code = args.get("code", "")
        instructions = args.get("instructions", "Review the supplied code or diff and report actionable defects only.")
        if not isinstance(code, str):
            return {"success": False, "error": "code must be a string"}
        if not isinstance(instructions, str):
            return {"success": False, "error": "instructions must be a string"}
        payload = {key: value for key, value in args.items() if key not in {"code", "instructions"}}
        if (args.get("json_schema") is None and args.get("format") is None):
            payload["_generated_review_schema"] = _GENERATED_REVIEW_SCHEMA
        payload["task_type"] = "review"
        default_format = args.get("json_schema") is None and args.get("format") in (None, "json")
        format_instruction = (
            "\nReturn a JSON object with verdict (pass or fail) and findings. "
            "Each finding has title, body, and citation with path, line, and quote. "
        ) if default_format else "\nFollow the requested output format. "
        payload["task"] = instructions + format_instruction + (
            "Use the supplied file path, post-image line number, and exact full source line. "
            "Cite an added line when the diff has additions. "
            "Use a descriptive title and a body explaining the defect and impact in words. Keep citations out of the body. "
            "Trace each suspected defect through all guards and exception paths first. "
            "For a validation bug give one concrete input, the actual outcome and the required outcome. "
            "Cite the condition that permits the bug and name its exact variable in the body. "
            "A rejected invalid input is not evidence that validation accepts it. "
            "Omit speculative findings and report each distinct defect once. "
            "Never invent a citation when the source lacks one."
        )
        if default_format:
            payload["task"] += (" A fail verdict requires at least one cited finding. "
                                "Use pass with an empty findings array only when no defects are found.")
        payload["context"] = code
        payload["operation"] = str(args.get("operation", "review"))
        default_review = not payload.get("format") and not payload.get("json_schema")
        json_review = default_review and "json.loads(" in code and "raise " in code
        counterexamples = []
        if default_review and not json_review and not args.get("changed_paths"):
            from .semantic_quality import python_review_counterexamples
            counterexamples = python_review_counterexamples(code)
            if counterexamples:
                payload["task"] += (
                    "\nCheck this candidate against the code. Cite the offending line if confirmed. "
                    "Do not repeat a candidate that does not contradict the function's behavior or contract. "
                    + counterexamples[0]["body"]
                )
        if json_review:
            from .semantic_quality import json_boolean_evidence, json_review_hints
            import json
            observations = json_boolean_evidence(code) if not args.get("changed_paths") else []
            payload.setdefault("temperature", 0.0)
            default = instructions in ("Report actionable defects only.",
                                       "Review the supplied code or diff and report actionable defects only.")
            payload["task"] = ("" if default else instructions + "\n") + (
                "Report only demonstrated bugs. Rejecting invalid input is correct. "
                'If no concrete counterexample is proven, use {"verdict":"pass","findings":[]}. '
                "For a failure supply Input: Actual: Expected: in body.\n" + json_review_hints(code)
                + "\nCheck these static observations if any: " + json.dumps(observations, separators=(",", ":"))
            )
        elif default_format:
            payload["task"] += (
                "\nFor JSON validation findings use this exact body format: "
                "Input: <concrete JSON or text> Actual: <observed branch and result> "
                "Expected: <required result>. If a guard rejects the input, do not claim it was accepted."
            )
        if payload.get("format") is None and payload.get("json_schema") is None:
            citation = {"type": "object", "properties": {
                "path": {"type": "string"}, "line": {"type": "integer", "minimum": 1},
                "quote": {"type": "string"}}, "required": ["path", "line", "quote"], "additionalProperties": False}
            from .semantic_quality import _review_source_lines, _len_boundary_expanded, _parseable_python_excerpts, review_arithmetic_risks

            source_lines = _review_source_lines(code, args.get("changed_paths", ())) or {}
            citation_lines = _review_source_lines(code, args.get("changed_paths", ()), added_only=True) or source_lines
            if citation_lines and all(path == "input" for path, _ in citation_lines):
                payload["task"] += (
                    '\nThis unnamed excerpt has the literal citation path "input". '
                    'Set citation.path to "input", count lines from 1, and copy the entire '
                    'source line into citation.quote including its leading spaces.'
                )
            if _parseable_python_excerpts(source_lines):
                payload["task"] += ("\nThe supplied Python excerpts parse successfully. "
                                    "Do not report syntax errors in those excerpts without a parser diagnostic.")
            risks = review_arithmetic_risks(code, source_lines=citation_lines)
            if risks:
                import json
                payload["task"] += ("\nCheck these possible zero divisors for ordinary numeric operands. "
                                    "Use the exact cited line if applicable. " + json.dumps(risks, ensure_ascii=False, separators=(",", ":")))
            if _len_boundary_expanded(code):
                payload["task"] += ("\nA comparison changed from < len(...) to <= len(...). "
                                    "Check whether the new end boundary can be used as an index.")
            if json_review:
                # Avoid one grammar alternative per source line. The semantic
                # gate still verifies the exact quote, path and line afterwards.
                citation["properties"]["path"]["enum"] = list(dict.fromkeys(p for p, _ in citation_lines)) or ["input"]
            elif 0 < len(citation_lines) <= 64 and sum(len(path) + len(line) for (path, _), line in citation_lines.items()) <= 16384:
                citation = {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "line": {"type": "integer"},
                                   "quote": {"type": "string"}},
                    "required": ["path", "line", "quote"], "additionalProperties": False,
                    "anyOf": [{"type": "object", "required": ["path", "line", "quote"],
                               "additionalProperties": False, "properties": {
                        "path": {"const": path}, "line": {"const": number}, "quote": {"const": line},
                    }} for (path, number), line in citation_lines.items()],
                }
            finding = {"type": "object", "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 140},
                "body": {"type": "string", "minLength": 1, "maxLength": 800}, "citation": citation},
                "required": ["title", "body", "citation"], "additionalProperties": False}
            payload["format"] = {"type": "object", "anyOf": [
                {"type": "object", "properties": {
                    "verdict": {"const": "pass"},
                    "findings": {"type": "array", "maxItems": 0}},
                 "required": ["verdict", "findings"], "additionalProperties": False},
                {"type": "object", "properties": {
                    "verdict": {"const": "fail"},
                    "findings": {"type": "array", "items": finding, "minItems": 1, "maxItems": 32}},
                 "required": ["verdict", "findings"], "additionalProperties": False},
            ]}
        result = self.delegate(payload, cancel_event=cancel_event) if cancel_event is not None else self.delegate(payload)
        if not isinstance(result, dict) or result.get("success") is not True:
            return result
        from .semantic_quality import semantic_job_pending

        if semantic_job_pending(result):
            return {**result, "advisory_only": True, "review_status": "pending"}
        if not default_format:
            # The caller's format may have no verdict or citation fields.
            # Generation validates an explicit JSON schema independently.
            return {**result, "advisory_only": True, "review_status": "custom_format",
                    "review_consistency": {"usable": None, "reason": "custom_output_format",
                                           "semantic_truth_verified": False, "advisory_only": True}}
        from .semantic_quality import (
            assess_review_consistency, constrain_semantic_quality, optional_advisory_assessment,
            reject_invalid_semantic_output,
        )
        result = dict(result)
        quality = optional_advisory_assessment(assess_review_consistency, result, args.get("changed_paths", ()), source_diff=code)
        if counterexamples:
            result["static_findings"] = counterexamples
            if not quality.get("finding_count"):
                quality.update(usable=False, reason="static_counterexample_requires_review")
                result["quality_warning"] = "Review this static counterexample: " + counterexamples[0]["body"]
        if json_review and observations:
            result["static_findings"] = observations
            if not quality.get("finding_count"):
                quality.update(usable=False, reason="static_counterexample_requires_review")
                result["quality_warning"] = (
                    "The model missed a source-based counterexample. Verify this finding before approval: "
                    + observations[0]["body"]
                )
        # Reasoning traces can be large and contain unverified intermediate
        # claims. Review clients receive the final report and quality gates.
        result.pop("thinking", None)
        prior = result.get("semantic_quality") or {}
        prior_reason = prior.get("bypass_reason", prior.get("reason")) if isinstance(prior, dict) else None
        if (quality.get("usable") and quality.get("finding_count", 0) > 0
                and quality.get("citation_scope") == "supplied_diff_line_and_quote" and prior_reason == "unrelated_output"):
            # Generic prose path matching can mistake expressions such as
            # `try/except` for paths. Exact diff citations were checked above.
            for field in ("semantic_quality", "quality_warning", "bypass_reason"):
                result.pop(field, None)
        result["advisory_only"] = True
        result["review_consistency"] = quality
        result["semantic_quality"] = constrain_semantic_quality(quality, result)
        result["review_status"] = "usable_advisory" if result["semantic_quality"].get("usable") else "requires_verification"
        if not quality["usable"]:
            warning = f"advisory review requires verification: {quality['reason']}"
            result["quality_warning"] = "; ".join(filter(None, (result.get("quality_warning"), warning)))
            result.setdefault("bypass_reason", quality["reason"])
        # Preserve the advisory for callers when only its citation is
        # invalid. The quality flag remains false.
        if (result["semantic_quality"].get("bypass_reason") or result["semantic_quality"].get("reason")) == "invalid_citation":
            return result
        return reject_invalid_semantic_output(result, result["semantic_quality"],
                                              require_structured=bool(args.get("json_schema") or (args.get("format") and args.get("format") != "text")),
                                              custom_format=isinstance(args.get("format") or args.get("json_schema"), dict))

    @request_budgeted
    def reason(self, args: dict[str, Any], *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        error = reason_request_error(args)
        if error is not None:
            return error
        problem = args["problem"]
        payload = {key: value for key, value in args.items() if key != "problem"}
        payload["task_type"] = "reasoning"
        payload["task"] = problem
        payload["operation"] = str(args.get("operation", "reason"))
        if cancel_event is not None:
            return self.delegate(payload, cancel_event=cancel_event)
        return self.delegate(payload)

    def distill_command_error(
        self, failure: dict[str, Any], *, cancel_event: threading.Event | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        """Use the local task route only when command parsing found no coordinates."""
        if cancel_event is None:
            from .client import CURRENT_REQUEST_CANCEL_EVENT
            cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
        summary = str(failure.get("summary", "")).strip()[:800]
        if not summary or (cancel_event is not None and cancel_event.is_set()):
            return ""
        request = {
            "problem": "Summarize this unstructured command failure in one actionable sentence. Do not invent a file, line, test, or fix.",
            "context": summary,
            "max_tokens": 120,
            "complexity": "simple",
        }
        timer = None
        effective_cancel = cancel_event
        diagnostic_deadline = None
        if timeout_seconds is not None:
            import math
            if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 30:
                return ""
            deadline_event = threading.Event()
            effective_cancel = _LinkedCancelEvent(deadline_event, cancel_event.is_set) if cancel_event is not None else deadline_event
            diagnostic_deadline = time.monotonic() + float(timeout_seconds)
            timer = threading.Timer(float(timeout_seconds), deadline_event.set)
            timer.daemon = True
            timer.start()
        try:
            result = self.reason(request, cancel_event=effective_cancel) if effective_cancel is not None else self.reason(request)
        finally:
            if timer is not None:
                timer.cancel()
        if ((effective_cancel is not None and effective_cancel.is_set())
                or (diagnostic_deadline is not None and time.monotonic() >= diagnostic_deadline)):
            return ""
        if not isinstance(result, dict) or result.get("success") is not True or not isinstance(result.get("text"), str):
            return ""
        return result["text"].strip()[:300]

    @request_budgeted
    def second_opinion(self, args: dict[str, Any], *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        cancel_event = resolve_request_cancel_event(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "operation_not_started": True, "reason": "cancelled"}
        question = str(args.get("question", "") or args.get("task", "") or args.get("prompt", ""))
        candidate = str(args.get("candidate", "") or args.get("code", ""))
        context = str(args.get("context", "") or args.get("text", ""))
        focus = str(args.get("focus", "correctness, missing assumptions, edge cases, and alternative explanations"))
        route = self.router.classify(
            f"{question}\n{focus}",
            f"{candidate}\n{context}",
            "reasoning",
            str(args.get("complexity", "auto")),
        )
        requested_model = str(args.get("model", "")).strip()
        try:
            route = self.router.apply_model_override(route, requested_model)
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "model_override_not_configured",
                    "status_code": 400, "terminal": True, "retryable": False}
        project_context, _, _, _ = self._resolve_local_task_project(args.get("root", ""))
        project_settings = project_context.settings if project_context is not None else None
        laya_model_route = self._request_laya_model_route(
            args,
            route,
            f"{question}\n{focus}",
            f"{candidate}\n{context}",
            project_settings=project_settings, cancel_event=cancel_event,
        )
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "operation_not_started": True, "reason": "cancelled"}
        model = str(route["model"])
        route["advisory_model"] = model
        route["local_only"] = True
        package = build_prompt(
            operation="second_opinion",
            model=model,
            role="reasoning",
            profile=str(getattr(self, "config", {}).get("_hardware", {}).get("profile", "auto")),
            task=question,
            context=f"CANDIDATE ANSWER / PLAN:\n{candidate}\n\nADDITIONAL CONTEXT:\n{context}",
            changed_paths=args.get("changed_paths") or (),
            static_facts=f"FOCUS: {focus}",
        )
        result = self._generate(
            model, package.user, package.system,
            int(args.get("max_tokens", 4096)), float(args.get("temperature", 0.2)),
            source="second-opinion", priority=int(args.get("priority", 6)),
            allow_model_fallback=not bool(requested_model),
            **({"adaptive_output": True} if "max_tokens" not in args else {}),
            semantic_query=f"{question}\n{focus}", semantic_context_fingerprint=stable_hash({"candidate": candidate, "context": context}),
            route=route,
            **({"cancel_event": cancel_event} if cancel_event is not None else {}),
        )
        if cancel_event is not None and cancel_event.is_set() and result.get("success") is True:
            return {"success": False, "cancelled": True, "reason": "cancelled", "route": route}
        if result.get("cancelled") is True:
            result["route"] = route
            return result
        result["route"] = route
        if result.get("success") is True:
            result["advisory_only"] = True
        if laya_model_route is not None:
            result["laya_model_route"] = laya_model_route
        return result

    @request_budgeted
    def speculative_draft(self, args: dict[str, Any], *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        """Return a bounded advisory draft with accurately scoped verification."""

        reject_retired_tenancy_fields(args)
        cancel_event = resolve_request_cancel_event(cancel_event)
        aliases = {"prompt", "path", "cwd"} & args.keys()
        if aliases:
            return {"success": False, "error": "speculative_draft rejects aliases: " + ", ".join(sorted(aliases))}
        for flag in ("use_cascade", "smart_review", "verify_tests"):
            if flag in args and type(args[flag]) is not bool:
                return {"success": False, "error_code": "invalid_request", "error": f"{flag} must be a boolean",
                        "terminal": True, "retryable": False}
        max_tokens = args.get("max_tokens", 2048)
        if type(max_tokens) is not int or max_tokens < 1:
            return {"success": False, "error_code": "invalid_request", "error": "max_tokens must be a positive integer",
                    "terminal": True, "retryable": False, "operation_not_started": True}

        def unresolved(result: Any) -> bool:
            return (not isinstance(result, dict) or result.get("success") is not True
                    or not _completed_cache_result(result))

        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "reason": "cancelled"}
        task = args.get("task", "")
        file_path = args.get("file", "")
        context = args.get("context", "")
        root = args.get("root", ".")
        if not isinstance(task, str) or not isinstance(file_path, str) or not isinstance(context, str) or not isinstance(root, str):
            return {"success": False, "error": "task, file, context, and root must be strings"}
        resolved_root = None

        if args.get("verify_tests") is True:
            from .repository_scope import RepositoryScopeError, authorized_repository_root
            from .speculative_workspace import _relative_target
            if not args.get("root") or not file_path:
                return {"success": False, "error_code": "invalid_request", "operation_not_started": True,
                        "error": "Draft verification requires an explicit root and relative file."}
            try:
                # Preserve link components for the authorization check.
                resolved_root = Path(authorized_repository_root(self.config, str(Path(root).absolute())))
                file_path = _relative_target(file_path)
            except (RepositoryScopeError, OSError, ValueError):
                return {"success": False, "error_code": "draft_scope_denied", "operation_not_started": True,
                        "terminal": True, "retryable": False,
                        "error": "Draft verification requires an authorized root and repository-relative file."}

        if not task:
            return {"success": False, "error": "task is required"}

        models_cfg = self.config.get("models", {}) if isinstance(self.config.get("models"), dict) else {}
        selected_model = args.get("model")
        if selected_model is not None and (not isinstance(selected_model, str) or not selected_model or
                selected_model != selected_model.strip() or chr(0) in selected_model):
            return {"success": False, "error_code": "invalid_model", "error": "model must be a valid model name",
                    "terminal": True, "retryable": False}
        fast_model = (selected_model
                      or (self.router.model_for_role("primary") if args.get("use_cascade") is True else "")
                      or self.router.model_for_role("fast_code"))
        draft_model = str(args.get("draft_model") or models_cfg.get("draft_code", "")).strip()
        direct_options = {"allow_model_fallback": not bool(selected_model), "route": {
            "task_type": "code", "purpose": "local_ai_task.speculative_draft",
            "model": fast_model, "advisory_model": fast_model, "local_only": True,
            **({"model_override": True} if selected_model else {}),
        }}
        use_cascade = args.get("use_cascade", False)
        cascade_options = {"allow_model_fallback": False}
        cascade_layers: list[str] = []
        laya_model_route = None
        if not selected_model and not use_cascade and not str(args.get("draft_model", "")).strip() and root.strip():
            try:
                route = self.router.classify(task, context, "code", "fast")
                route["complexity"] = "fast"
                route["model"] = fast_model
                laya_model_route = self._request_laya_model_route(
                    {**args, "changed_paths": [file_path] if file_path else []},
                    route,
                    task,
                    context,
                    cancel_event=cancel_event,
                )
                if laya_model_route is not None:
                    fast_model = str(route["model"])
                    direct_options["route"].update(model=fast_model, advisory_model=fast_model)
            except Exception:
                laya_model_route = None

        if use_cascade and draft_model and draft_model != fast_model:
            # Tier 1: Draft model generates rapid candidate patch
            draft_package = build_prompt(
                operation="speculative_draft",
                model=draft_model,
                role="code",
                profile=str(getattr(self, "config", {}).get("_hardware", {}).get("profile", "auto")),
                task=task,
                context=f"FILE: {file_path}\n\n{context}",
                changed_paths=[file_path] if file_path else (),
            )
            draft_res = self._generate(
                draft_model,
                draft_package.user,
                draft_package.system + " Return the minimal candidate code or diff.",
                min(max_tokens, 1024),
                float(args.get("temperature", 0.1)),
                source="speculative-draft:tier1",
                priority=5,
                **{**cascade_options, "route": {
                    "task_type": "code", "purpose": "local_ai_task.speculative_draft",
                    "model": draft_model, "advisory_model": draft_model, "local_only": True,
                }},
                **({"cancel_event": cancel_event} if cancel_event is not None else {}),
            )
            if unresolved(draft_res):
                return {**(draft_res if isinstance(draft_res, dict) else {}),
                        "success": False, "draft": "", "validated": False,
                        "error": str(draft_res.get("error") or "Draft generation is incomplete.")
                        if isinstance(draft_res, dict) else "Draft generation returned an invalid result."}
            candidate_val = draft_res.get("text") or draft_res.get("response") or ""
            candidate_code = candidate_val.strip() if isinstance(candidate_val, str) else ""

            if candidate_code and draft_res.get("success") is not False:
                cascade_layers.append(draft_model)
                refine_prompt = (
                    f"TASK: {task}\nFILE: {file_path}\n\n"
                    f"CANDIDATE DRAFT CODE (grounded starting proposal):\n{candidate_code}\n\n"
                    f"CONTEXT (authority):\n{context}"
                )
                gen_result = self._generate(
                    fast_model,
                    refine_prompt,
                    "Complete and verify the candidate code or diff against the task and context. Return clean, final code or diff only.",
                    max_tokens,
                    float(args.get("temperature", 0.1)),
                    source="speculative-draft:tier3",
                    priority=5,
                    **{**cascade_options, "route": {
                        "task_type": "code", "purpose": "local_ai_task.speculative_draft",
                        "model": fast_model, "advisory_model": fast_model, "local_only": True,
                            **({"model_override": True} if selected_model else {}),
                    }},
                    **({"cancel_event": cancel_event} if cancel_event is not None else {}),
                )
                cascade_layers.append(fast_model)
            else:
                package = build_prompt(
                    operation="speculative_draft",
                    model=fast_model,
                    role="code",
                    profile=str(getattr(self, "config", {}).get("_hardware", {}).get("profile", "auto")),
                    task=task,
                    context=f"FILE: {file_path}\n\n{context}",
                    changed_paths=[file_path] if file_path else (),
                )
                gen_result = self._generate(
                    fast_model,
                    package.user,
                    package.system + " Return the minimal valid code or diff only after grounding it in the supplied file and context.",
                    max_tokens,
                    float(args.get("temperature", 0.1)),
                    source="speculative-draft",
                    priority=5,
                    **{**direct_options, **cascade_options},
                    **({"cancel_event": cancel_event} if cancel_event is not None else {}),
                )
        else:
            package = build_prompt(
                operation="speculative_draft",
                model=fast_model,
                role="code",
                profile=str(getattr(self, "config", {}).get("_hardware", {}).get("profile", "auto")),
                task=task,
                context=f"FILE: {file_path}\n\n{context}",
                changed_paths=[file_path] if file_path else (),
            )
            gen_result = self._generate(
                fast_model,
                package.user,
                package.system + " Return the minimal valid code or diff only after grounding it in the supplied file and context.",
                max_tokens,
                float(args.get("temperature", 0.1)),
                source="speculative-draft",
                priority=5,
                **direct_options,
                **({"cancel_event": cancel_event} if cancel_event is not None else {}),
            )
        if unresolved(gen_result):
            if not isinstance(gen_result, dict):
                gen_result = {"error": "Draft generation returned an invalid result.", "error_code": "invalid_provider_response"}
            return {
                **gen_result,
                "success": False,
                "model": gen_result.get("model", fast_model),
                "draft": "",
                "verification": {"syntax_valid": False},
                "validated": False,
                "error": str(gen_result.get("error") or "Draft generation failed."),
            }
        if cancel_event is not None and cancel_event.is_set():
            return {**gen_result, "success": False, "cancelled": True, "reason": "cancelled", "validated": False}
        draft_value = gen_result.get("text") or gen_result.get("response") or ""
        draft_code = draft_value.strip() if isinstance(draft_value, str) else ""
        if not draft_code:
            return {
                "success": False,
                "model": gen_result.get("model", fast_model),
                "draft": "",
                "verification": {"syntax_valid": False},
                "validated": False,
                "error": "Model returned an empty draft.",
            }
        verification: dict[str, Any] = {"syntax_valid": None}
        is_patch = draft_code.lstrip().startswith(("diff --git ", "--- "))
        if file_path.endswith(".py") and not is_patch:
            import ast
            try:
                clean_code = re.sub(r"^```[\w]*\n", "", draft_code.strip())
                clean_code = re.sub(r"\n```$", "", clean_code)
                ast.parse(clean_code)
                verification["syntax_valid"] = True
            except Exception as e:
                verification["syntax_valid"] = False
                verification["syntax_error"] = str(e)

        if verification["syntax_valid"] is False:
            return {
                "success": False,
                "error_code": "invalid_draft_syntax",
                "error": "Model returned a draft with invalid Python syntax.",
                "model": gen_result.get("model", fast_model),
                "draft": draft_code,
                "verification": verification,
                "validated": False,
                "duration_ms": gen_result.get("duration_ms", 0),
            }

        if args.get("verify_tests") is True:
            verification["tests_status"] = "not_run"
            verification["draft_applied"] = False
            if file_path and self.commands and verification["syntax_valid"] is not False:
                aff = self.affected_tests(str(resolved_root), changed_paths=[file_path])
                if aff.get("suggested_command"):
                    if cancel_event is not None and cancel_event.is_set():
                        return {"success": False, "cancelled": True, "reason": "cancelled"}
                    from .speculative_workspace import (
                        DraftWorkspaceCancelled, SNAPSHOT_EXCLUSIONS, draft_workspace, snapshot_test_command,
                    )
                    dispatch_started = False
                    try:
                        with draft_workspace(str(resolved_root), file_path, draft_code, cancel_event=cancel_event) as (snapshot, application):
                            dispatch_started = True
                            # Prefer the candidate's source tree over an editable
                            # install or inherited PYTHONPATH pointing at the original.
                            python_paths = [str(snapshot / "src"), str(snapshot)]
                            command_options = {"env": {"PYTHONPATH": os.pathsep.join(python_paths)}}
                            if cancel_event is not None:
                                command_options["request_cancel_event"] = cancel_event
                            command = snapshot_test_command(
                                aff["suggested_command"], resolved_root, aff.get("framework", ""),
                            )
                            cmd_res = self.commands.run(
                                command, str(snapshot), bypass_cache=True,
                                **command_options,
                            )
                    except DraftWorkspaceCancelled:
                        return {"success": False, "cancelled": True, "reason": "cancelled", "validated": False}
                    except Exception as error:
                        if dispatch_started:
                            return {"success": False, "error_code": "draft_verification_outcome_unknown",
                                    "outcome_unknown": True, "terminal": True, "retryable": False,
                                    "draft": draft_code, "verification": verification, "validated": False}
                        return {"success": False, "error_code": "draft_verification_unavailable",
                                "error": str(error)[:500], "terminal": True, "retryable": False,
                                "draft": draft_code, "verification": verification, "validated": False}
                    cmd_res = cmd_res if isinstance(cmd_res, dict) else {}
                    uncertain = any(cmd_res.get(flag) for flag in (
                        "cancelled", "timed_out", "outcome_unknown", "cleanup_unconfirmed", "in_progress",
                        "preempted", "partial", "incomplete"))
                    not_started = (any(cmd_res.get(flag) for flag in (
                        "operation_not_started", "request_not_sent", "preflight", "policy_blocked"))
                        or cmd_res.get("execution_authorized") is False)
                    uncertain = uncertain or cmd_res.get("terminal") is False or type(cmd_res.get("success")) is not bool
                    verification.update(
                        tests_passed=None if uncertain or not_started else cmd_res.get("success"),
                        test_summary=cmd_res.get("summary", ""),
                        tests_scope="temporary_draft_snapshot", snapshot_application=application,
                        snapshot_draft_applied=True, tests_status="not_run" if not_started else "unknown" if uncertain else "completed",
                        snapshot_exclusions=list(SNAPSHOT_EXCLUSIONS),
                    )
                    if uncertain or not_started:
                        return {**cmd_res, "success": False, "draft": draft_code,
                                "verification": verification, "validated": False}

        if bool(args.get("smart_review", False)):
            if cancel_event is not None and cancel_event.is_set():
                return {"success": False, "cancelled": True, "reason": "cancelled"}
            smart_model = self.router.model_for_role("primary") or self.router.model_for_role("heavy_code")
            review_prompt = f"REVIEW DRAFT IMPLEMENTATION:\nTask: {task}\nDraft Code:\n{draft_code}\nDoes this draft correctly solve the task without syntax or logical bugs? Return a short JSON object: {{\"approved\": true/false, \"confidence\": 0.0-1.0, \"summary\": \"...\"}}"
            review_res = self._generate(
                smart_model,
                review_prompt,
                "You are an expert code reviewer. Return only valid JSON.",
                512,
                0.1,
                source="second-opinion",
                priority=6,
                allow_model_fallback=False,
                route={
                    "task_type": "review", "model": smart_model,
                    "advisory_model": smart_model, "local_only": True,
                },
                **({"cancel_event": cancel_event} if cancel_event is not None else {}),
            )
            if unresolved(review_res):
                if isinstance(review_res, dict) and any(review_res.get(flag) for flag in (
                    "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out",
                    "cancelled", "preempted", "partial", "output_truncated",
                )):
                    return {**review_res, "success": False, "draft": draft_code,
                            "verification": verification, "validated": False}
                verification["smart_review"] = {"status": "unavailable", "reason": "review_failed",
                                                 "independent_evidence": False}
            else:
                if cancel_event is not None and cancel_event.is_set():
                    return {**review_res, "success": False, "cancelled": True, "reason": "cancelled", "draft": draft_code,
                            "verification": verification, "validated": False}
                review_text = review_res.get("text") or review_res.get("response") or ""
                import json
                try:
                    parsed_review = json.loads(review_text)
                    if (type(parsed_review) is not dict or set(parsed_review) != {"approved", "confidence", "summary"}
                            or type(parsed_review.get("approved")) is not bool
                            or type(parsed_review.get("confidence")) not in (int, float)
                            or not 0 <= parsed_review["confidence"] <= 1
                            or not isinstance(parsed_review.get("summary"), str)):
                        raise ValueError("invalid review schema")
                except (ValueError, TypeError):
                    # Preserve the draft without treating malformed advisory output as approval.
                    parsed_review = None
                    verification["smart_review"] = {"status": "unavailable", "reason": "invalid_review_output",
                                                     "independent_evidence": False}
                if parsed_review is not None:
                    actual_review_model = review_res.get("model", smart_model)
                    verification["smart_review"] = {
                        "model": actual_review_model,
                        "response": review_text,
                        **parsed_review,
                        "assessment": "same_model_refinement" if actual_review_model == gen_result.get("model", fast_model) else "separate_model_advisory",
                        "independent_evidence": False,
                    }

        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "reason": "cancelled"}
        res: dict[str, Any] = {
            "success": True,
            "model": gen_result.get("model", fast_model),
            "draft": draft_code,
            "verification": verification,
            # A temporary snapshot test is useful evidence, but it does not
            # establish full acceptance or modify the original repository.
            "validated": False,
            "duration_ms": gen_result.get("duration_ms", 0),
        }
        if cascade_layers:
            res["cascade"] = cascade_layers
            res["draft_model"] = cascade_layers[0]
            res["target_model"] = cascade_layers[-1]
        if laya_model_route is not None:
            res["laya_model_route"] = laya_model_route
        return res

    def speculative_lint(self, args: dict[str, Any]) -> dict[str, Any]:
        """Run opt-in, read-only lint against only caller-supplied changed paths."""
        reject_retired_tenancy_fields(args)
        root = str(args.get("root", args.get("cwd", ".")))
        try:
            paths = normalize_changed_paths(root, list(args.get("paths") or []))
        except ValueError as exc:
            return {"success": False, "error": str(exc), "terminal": True, "retryable": False}
        custom = str(args.get("command", "")).strip()
        ruff_executable = shutil.which("ruff")
        lint_config = self.config.get("speculative_lint", {})
        daemon_mode = bool(lint_config.get("daemon_mode", True))
        biome_suffixes = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".json", ".jsonc"}
        biome_executable = (
            shutil.which("biome")
            if not custom and all(Path(path).suffix.lower() in biome_suffixes for path in paths)
            else None
        )
        if custom:
            target_text = " ".join(subprocess.list2cmdline([path]) for path in paths) if os.name == "nt" else " ".join(shlex.quote(path) for path in paths)
            command = custom.replace("{paths}", target_text)
            if command == custom:
                command = f"{custom} {target_text}"
        elif ruff_executable and all(Path(path).suffix.lower() == ".py" for path in paths):
            target_text = " ".join(subprocess.list2cmdline([path]) for path in paths) if os.name == "nt" else " ".join(shlex.quote(path) for path in paths)
            command = f"ruff check {target_text}"
        elif biome_executable and daemon_mode:
            target_text = " ".join(subprocess.list2cmdline([path]) for path in paths) if os.name == "nt" else " ".join(shlex.quote(path) for path in paths)
            command = f"{subprocess.list2cmdline([biome_executable]) if os.name == 'nt' else shlex.quote(biome_executable)} ci {target_text}"
        elif biome_executable:
            target_text = " ".join(subprocess.list2cmdline([path]) for path in paths) if os.name == "nt" else " ".join(shlex.quote(path) for path in paths)
            command = f"{subprocess.list2cmdline([biome_executable]) if os.name == 'nt' else shlex.quote(biome_executable)} ci {target_text}"
        elif shutil.which("eslint"):
            target_text = " ".join(subprocess.list2cmdline([path]) for path in paths) if os.name == "nt" else " ".join(shlex.quote(path) for path in paths)
            command = f"eslint {target_text}"
        else:
            return {"success": False, "error": "no read-only linter found (tried ruff, biome, eslint)", "terminal": True, "retryable": False}
        lowered = command.lower()
        if any(marker in lowered for marker in ("--fix", " -w ", "autopep8", "cargo fix", "gofmt -w")):
            return {"success": False, "error": "speculative lint rejects formatter or auto-fix commands", "terminal": True, "retryable": False}
        biome_daemon = bool(not custom and biome_executable and daemon_mode)
        classification = self.commands.classify(command) if self.commands is not None else {"allowed": False, "class": "unknown"}
        if not classification.get("allowed", False) or classification.get("class") in {"mutating", "dangerous"}:
            return {"success": False, "error": "speculative lint requires an allowed read-only command", "classification": classification, "terminal": True, "retryable": False}
        if not custom and ruff_executable and all(Path(path).suffix.lower() == ".py" for path in paths) and daemon_mode:
            result = self._lint_daemons.run(
                ruff_executable, root, paths=paths,
                timeout=float(args.get("timeout", self.config.get("speculative_lint", {}).get("timeout_seconds", 120)) or 120),
                should_stop=current_job_should_stop,
            )
            result.update({"paths": paths, "command": command})
            return apply_path_coverage(result, args, paths)
        if biome_daemon:
            daemon_timeout = args["timeout"] if "timeout" in args else lint_config.get("timeout_seconds", 120)
            if (isinstance(daemon_timeout, bool) or not isinstance(daemon_timeout, (int, float))
                    or not math.isfinite(daemon_timeout) or daemon_timeout <= 0):
                return {"success": False, "provider": "biome", "daemon_mode": True,
                        "transport": "owned_foreground_lsp", "error": "Biome timeout must be a positive finite number",
                        "terminal": True, "retryable": False}
            result = self._biome_daemons.run(
                biome_executable, root, paths=paths,
                timeout=daemon_timeout,
                should_stop=current_job_should_stop,
            )
            result.update({"paths": paths, "command": command})
            return apply_path_coverage(result, args, paths)
        result = self.commands.run(
            command,
            str(Path(root).expanduser().resolve(strict=False)),

            timeout=int(args.get("timeout", self.config.get("speculative_lint", {}).get("timeout_seconds", 120)) or 120),
            force=True,
            auto_fix=False,
            bypass_cache=True,
        )
        result.update({"read_only": True, "auto_fix": False, "paths": paths, "command": command})
        result.update({"daemon_mode": False, "transport": "one_shot"})
        if biome_executable and not custom:
            result["provider"] = "biome"
        return apply_path_coverage(result, args, paths)

    def close_lint_daemons(self) -> None:
        self._lint_daemons.close()
        self._biome_daemons.close()

    @request_budgeted
    def task_scaffold(self, args: dict[str, Any], *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        """Generate boilerplate code, DTOs, interfaces, or unit test scaffolds using local model."""
        reject_retired_tenancy_fields(args)
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "reason": "cancelled"}
        aliases = {"spec", "task"} & args.keys()
        if aliases:
            return {"success": False, "error": "scaffold rejects aliases: " + ", ".join(sorted(aliases))}
        spec = args.get("prompt", "")
        context = args.get("context", "")
        if not isinstance(spec, str) or not isinstance(context, str):
            return {"success": False, "error": "prompt and context must be strings"}
        language = str(args.get("language", "python"))
        max_tokens = args.get("max_tokens", 4096)
        selected_model = args.get("model")
        if type(max_tokens) is not int or max_tokens < 1:
            return {"success": False, "error_code": "invalid_request", "error": "max_tokens must be a positive integer",
                    "terminal": True, "retryable": False, "operation_not_started": True}
        if selected_model is not None and (not isinstance(selected_model, str) or not selected_model
                or selected_model != selected_model.strip() or chr(0) in selected_model):
            return {"success": False, "error_code": "invalid_model", "error": "model must be a valid model name",
                    "terminal": True, "retryable": False, "operation_not_started": True}

        if not spec:
            return {"success": False, "error": "prompt is required"}

        from .router import ModelRouter

        router = ModelRouter(self.config)
        fast_model = selected_model or router.model_for_role("primary") or router.model_for_role("fast_code")
        if not isinstance(fast_model, str) or not fast_model.strip():
            return {"success": False, "error_code": "model_not_configured", "operation_not_started": True}
        prompt = (
            f"You are a fast code scaffolder. Generate clean, idiomatic {language} code implementing the following specification:\n\n"
            f"SPECIFICATION:\n{spec}\n\n"
        )
        if context:
            prompt += f"CONTEXT / EXISTING CODE:\n{context}\n\n"
        prompt += (
            "REQUIREMENTS:\n"
            "- Emit ONLY valid code with minimal necessary docstrings.\n"
            "- Implement all requested types, data structures, constructors, and method signatures.\n"
            "- Do not include markdown conversational preamble or apologies.\n"
        )
        gen_result = self._generate(
            fast_model,
            prompt,
            "You are a precise code scaffolder. Emit only valid source code.",
            max_tokens,
            float(args.get("temperature", 0.1)),
            source="scaffold",
            priority=5,
            route={"task_kind": "code_generation", "purpose": "scaffold", "language": language,
                   "domain": "code", "prompt_contract": "code-scaffold-v1", "recipe_version": "direct-v1",
                   "advisory_model": fast_model, "local_only": True,
                   **({"model_override": True, "model": fast_model} if selected_model is not None else {})},
            allow_model_fallback=selected_model is None,
            **({"cancel_event": cancel_event} if cancel_event is not None else {}),
        )
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "reason": "cancelled"}
        if not isinstance(gen_result, dict) or gen_result.get("success") is not True or not _completed_cache_result(gen_result):
            gen_result = gen_result if isinstance(gen_result, dict) else {}
            return {
                **gen_result,
                "success": False,
                "code": "",
                "language": language,
                "model": gen_result.get("model", fast_model),
                "tokens_generated": gen_result.get("tokens", 0),
                "validated": False,
                "error": str(gen_result.get("error") or "Code generation failed."),
            }
        draft_value = gen_result.get("text") or gen_result.get("response") or ""
        draft_code = draft_value if isinstance(draft_value, str) else ""
        clean_code = re.sub(r"^```[\w]*\n", "", draft_code.strip())
        clean_code = re.sub(r"\n```$", "", clean_code)
        if not clean_code.strip():
            return {
                "success": False,
                "code": "",
                "language": language,
                "model": gen_result.get("model", fast_model),
                "tokens_generated": gen_result.get("tokens", 0),
                "validated": False,
                "error": "Model returned an empty scaffold.",
            }

        validated = False
        validation = {"kind": "syntax", "language": language, "passed": None}
        if language.casefold() in {"py", "python"}:
            try:
                ast.parse(clean_code)
            except SyntaxError as exc:
                return {
                    "success": False,
                    "code": "",
                    "language": language,
                    "model": gen_result.get("model", fast_model),
                    "tokens_generated": gen_result.get("tokens", 0),
                    "validated": False,
                    "error_code": "generated_code_invalid",
                    "error": "Generated Python failed syntax validation.",
                    "validation": {
                        "kind": "syntax", "language": "python", "passed": False,
                        "line": exc.lineno, "offset": exc.offset,
                    },
                }
            validated = True
            validation = {"kind": "syntax", "language": "python", "passed": True}

        return {
            "success": True,
            "code": clean_code,
            "language": language,
            "model": gen_result.get("model", fast_model),
            "tokens_generated": gen_result.get("tokens", 0),
            "validated": validated,
            "validation": validation,
        }

    @request_budgeted
    def vision(
        self,
        args: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Multimodal image understanding via local vision model."""
        reject_retired_tenancy_fields(args)
        from .vision_service import VisionService
        from .vision_contracts import normalize_vision_error_envelope

        result = VisionService(
            config=self.config,
            runtime=self.runtime,
            artifacts=self.artifacts,
            model_policy=self.model_policy,
            repo_tools=self.repo_tools,
            max_output_tokens=self._VISION_MAX_OUTPUT_TOKENS,
            scheduler=getattr(self, "scheduler", None),
            context_budget_factor=self._battery_context_budget_factor(),
            telemetry=getattr(self, "telemetry", None),
        ).run(args, cancel_event=cancel_event)
        return normalize_vision_error_envelope(result)

    @request_budgeted
    def prepare_resident_vision(
        self,
        args: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Explicitly prepare the configured resident-only vision model."""
        reject_retired_tenancy_fields(args)
        from .vision_service import VisionService

        return VisionService(
            config=self.config,
            runtime=self.runtime,
            artifacts=self.artifacts,
            model_policy=self.model_policy,
            repo_tools=self.repo_tools,
            max_output_tokens=self._VISION_MAX_OUTPUT_TOKENS,
            scheduler=getattr(self, "scheduler", None),
            context_budget_factor=self._battery_context_budget_factor(),
            telemetry=getattr(self, "telemetry", None),
        ).prepare_resident(args, cancel_event=cancel_event)

    @request_budgeted
    def transcribe(
        self,
        args: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        from .service_transcription import transcribe
        return transcribe(self, args, cancel_event=cancel_event)

    @request_budgeted
    def benchmark(self) -> dict[str, Any]:
        """Manual tiny benchmark used to seed the adaptive runtime cost model."""
        def tuner_status() -> dict[str, Any]:
            if self.tuner is None:
                return {"enabled": False}
            try:
                return self.tuner.stats()
            except Exception:
                # Optional tuning metadata must not discard completed model calls.
                return {"available": False}

        from .benchmark import _retired_benchmark_response
        from .router import benchmark_models
        from .request_budget import MANUAL_BENCHMARK_OUTPUT_TOKENS

        # Measure actual foreground routes, not shadowed legacy role values.
        models = benchmark_models(self.config)
        if not models:
            return {"success": False, "error_code": "benchmark_no_configured_models",
                    "error": "No benchmark models are configured.", "operation_not_started": True,
                    "terminal": True, "retryable": False, "results": []}
        results=[]
        first_unstarted_error = None
        for model in models:
            started=time.perf_counter()
            try:
                raw = _retired_benchmark_response(model) or self._generate(
                    model, "Reply exactly: OK", "", MANUAL_BENCHMARK_OUTPUT_TOKENS, 0.0, source="benchmark",
                    priority=2, allow_model_fallback=False, use_cache=False)
            except Exception:
                # The provider may already have received the request. Preserve prior
                # results and stop the suite without replaying this invocation.
                raw = {"success": False, "model": model, "error_code": "benchmark_outcome_unknown",
                       "error": "The benchmark model outcome is unknown.",
                       "outcome_unknown": True, "terminal": True, "retryable": False}
            elapsed = (time.perf_counter() - started) * 1000
            # A completed transport without generated text cannot measure a model run.
            if raw.get("success") is True and not (isinstance(raw.get("text"), str) and raw["text"].strip()):
                raw = {**raw, "success": False, "error_code": "benchmark_output_missing",
                       "error": "The benchmark produced no text.", "terminal": True, "retryable": False}
            success = raw.get("success") is True and _completed_cache_result(raw)
            if success and self.tuner is not None:
                try: self.tuner.observe(model, raw, elapsed)
                except Exception: pass
            results.append({"model": raw.get("model", model), "success": success,
                "elapsed_ms": round(elapsed, 1),
                **{key: raw[key] for key in ("error", "error_code", "terminal", "retryable", "outcome_unknown",
                    "operation_not_started", "cleanup_unconfirmed", "in_progress", "eval_count", "execution_budget",
                    "output_truncated", "final_response_status", "final_response_produced", "stop_reason") if key in raw}})
            if not success:
                uncertain = any(raw.get(flag) for flag in (
                    "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out", "cancelled", "partial"))
                if raw.get("operation_not_started") is True and not uncertain:
                    # An unavailable model does not invalidate independent suite entries.
                    first_unstarted_error = first_unstarted_error or raw
                    continue
                return {**raw, "success": False, "results": results, "autotune": tuner_status()}
        if first_unstarted_error and any(row["success"] for row in results):
            return {"success": False, "partial": True, "error_code": "benchmark_partial_failure",
                    "error": "Some configured models could not start.", "results": results, "autotune": tuner_status()}
        return {**(first_unstarted_error or {}), "success": all(x["success"] for x in results),
                "results": results, "autotune": tuner_status()}

    def evaluation(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action", "report")).strip().lower()
        if action == "record":
            try:
                duration_ms = float(payload.get("duration_ms", 0) or 0)
            except (TypeError, ValueError):
                return {"success": False, "error": "duration_ms must be numeric", "terminal": True}
            return self.telemetry.record_evaluation(
                task_id=str(payload.get("task_id", "")),
                cohort=str(payload.get("cohort", "")),
                quality_pass=payload.get("quality_pass"),
                test_pass=payload.get("test_pass"),
                duration_ms=duration_ms,
            )
        if action == "report":
            try:
                days = max(1, min(int(payload.get("days", 30) or 30), self.telemetry.rollup_retention_days))
            except (TypeError, ValueError):
                return {"success": False, "error": "days must be an integer", "terminal": True}
            report = self.telemetry.report(days)
            # Keep the producer's actual retention window and availability with
            # the evidence. A caller's requested days are not measured coverage.
            context = {
                key: report[key] for key in (
                    "window", "window_days", "scope", "generated_at", "enabled",
                    "status", "reason", "summary_cache_stale", "detail",
                ) if key in report
            }
            return {"success": True, "evaluation": report.get("evaluation", {}), **context}
        return {"success": False, "error": "unknown evaluation action", "terminal": True}

