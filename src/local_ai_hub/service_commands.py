from __future__ import annotations

import logging
from .execution_admission import _pure_model_load, generation_boundary, measured_usage, model_input_tokens, request_budgeted

logger = logging.getLogger(__name__)

import copy
import json
import re
import threading
import time
from . import (
    __version__,
)
from .budget import (
    estimate_tokens,
)
from .cache import (
    _completed_cache_result,
    stable_hash,
)
from .features import (
    rollout_feature_enabled,
)
from .json_utils import (
    dumps as json_dumps,
)
from .repository_scope import (
    reject_retired_tenancy_fields,
)
from .service_cancellation import resolve_request_cancel_event
from .opencode_priority import opencode_request_demand
from .model_policy import (explicit_basalt_context_limit, explicit_mini_context_limit, observe_basalt_context, observed_basalt_context,
                           observed_resident_context, resource_device_for_model)
from .service_helpers import (
    _active_sqlite_databases,
    _generation_cache_dispatch,
)
from .sqlite_support import (
    connect_sqlite,
)
from contextlib import (
    closing,
)
from pathlib import (
    Path,
)
from typing import (
    Any,
)
from .telemetry_attempts import inference_attempt_callback


def _completed_proxy_generation(value: Any) -> bool:
    if not isinstance(value, dict) or value.get("_lah_artifact_changed") or not _completed_cache_result(value):
        return False
    if value.get("done") is not True and value.get("_lah_backend_completed") is not True:
        return False
    message = value.get("message")
    return bool(isinstance(value.get("response"), str) and value["response"]
                or isinstance(message, dict) and isinstance(message.get("content"), str) and message["content"])


def _proxy_cache_identity(runtime: Any, model: str) -> str | None:
    """A cache miss is safe when the current artifact cannot be identified."""
    from .monotonic_deadline import MonotonicDeadline, deadline_scope

    reader = getattr(runtime, "model_digest", None)
    if not callable(reader):
        return None
    try:
        with deadline_scope(MonotonicDeadline.from_timeout(1.0)):
            value = reader(model, force_refresh=True)
    except Exception:
        return None
    value = value.removeprefix("sha256:").lower() if isinstance(value, str) else ""
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else None


def _proxy_semantic_scope(endpoint, model, source, repository_root, payload, query):
    """Bind semantic reuse to all input outside the current query."""
    # Similar coding prompts can change identifiers, numbers or requirements.
    # OpenCode must use exact request caching only, never approximate answers.
    if ("opencode" in str(source).lower() or not isinstance(query, str) or not query
            or payload.get("tools") or "format" in payload or "expected_model_digest" in payload):
        return None
    context = dict(payload)
    prompt = context.get("prompt")
    messages = context.get("messages")
    if isinstance(prompt, str) and prompt.strip() == query and messages is None:
        context["prompt"] = prompt.replace(query, "", 1)
    elif isinstance(messages, list) and messages and isinstance(messages[-1], dict):
        last = messages[-1]
        content = last.get("content")
        if last.get("role") != "user" or not isinstance(content, str) or content.strip() != query:
            return None
        context["messages"] = [*messages[:-1], {**last, "content": content.replace(query, "", 1)}]
    else:
        return None
    return stable_hash({"proxy": endpoint, "model": model, "source": source,
                        "repository_root": repository_root, "context": context, "version": __version__})


class ServiceCommandMixin:
    def _authorize_command_action(
        self, action: str, *, endpoint: str, task_id: str = ""
    ) -> dict[str, Any] | None:
        broker = self.commands
        authorize = getattr(broker, "authorize_auxiliary_action", None) if broker is not None else None
        if not callable(authorize):
            policy = {
                "success": False,
                "allowed": False,
                "requires_approval": True,
                "reason": "auxiliary action policy boundary unavailable",
                "owner": "agent_policy",
                "side_effect_class": "unknown",
                "terminal": True,
                "retryable": False,
            }
        else:
            policy = authorize(
                action, endpoint=endpoint, task_id=task_id
            )
        if policy.get("allowed", False):
            return None
        return {
            "success": False,
            "error": policy.get("reason", "command action denied by policy"),
            "policy": policy,
            "policy_blocked": True,
            "terminal": True,
            "retryable": False,
        }

    def command(
        self, args: dict[str, Any], *, request_cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        if self.commands is None:
            return {"success": False, "error": "command broker unavailable"}
        raw_action = args.get("action", "run")
        if (
            type(raw_action) is not str
            or not raw_action
            or raw_action != raw_action.strip()
            or "\x00" in raw_action
        ):
            return {
                "success": False,
                "error": "command action must be a canonical nonempty string",
                "policy": {
                    "success": False,
                    "allowed": False,
                    "requires_approval": False,
                    "reason": "command action must be a canonical nonempty string",
                    "owner": "agent_policy",
                    "side_effect_class": "unknown",
                    "terminal": True,
                    "retryable": False,
                },
                "policy_blocked": True,
                "terminal": True,
                "retryable": False,
            }
        action = raw_action
        from .features import feature_allowed
        if (action not in {"stats", "classify", "discover", "daemon_status", "cancel", "stop_daemon"}
                and not feature_allowed(self.config, "commands")):
            return {"success": False, "error": "command tool disabled", "terminal": True, "retryable": False}
        if bool(args.get("rollback_on_failure", False)) and (action != "run" or bool(args.get("auto_fix", False))):
            return {
                "success": False,
                "error": "rollback_on_failure is supported only for direct run actions",
                "rollback_unsupported_action": True,
                "terminal": True,
                "retryable": False,
            }
        denied = self._authorize_command_action(
            action,
            endpoint="services.command",
            task_id=str(args.get("task_id", "")),
        )
        if denied is not None:
            return denied

        task_id = args.get("task_id", "")
        stream_id = args.get("stream_id", "")
        if any(not isinstance(value, str) or value != value.strip() or "\x00" in value for value in (task_id, stream_id)):
            return {"success": False, "error": "task_id and stream_id must be canonical strings", "terminal": True, "retryable": False}
        if "stream" in args and type(args["stream"]) is not bool:
            return {"success": False, "error": "stream must be a boolean", "terminal": True, "retryable": False}
        if not stream_id and task_id:
            stream_id = f"cmd:{task_id}"
        if args.get("stream", False) and not stream_id:
            return {"success": False, "error": "stream requires stream_id or task_id", "terminal": True, "retryable": False}
        log_callback = None
        if stream_id and self.agent_state is not None and getattr(self.agent_state, "enabled", False):
            def _log_cb(st: str, line: str) -> None:
                try:
                    from .agent_events import AgentEvent
                    self.agent_state.append(AgentEvent.create(
                        stream_id=stream_id,
                        kind="command.log",
                        payload={"stream": st, "chunk": line},
                        actor="command_broker",
                    ))
                except Exception:
                    pass
            log_callback = _log_cb

        if action == "patch_and_verify":
            return self.commands.patch_and_verify(
                str(args.get("patch", "")),
                str(args.get("cwd", args.get("root", "."))),
                command=str(args.get("command", "")),
                criterion=str(args.get("criterion", "")),
                task_id=str(args.get("task_id", "")),
                timeout=int(args.get("timeout", 0) or 0) or None,
                auto_rollback=bool(args.get("auto_rollback", True)),
                log_callback=log_callback,
            )
        if action == "preflight":
            raw_paths = args.get("paths") or args.get("files")
            paths_list = [str(p) for p in raw_paths] if isinstance(raw_paths, list) else ([str(raw_paths)] if raw_paths else None)
            return self.commands.preflight(
                str(args.get("cwd", args.get("root", "."))),
                paths=paths_list,
                timeout=int(args.get("timeout", 10) or 10),
            )
        if action in {"repair_loop", "auto_fix"}:
            return self.commands.repair_loop(
                str(args.get("command", "")), str(args.get("cwd", args.get("root", "."))),
                timeout=int(args.get("timeout", 0) or 0) or None,
                task_id=str(args.get("task_id", "")), criterion=str(args.get("criterion", "")),
                max_attempts=int(args.get("max_attempts", 3)),
                fix_generator=self._synthesize_repair_patch,
                log_callback=log_callback,
            )
        if action == "run":
            fence_kwargs = (
                {"_work_attempt_fence": args["writer_fence"]}
                if args.get("writer_fence") is not None else {}
            )
            if args.get("writer_fence") is not None and "work_id" in args:
                fence_kwargs["_work_order_id"] = args["work_id"]
            if request_cancel_event is not None:
                fence_kwargs["request_cancel_event"] = request_cancel_event
            if args.get("env"):
                fence_kwargs["env"] = args["env"]
            if args.get("stdin") is not None:
                fence_kwargs["stdin"] = args["stdin"]
            elif args.get("input") is not None:
                fence_kwargs["stdin"] = args["input"]
            return self.commands.run(
                str(args.get("command", "")), str(args.get("cwd", args.get("root", "."))),
                timeout=int(args.get("timeout", 0) or 0) or None, force=bool(args.get("force", False)),
                task_id=str(args.get("task_id", "")), criterion=str(args.get("criterion", "")),
                record_verification=bool(args["record_verification"]) if "record_verification" in args else None,
                auto_fix=bool(args.get("auto_fix", False)),
                fix_generator=self._synthesize_repair_patch if bool(args.get("auto_fix", False)) else None,
                log_callback=log_callback,
                snapshot=bool(args.get("snapshot", False)),
                rollback_on_failure=bool(args.get("rollback_on_failure", False)),
                rollback_paths=args.get("paths") if isinstance(args.get("paths"), list) else None,
                **fence_kwargs,
            )
        if action == "run_affected":
            root = str(args.get("cwd", args.get("root", ".")))
            aff = self.affected_tests(
                root,
                changed_paths=args.get("paths"),
                path_hints=args.get("path_hints"),
            )
            if not isinstance(aff, dict) or not aff.get("success", True):
                return aff if isinstance(aff, dict) else {"success": False, "error": "affected-test selection returned no result"}
            cmd = aff.get("suggested_command", "")
            if not cmd:
                if aff.get("excluded_incompatible_tests"):
                    return {
                        "success": False,
                        "error": "No affected tests are compatible with the detected runner",
                        "affected_tests_summary": aff,
                    }
                if aff.get("selection_uncertain"):
                    fallback = aff.get("selection_fallback")
                    error = (
                        "affected test selection is uncertain and no complete test matrix is available"
                        if fallback == "unavailable_test_matrix"
                        else "affected test selection is uncertain and no allowed test command is available"
                    )
                    return {
                        "success": False,
                        "error": error,
                        "selection_uncertain": True,
                        "changed_files": aff.get("changed_files", []),
                    }
                return {
                    "success": True,
                    "message": "No affected tests found for current changes",
                    "changed_files": aff.get("changed_files", []),
                    "test_files": aff.get("test_files", []),
                }
            run_res = self.commands.run(
                cmd, root,
                timeout=int(args.get("timeout", 0) or 0) or None,
                force=bool(args.get("force", False)),
                task_id=str(args.get("task_id", "")),
                criterion=str(args.get("criterion", "")),
                record_verification=bool(args["record_verification"]) if "record_verification" in args else None,
                log_callback=log_callback,
            )
            run_res["affected_tests_summary"] = aff
            return run_res
        if action == "format":
            root = str(args.get("cwd", args.get("root", ".")))
            return self.commands.format(root, paths=args.get("paths"),  timeout=int(args.get("timeout", 0) or 0) or None)
        if action == "cancel":
            return self.commands.cancel(
                str(args.get("command", "")), str(args.get("cwd", args.get("root", "."))),
                execution_id=str(args.get("execution_id", "")),
            )
        if action == "classify":
            return {"success": True, "classification": self.commands.classify(str(args.get("command", "")))}
        if action == "stats":
            return {"success": True, "stats": self.commands.stats()}
        if action == "discover":
            root = str(args.get("root", args.get("cwd", ".")))
            profile = self.repo_profile(root)
            deterministic = self.deterministic_query(root, "test lint build validation commands dependencies", 40) if self.deterministic is not None else {}
            scripts = deterministic.get("scripts", []) if isinstance(deterministic, dict) else []
            return {
                "success": bool(profile.get("success")),
                "validation_commands": profile.get("validation_commands", []),
                "manifest_scripts": scripts[:20],
                "profile_cache": profile.get("workspace_cache"),
                "deterministic": bool(scripts),
            }
        if action == "lint_fix":
            return self.lint_fix(str(args.get("cwd", args.get("root", "."))), command=args.get("command"), paths=args.get("paths"),  timeout=args.get("timeout"))
        if action == "spawn_daemon":
            daemon_command = args.get("argv") if args.get("argv") is not None else str(args.get("command", ""))
            return self.spawn_daemon(
                daemon_command,
                str(args.get("cwd", args.get("root", "."))),
                name=str(args.get("name", "")),
                env=args.get("env"),
                task_id=str(args.get("task_id", "")),
            )
        if action == "daemon_status":
            task_id = str(args.get("task_id", ""))
            if not task_id:
                return {
                    "success": False,
                    "error": "daemon status requires a registered task id",
                    "policy_blocked": True,
                    "terminal": True,
                    "retryable": False,
                }
            daemon_id = args.get("daemon_id", args.get("command"))
            return self.commands.daemon_status(daemon_id, task_id=task_id)
        if action == "stop_daemon":
            return self.stop_daemon(
                str(args.get("daemon_id", args.get("task_id", args.get("command", "")))),
                task_id=str(args.get("task_id", "")),
            )
        return {"success": False, "error": f"unknown command action: {action}"}

    def _synthesize_repair_patch(self, command: str, cwd: str, failure_result: dict[str, Any]) -> dict[str, str] | None:
        """Use verified remediation or one bounded local diagnostic for a failed command."""
        if not failure_result or failure_result.get("success"):
            return None
        rem = failure_result.get("remediation") or {}
        if rem.get("verified_fix") and isinstance(rem["verified_fix"], dict):
            return {str(k): str(v) for k, v in rem["verified_fix"].items()}
        features = self.config.get("features", {})
        if not isinstance(features, dict) or not bool(features.get("tasks", True)):
            return None
        if not rollout_feature_enabled(self.config, "local_diagnostic_dispatch"):
            failure_result["local_diagnostic_dispatch"] = {
                "available": False,
                "unsupported": True,
                "feature": "local_diagnostic_dispatch",
                "error": "local diagnostic dispatch is disabled (features.local_diagnostic_dispatch=false)",
            }
            return None
        summary = failure_result.get("failure_summary") or {}
        if not isinstance(summary, dict):
            summary = {}
        confidence = 0.95 if summary.get("path") and summary.get("line") else 0.70 if summary.get("path") else 0.25
        artifact_id = str(failure_result.get("artifact_id") or "")
        preview = str(failure_result.get("preview") or "")[:800]
        # Parsed failures are deterministic enough to avoid local inference. Local
        # diagnosis is read-only and never returns a mutation candidate; repair still
        # needs a verified deterministic fix.
        if confidence >= 0.50 or not artifact_id or not preview or not self._is_bounded_diagnostic_command(command):
            return None
        models = self.config.get("models", {})
        model = models.get("primary") or models.get("heavy_code")
        if not isinstance(model, str) or not model.strip():
            return None
        prompt = (
            f"Investigate this low-confidence command failure in {cwd}:\nCommand: {command}\n"
            f"Failure summary: {json_dumps(summary, sort_keys=True)}\n"
            f"Artifact reference: {artifact_id}\nFailure preview:\n{preview}\n"
            "Do not request or infer raw command logs; use only this bounded preview.\n"
            "Return only a short JSON diagnosis. Do not propose edits, patches, commands, architecture, or security work."
        )
        try:
            res = self.proxy_request("/api/generate", {
                "model": model,
                "prompt": prompt,
                "format": {
                    "type": "object",
                    "properties": {"diagnosis": {"type": "string"}},
                    "required": ["diagnosis"],
                    "additionalProperties": False,
                },
                "options": {"num_predict": 320},
            }, source="proxy:diagnostic", diagnostic_timeout_seconds=20)
            raw_text = str(res.get("response", "")).strip()
            parsed = json.loads(raw_text)
            diagnosis = str(parsed.get("diagnosis", "")).strip()[:600] if isinstance(parsed, dict) else ""
            if diagnosis:
                failure_result["local_diagnostic"] = diagnosis
        except Exception:
            pass
        return None

    @staticmethod
    def _is_bounded_diagnostic_command(command: str) -> bool:
        """Allow only direct, non-mutating validation commands for L1 diagnosis."""
        normalized = command.strip().lower()
        if not normalized or any(char in normalized for char in "|&;><\n\r"):
            return False
        mutation = r"(?:fix|write|apply|update|install|delete)"
        if re.search(rf"(?:^|\s)--{mutation}(?:[-_][a-z0-9]+)*(?:\s|=|$)", normalized):
            return False
        # `normalized` is lowercase, so this also rejects Jest's --updateSnapshot.
        if re.search(r"(?:^|\s)--(?:snapshot[-_]?update|update(?:[-_]?snapshot)?s?)(?:\s|=|$)", normalized):
            return False
        if re.search(rf"(?:^|\s)--(?:snapshot|golden|inline[-_]?snapshot)[-_]{mutation}(?:[-_][a-z0-9]+)*(?:\s|=|$)", normalized):
            return False
        if re.search(rf"(?:^|\s)--(?:snapshots?|goldens?|inline[-_]?snapshot)(?:\s|=){mutation}(?:\s|$)", normalized):
            return False
        if re.search(r"(?:^|\s)-u(?:\s|=|$)", normalized):
            return False
        python = r"(?:python(?:\.exe)?|py(?:\.exe)?)"
        patterns = (
            rf"^{python}\s+(?:-[a-z0-9_-]+\s+)*-m\s+(?:pytest|unittest|mypy|pyright|ruff|flake8)(?:\s|$)",
            r"^(?:pytest|unittest|mypy|pyright|ruff|flake8|eslint|tsc)(?:\s|$)",
            r"^(?:npm|pnpm|yarn)\s+test(?:\s|$)",
            r"^(?:go|cargo|dotnet|gradle|mvn)\s+test(?:\s|$)",
        )
        return any(re.match(pattern, normalized) is not None for pattern in patterns)

    @staticmethod
    def _proxy_timeout_seconds(config: dict[str, Any], diagnostic_timeout_seconds: float | None = None) -> float:
        """Keep normal proxy timeouts intact; cap only explicit diagnostic calls."""
        if diagnostic_timeout_seconds is not None:
            return min(60.0, max(1.0, float(diagnostic_timeout_seconds)))
        return max(1.0, float(config.get("server", {}).get("request_timeout_seconds", 300)))

    @request_budgeted
    @opencode_request_demand
    def proxy_request(
        self,
        endpoint: str,
        payload: dict[str, Any],
        *,
        source: str,
        diagnostic_timeout_seconds: float | None = None,
        repository_root: str | None = None,
        repository_evidence_ids: list[str] | None = None,
        model_route_requested: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        reject_retired_tenancy_fields(payload)
        cancel_event = resolve_request_cancel_event(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "terminal": True, "retryable": False,
                    "operation_not_started": True}
        if payload.get("stream") is True:
            return {"success": False, "error": "streaming is intentionally disabled through the affinity queue"}
        supplied_model = payload.get("model")
        if supplied_model is not None and not isinstance(supplied_model, str):
            return {"success": False, "error_code": "invalid_model", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False, "status_code": 400}
        explicit_model = (supplied_model or "").strip()
        from .model_retirement import is_model_unload, retired_inference_response
        model_unload = is_model_unload(endpoint, payload)
        model_load = model_unload or _pure_model_load(endpoint, payload)
        from .router import ModelRouter
        model = explicit_model or ModelRouter(self.config).model_for_role("general")
        if not isinstance(model, str) or not model.strip():
            configured_models = self.config.get("models", {})
            if isinstance(configured_models, dict):
                for configured_role in ("general", "primary"):
                    configured_model = configured_models.get(configured_role)
                    if isinstance(configured_model, str):
                        if rejection := retired_inference_response(
                            endpoint, {**payload, "model": configured_model}
                        ):
                            return rejection
            return {"success": False, "error_code": "model_not_configured", "operation_not_started": True}
        if rejection := retired_inference_response(endpoint, {**payload, "model": model}):
            return rejection
        if model_unload:
            return self.scheduler.unload_idle_model(
                model, cancel_event=cancel_event,
                timeout=self._proxy_timeout_seconds(self.config, diagnostic_timeout_seconds),
            )
        from .managed_routes import runtime_native_scope_rejection
        if (endpoint in {"/api/generate", "/api/chat"} and ("expected_model_digest" in payload or
                (explicit_model and not model_route_requested) or model_load)):
            if scope_error := runtime_native_scope_rejection(self.config, self.runtime, model):
                return scope_error
        clean = dict(payload)
        from .basalt_profiles import experimental_mini, mini_plain_request_error, mini_plain_predispatch_rejection
        from .magnitude_transport import predispatch_rejection as magnitude_predispatch_rejection
        mini_checked_model = None
        magnitude_checked_model = None
        if not model_load and explicit_model and (not model_route_requested or "expected_model_digest" in clean):
            # Keep the existing route/context-policy diagnostic for explicit
            # context requests; only dialect incompatibility is decided here.
            if magnitude_error := magnitude_predispatch_rejection(self.runtime, model, endpoint, clean, check_context=False):
                return magnitude_error
            magnitude_checked_model = model
        # An explicit generation route is already known here. Reject its
        # unsupported dialect before a digest probe, resource sample or load.
        if not model_load and experimental_mini(model) and explicit_model and not model_route_requested:
            if mini_error := mini_plain_request_error(endpoint, clean):
                return mini_plain_predispatch_rejection(mini_error)
            mini_checked_model = model
        clean.pop("_hub_timeout_seconds", None)
        clean.pop("execution_budget", None)
        resident_request = "resident_only" in clean
        resident_context = None
        resident_deadline = None

        def resident_rejected(reason: str = "resident_basalt_unavailable", *, stage: str | None = None,
                              detail: str | None = None) -> dict[str, Any]:
            return {"success": False, "error_code": reason, "error": "Resident general route unavailable",
                    "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False,
                    **({"resident_dispatch_stage": stage} if stage else {}),
                    **({"resident_dispatch_reason": detail} if detail else {})}

        if resident_request:
            from .features import FeatureSet
            from .monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
            from .request_budget import current_execution_budget
            scope = clean.pop("resident_only")
            limits = payload.get("execution_budget")
            messages = clean.get("messages")
            opts = clean.get("options")
            expected = clean.get("expected_model_digest")
            if (endpoint != "/api/chat" or source != "proxy:/api/chat" or repository_root is not None
                    or repository_evidence_ids is not None or model_route_requested or model_load
                    or set(clean) - {"model", "messages", "stream", "think", "format", "options", "expected_model_digest"}
                    or not isinstance(scope, dict) or set(scope) != {"role", "context_tokens"}
                    or scope.get("role") != "general" or type(scope.get("context_tokens")) is not int
                    or scope["context_tokens"] < 4096 or clean.get("model") != model
                    or model != self.config.get("models", {}).get("general")
                    or not re.fullmatch(r"basalt:[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}", model)
                    or not FeatureSet(self.config).tasks or not isinstance(expected, str)
                    or re.fullmatch(r"[a-f0-9]{64}", expected) is None
                    or clean.get("think") is not False or clean.get("stream") is not False
                    or not isinstance(clean.get("format"), dict) or not isinstance(messages, list) or not messages
                    or any(not isinstance(m, dict) or set(m) != {"role", "content"}
                           or m["role"] not in {"system", "user", "assistant"} or not isinstance(m["content"], str)
                           for m in messages)
                    or not isinstance(opts, dict) or set(opts) - {"num_predict", "temperature", "seed"}
                    or type(opts.get("num_predict")) is not int or not 1 <= opts["num_predict"] <= 512
                    or not isinstance(limits, dict) or type(limits.get("timeout_seconds")) not in (int, float)
                    or not 0 < limits["timeout_seconds"] <= 4
                    or any(type(limits.get(k)) is not int or limits[k] != v for k, v in
                           (("max_model_calls", 1), ("max_retries", 0), ("max_model_switches", 0), ("max_auxiliary_calls", 0)))):
                return resident_rejected("resident_general_scope_invalid")
            resident_context = scope["context_tokens"]
            budget = current_execution_budget()
            resident_deadline = MonotonicDeadline.from_timeout(limits["timeout_seconds"])
            if budget is not None:
                resident_deadline.shorten_to(budget.deadline)
            # Scope/context are claims, not permission to execute. The resident
            # scheduler owns the first fresh physical admission, and the worker
            # rechecks context and digest before sending any prompt. A separate
            # native health read here duplicated admission and could reject a
            # healthy resident on transient read contention.
            if resident_deadline.is_expired:
                return resident_rejected(stage="scope", detail="native_inventory_deadline")

        if endpoint in {"/api/chat", "/api/generate"} and "expected_model_digest" in clean:
            identity_check = getattr(self.runtime, "_recheck_expected_model_digest", None)
            if not callable(identity_check):
                return {
                    "success": False, "error_code": "model_identity_unknown", "status_code": 503,
                    "error": "the selected runtime cannot verify the current model digest",
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False,
                }
            _verified_payload, identity_error = identity_check(endpoint, clean)
            if identity_error is not None:
                return identity_error
        has_diagnostic_cap = diagnostic_timeout_seconds is not None
        request_timeout = self._proxy_timeout_seconds(self.config, diagnostic_timeout_seconds)
        clean["stream"] = False
        clean.setdefault("keep_alive", self.config.get("ollama", {}).get("keep_alive", "-1"))
        clean.pop("priority", None)
        proxy_profile = None
        explicit_limit = None
        explicit_plain_limit = None
        semantic_query = ""
        if endpoint in {"/api/generate", "/api/chat"}:
            promptish = clean.get("prompt", clean.get("messages", []))
            if isinstance(promptish, str) and len(promptish.strip()) >= 8:
                semantic_query = promptish.strip()
            elif isinstance(promptish, list) and promptish:
                last_msg = promptish[-1]
                if isinstance(last_msg, dict) and isinstance(last_msg.get("content"), str):
                    semantic_query = last_msg.get("content", "").strip()

            # Repository-scoped direct requests can benefit from the same typed
            # model-route advisory as repository delegation. Explicit model
            # choices and requests without an authorized repository root remain
            # fully deterministic and never invoke Laya.
            if (
                endpoint in {"/api/generate", "/api/chat"}
                and (not explicit_model or model_route_requested)
                and "expected_model_digest" not in clean
                and isinstance(repository_root, str)
                and repository_root.strip()
                and len(semantic_query) >= 8
            ):
                try:
                    context_parts: list[str] = []
                    system = clean.get("system")
                    if isinstance(system, str) and system.strip():
                        context_parts.append(system.strip())
                    if isinstance(promptish, list):
                        for message in promptish[:-1]:
                            if isinstance(message, dict) and isinstance(message.get("content"), str):
                                content = message["content"].strip()
                                if content:
                                    context_parts.append(content)
                    request_context = "\n\n".join(context_parts)[-4096:]
                    route = self.router.classify(
                        semantic_query[:4096], request_context, "auto", "auto",
                    )
                    route.setdefault("model", model)
                    project_context, _, _, _ = self._resolve_local_task_project(repository_root)
                    laya_args = {"root": repository_root}
                    if repository_evidence_ids is not None:
                        from .opencode_gateway import validate_repository_evidence_ids
                        laya_args["evidence_ids"] = validate_repository_evidence_ids(repository_evidence_ids)
                    laya_route = self._request_laya_model_route(
                        laya_args,
                        route,
                        semantic_query[:4096],
                        request_context,
                        project_settings=project_context.settings if project_context is not None else None,
                        cancel_event=cancel_event,
                    )
                    if laya_route is not None and isinstance(route.get("model"), str) and route["model"].strip():
                        model = route["model"]
                except Exception as exc:
                    logger.debug("Laya proxy model-route fallback: %s", type(exc).__name__)

            # Advisory routing may replace the initially selected identity.
            # Apply the same retirement policy before resource planning or dispatch.
            if rejection := retired_inference_response(endpoint, {**clean, "model": model}):
                return rejection
            if scope_error := runtime_native_scope_rejection(self.config, self.runtime, model):
                return scope_error
            # An omitted or advisory-selected route may only be known now.
            if not model_load and experimental_mini(model) and mini_checked_model != model:
                if mini_error := mini_plain_request_error(endpoint, clean):
                    return mini_plain_predispatch_rejection(mini_error)
            if not model_load and magnitude_checked_model != model:
                if magnitude_error := magnitude_predispatch_rejection(self.runtime, model, endpoint, clean, check_context=False):
                    return magnitude_error

            input_tokens = (model_input_tokens(clean) if endpoint in {"/api/generate", "/api/chat"}
                            else estimate_tokens(json_dumps(promptish, ensure_ascii=False, default=str)
                                                 if not isinstance(promptish, str) else promptish))
            opts = clean.get("options", {}) if isinstance(clean.get("options"), dict) else {}
            output_tokens = int(opts.get("num_predict", 0) or 0)
            vram_free = self._available_vram_mb() if hasattr(self, "_available_vram_mb") else None
            proxy_role = "opencode" if "opencode" in source else "proxy"
            resource_device = resource_device_for_model(self.runtime, model)
            resident_ctx = (observed_resident_context(self.runtime, model, task_strategy="opencode")
                            if proxy_role == "opencode" and not model_load
                            and (resource_device is None or str(resource_device).strip().lower() not in {"cpu", "none"}) and (
                                type(vram_free) is not int or vram_free < 8192
                                or type(opts.get("num_ctx")) is int and opts["num_ctx"] > 65536
                            ) else None)
            fixed_basalt_ctx = (resident_context if resident_request else
                                observed_basalt_context(self.runtime, model) if not model_load else None)
            requested_context = opts.get("num_ctx")
            explicit_limit = (explicit_basalt_context_limit(self.runtime, model, requested_context)
                              if not resident_request else None)
            explicit_plain_limit = (explicit_mini_context_limit(self.runtime, model, requested_context)
                                    if not resident_request and proxy_role == "proxy" else None)
            clean, proxy_profile = self.model_policy.apply_payload(
                model, clean, role=proxy_role, input_tokens=input_tokens, output_tokens=output_tokens,
                preserve_explicit_think=True,
                vram_free_mb=vram_free,
                context_budget_factor=self._battery_context_budget_factor(),
                resource_device=resource_device,
                resident_context_tokens=resident_ctx,
                fixed_resident_context_tokens=fixed_basalt_ctx,
                explicit_native_context_limit=explicit_limit,
                explicit_plain_native_context_limit=explicit_plain_limit,
            )
            if requested_context is not None and (
                type(requested_context) is not int or requested_context < 1 or proxy_profile.num_ctx != requested_context
            ):
                return {"success": False, "error_code": "context_budget_exceeded",
                        "error": "The explicit context does not match the configured route or active context policy.",
                        "request_not_sent": True, "operation_not_started": True,
                        "terminal": True, "retryable": False,
                        "context_adjustment": {
                            "requested_tokens": requested_context if type(requested_context) is int else None,
                            "effective_tokens": proxy_profile.num_ctx,
                            "reason": ("invalid_context" if type(requested_context) is not int or requested_context < 1
                                       else "configured_context_limit" if requested_context > proxy_profile.max_ctx
                                       else "active_context_policy"),
                            "resource_reasons": list(proxy_profile.context_adjustment_reasons),
                        },
                        "_local_ai_execution": proxy_profile.cache_scope()}
            clean["model"] = model
            # The profile may have introduced a provider-specific option.
            # Recheck the final contract before cache or scheduler admission;
            # this is a shape/schema check, not a second prompt translation.
            if not model_load and (magnitude_error := magnitude_predispatch_rejection(self.runtime, model, endpoint, clean)):
                return magnitude_error
            if resident_request and (proxy_profile is None or not 0 < proxy_profile.num_ctx <= resident_context):
                return resident_rejected("resident_context_mismatch")
            if model_load:
                # The policy may add a thinking option. Loading has no generation.
                clean.pop("think", None)
            # Preserve the caller's complete prompt, messages and tool schema.
            # Silent clipping can change instructions or break tool-call pairs.
            if proxy_profile is not None and input_tokens > proxy_profile.prompt_budget_tokens:
                return {"success": False, "error_code": "context_budget_exceeded",
                        "error": "The complete input does not fit the active context; narrow the input.",
                        "operation_not_started": True, "terminal": True, "retryable": False}

        cache_allowed = (endpoint in {"/api/generate", "/api/chat"} and not model_load
                         and not resident_request and not clean.get("tools") and cancel_event is None
                         and payload.get("execution_budget") is None)
        cache_identity = None
        if cache_allowed and (getattr(self.generation_cache, "enabled", True)
                              or self.semantic_cache.enabled):
            expected = clean.get("expected_model_digest")
            # The explicit contract was checked above against this exact model.
            cache_identity = (expected.removeprefix("sha256:").lower() if isinstance(expected, str)
                              else _proxy_cache_identity(self.runtime, model))
        cache_allowed = cache_allowed and cache_identity is not None
        identity_stable = True
        sem_scope = None
        if cache_allowed and self.semantic_cache.enabled and len(semantic_query) >= 8:
            sem_scope = _proxy_semantic_scope(endpoint, model, source, repository_root, clean, semantic_query)
            if sem_scope is not None:
                sem_scope = stable_hash({"scope": sem_scope, "artifact": cache_identity})
        if sem_scope is not None:
            sem_val, sem_score = self.semantic_cache.get(sem_scope, semantic_query)
            if _completed_proxy_generation(sem_val):
                res = copy.deepcopy(sem_val)
                res["_local_ai_cache"] = {"hit": True, "coalesced": False, "layer": "semantic", "similarity": sem_score}
                if proxy_profile is not None:
                    res["_local_ai_execution"] = proxy_profile.cache_scope()
                return res

        key = stable_hash({"proxy": endpoint, "payload": clean, "source": source, "artifact": cache_identity,
                           "repository_root": repository_root, "app_version": __version__,
                           "response_contract": 2})

        def compute() -> dict[str, Any]:
            nonlocal identity_stable
            submit_kwargs: dict[str, Any] = {"priority": int(payload.get("priority", 5))}
            if proxy_profile is not None and not resident_request:
                submit_kwargs.update(cpu_context_tokens=proxy_profile.num_ctx,
                                     request_context_tokens=proxy_profile.num_ctx,
                                     task_strategy=proxy_profile.tier)
            if has_diagnostic_cap:
                submit_kwargs["wait_timeout"] = request_timeout
            if cancel_event is not None:
                submit_kwargs["cancel_event"] = cancel_event
            dispatch_payload = clean
            cpu_route = getattr(self.runtime, "cpu_route_device_for_model", None)
            if not resident_request and not model_load and endpoint in {"/api/generate", "/api/chat"} and callable(cpu_route) and cpu_route(model) == "none":
                from .backend_execution_identity import managed_cpu_execution_resource

                options = dict(clean.get("options") or {})
                options["num_gpu"] = 0
                dispatch_payload = {**clean, "options": options}
                deadline = time.monotonic() + request_timeout
                from .monotonic_deadline import current_deadline

                parent_deadline = current_deadline()
                if parent_deadline is not None:
                    deadline = min(deadline, parent_deadline.deadline)
                resource = managed_cpu_execution_resource(
                    self.runtime, model, dispatch_payload, deadline=deadline,
                    should_stop=cancel_event.is_set if cancel_event is not None else None,
                )
                if deadline <= time.monotonic() or (cancel_event is not None and cancel_event.is_set()):
                    return {"success": False, "error_code": "cancelled" if cancel_event is not None and cancel_event.is_set() else "model_request_timeout",
                            "request_not_sent": True, "operation_not_started": True,
                            "terminal": True, "retryable": False, "_cacheable": False}
                if resource is None:
                    return {"success": False, "error_code": "cpu_resource_metadata_unavailable",
                            "error": "Managed CPU route identity or current RAM estimate is unavailable",
                            "request_not_sent": True, "operation_not_started": True,
                            "terminal": False, "retryable": True, "_cacheable": False}
                dispatch_payload = resource["payload"]
                submit_kwargs["execution_resource"] = resource
                prime_cpu = getattr(self.scheduler, "prime_cpu_resource_status", None)
                if callable(prime_cpu):
                    prime_cpu(deadline=deadline, should_stop=cancel_event.is_set if cancel_event is not None else None)
                remaining = deadline - time.monotonic()
                if remaining <= 0 or (cancel_event is not None and cancel_event.is_set()):
                    return {"success": False, "error_code": "cancelled" if cancel_event is not None and cancel_event.is_set() else "model_request_timeout",
                            "request_not_sent": True, "operation_not_started": True,
                            "terminal": True, "retryable": False, "_cacheable": False}
                submit_kwargs["wait_timeout"] = remaining

            def execute() -> dict[str, Any]:
                execution_runtime = self.runtime
                if resident_request:
                    owner = getattr(self.runtime, "fast", self.runtime)
                    if resident_deadline.is_expired:
                        return resident_rejected(stage="dispatch", detail="native_inventory_deadline")
                    if model != self.config.get("models", {}).get("general"):
                        return resident_rejected(stage="dispatch", detail="configured_model_changed")
                    observed, detail = observe_basalt_context(owner, model)
                    if observed != resident_context or resident_deadline.is_expired:
                        return resident_rejected(stage="dispatch", detail=("native_inventory_deadline"
                            if resident_deadline.is_expired else "native_context_changed" if observed is not None else detail))
                    _, identity_error = identity_check(endpoint, dispatch_payload)
                    if identity_error is not None:
                        return identity_error
                    # A tiered ordinary request performs a peer handoff even
                    # when the target is resident. Dispatch only through the
                    # already verified fast-owned native provider instead.
                    execution_runtime = owner
                call_timeout = min(request_timeout, resident_deadline.remaining_seconds) if resident_request else request_timeout
                if call_timeout <= 0:
                    return resident_rejected(stage="dispatch", detail="native_inventory_deadline")
                interruptible = getattr(execution_runtime, "request_interruptible", None)
                attempt_callback = None if model_load else inference_attempt_callback(
                    execution_runtime, getattr(self, "telemetry", None), action=source, model=model,
                )
                attempt_kwargs = {"on_request_attempt": attempt_callback} if attempt_callback is not None else {}
                from .request_budget import BudgetExceededError, current_execution_budget
                budget = current_execution_budget()
                ticket = None
                if budget is not None and endpoint in {"/api/generate", "/api/chat"} and not model_load:
                    options = dict(dispatch_payload.get("options") or {})
                    input_count = model_input_tokens(dispatch_payload)
                    native_fits_output = (explicit_limit is not None
                                          and options.get("num_ctx") == explicit_limit)
                    if "num_predict" not in options or (explicit_limit is not None and options.get("num_predict") == -1):
                        context = int(options.get("num_ctx", 0))
                        options["num_predict"] = min(
                            int(budget.limits["max_output_tokens"]),
                            context if native_fits_output else max(1, (proxy_profile.prompt_budget_tokens if explicit_plain_limit is not None else context) - input_count),
                        )
                        dispatch_payload["options"] = options
                    try:
                        ticket = budget.reserve(model, input_count, options["num_predict"])
                    except BudgetExceededError as error:
                        return error.result()
                response = {}
                try:
                    with generation_boundary(self.config, source, {"model": model, "model_override": True, "local_only": True}):
                        if cancel_event is not None and callable(interruptible):
                            response = interruptible(
                                endpoint, dispatch_payload, cancel_event.is_set, timeout=call_timeout, **attempt_kwargs,
                            )
                        else:
                            response = execution_runtime.request(endpoint, dispatch_payload, timeout=call_timeout,
                                **({"should_stop": cancel_event.is_set} if cancel_event is not None else {}), **attempt_kwargs)
                    return response
                finally:
                    if ticket is not None:
                        ticket.complete(
                            input_tokens=measured_usage(response, "prompt_eval_count"),
                            output_tokens=measured_usage(response, "eval_count"),
                            confirmed=response.get("done") is True and not response.get("_lah_retry_count")
                            and not any(response.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")),
                        )

            if resident_request:
                with resident_relevance_deadline_scope(resident_deadline):
                    remaining = resident_deadline.remaining_seconds
                    if remaining <= 0:
                        return resident_rejected(stage="admission", detail="native_inventory_deadline")
                    result = self.scheduler.submit_resident_basalt(
                        model, source="proxy:resident-general", execute=execute,
                        context_tokens=resident_context, wait_timeout=remaining, cancel_event=cancel_event,
                    )
            else:
                result = self.scheduler.submit(
                    model, source=source, execute=execute,
                    **submit_kwargs,
                )
            if any(result.get(key) for key in (
                "outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
            )):
                result = {
                    **result,
                    "success": False,
                    "retryable": False,
                    "terminal": not result.get("in_progress") and result.get("terminal") is not False,
                }
            if cache_allowed and _completed_proxy_generation(result):
                identity_stable = _proxy_cache_identity(self.runtime, model) == cache_identity
                if not identity_stable:
                    result = {**result, "_cacheable": False, "_lah_artifact_changed": True}
            return result

        raw, hit, coalesced = _generation_cache_dispatch(
            self.generation_cache, key, compute, compute,
            use_cache=cache_allowed, request_cancel_event=cancel_event,
        )
        result = copy.deepcopy(raw)
        result["_local_ai_cache"] = {"hit": hit, "coalesced": coalesced, "layer": "exact" if hit else "single-flight" if coalesced else "ollama"}
        if resident_request:
            result["_lah_resident_only"] = True
        if proxy_profile is not None:
            result["_local_ai_execution"] = proxy_profile.cache_scope()

        if sem_scope is not None and identity_stable and _completed_proxy_generation(result):
            try:
                self.semantic_cache.set(sem_scope, semantic_query, result)
            except Exception:
                pass

        return result

    @request_budgeted
    def batch_delegate(self, args: dict[str, Any], *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        reject_retired_tenancy_fields(args)
        tasks = args.get("tasks", [])
        if not isinstance(tasks, list) or not tasks:
            return {
                "success": False,
                "error": "tasks must be a non-empty array",
                "terminal": True,
                "retryable": False,
                "request_not_sent": True,
                "input_count": len(tasks) if isinstance(tasks, list) else 0,
                "accepted_count": 0,
                "rejected_count": 0,
                "rejected_indices": [],
                "results": [],
            }
        input_count = len(tasks)
        if input_count > 16:
            return {
                "success": False,
                "error": "batch exceeds the maximum of 16 tasks",
                "terminal": True,
                "retryable": False,
                "request_not_sent": True,
                "input_count": input_count,
                "accepted_count": 0,
                "rejected_count": input_count,
                "rejected_range": {"start": 0, "end_exclusive": input_count},
                "rejected_indices": list(range(min(input_count, 64))),
                "rejected_indices_truncated": input_count > 64,
                "results": [],
            }
        item_ids: set[str] = set()
        for item in tasks:
            if isinstance(item, dict) and "id" in item:
                identity = item["id"]
                if (not isinstance(identity, str) or not identity or identity != identity.strip()
                        or len(identity) > 160 or "\x00" in identity or identity in item_ids):
                    return {"success": False, "error": "batch item ids must be unique non-empty canonical strings",
                            "terminal": True, "retryable": False, "request_not_sent": True,
                            "input_count": input_count, "accepted_count": 0, "rejected_count": input_count,
                            "rejected_indices": list(range(input_count)),
                            "results": []}
                item_ids.add(identity)
        prepared: list[tuple[int, str, dict[str, Any]]] = []
        for i, raw in enumerate(tasks):
            item = raw if isinstance(raw, dict) else {"task": str(raw)}
            explicit_model = item.get("model")
            if isinstance(explicit_model, str) and explicit_model.strip():
                intended_model = explicit_model.strip()
            else:
                route = self.router.classify(str(item.get("task", "")), str(item.get("context", "")), str(item.get("task_type", "auto")), str(item.get("complexity", "auto")))
                intended_model = route["model"]
            prepared.append((i, intended_model, item))
        # Group work by intended model and start with the currently resident model when possible.
        try:
            active = self.scheduler.status().get("active_model")
        except Exception:
            active = None
        prepared.sort(key=lambda item: (0 if item[1] == active else 1, item[1], item[0]))
        results: dict[int, dict[str, Any]] = {}
        default_priority = int(args.get("priority", 5))
        inherited_root = args.get("root") or args.get("cwd")
        from .async_jobs import report_job_progress
        effective_cancel = resolve_request_cancel_event(cancel_event)
        def cancelled() -> bool:
            return effective_cancel is not None and effective_cancel.is_set()
        for i, _model, item in prepared:
            if cancelled():
                break
            item = dict(item)
            item.setdefault("priority", default_priority)
            if inherited_root and not item.get("root") and not item.get("cwd"):
                item["root"] = inherited_root
            try:
                results[i] = self.delegate(item, **({"cancel_event": effective_cancel} if effective_cancel is not None else {}))
            except Exception as exc:
                results[i] = {
                    "success": False,
                    "error": f"batch item failed ({type(exc).__name__})",
                    "outcome_unknown": True, "terminal": True, "retryable": False,
                }
            if not isinstance(results[i], dict) or type(results[i].get("success")) is not bool:
                results[i] = {"success": False, "error": "batch item returned an invalid result",
                              "outcome_unknown": True, "terminal": True, "retryable": False}
            if any(results[i].get(state) for state in
                   ("outcome_unknown", "in_progress", "cleanup_unconfirmed", "partial",
                    "output_truncated", "_lah_partial_response", "cancelled", "timed_out", "preempted")):
                results[i] = {**results[i], "success": False}
            if "id" in item:
                results[i] = {**results[i], "id": item["id"]}
            report_job_progress(100.0 * len(results) / len(prepared), f"batch:{len(results)}/{len(prepared)}")
        was_cancelled = (len(results) < input_count and cancelled()) or any(
            item.get("cancelled") is True for item in results.values()
        )
        if was_cancelled:
            for i in range(input_count):
                if i not in results:
                    results[i] = {"success": False, "cancelled": True, "reason": "cancelled", "request_not_sent": True}
                    if isinstance(tasks[i], dict) and "id" in tasks[i]:
                        results[i]["id"] = tasks[i]["id"]
        batch_result = {
            "success": not was_cancelled and all(r["success"] is True for r in results.values()),
            **({"cancelled": True} if was_cancelled else {}),
            "input_count": input_count,
            "accepted_count": input_count,
            "rejected_count": 0,
            "rejected_indices": [],
            "results": [results[i] for i in range(input_count)],
        }
        items = batch_result["results"]

        # Preserve per-item uncertainty at the batch boundary. Replaying the
        # whole batch could duplicate an already dispatched model request.
        for state in ("outcome_unknown", "in_progress", "cleanup_unconfirmed"):
            if any(item.get(state) is True for item in items):
                batch_result[state] = True
        if any(batch_result.get(state) for state in ("outcome_unknown", "in_progress", "cleanup_unconfirmed")):
            batch_result["retryable"] = False
            batch_result["next_action"] = "inspect_individual_results"
            batch_result["success"] = False
        if not batch_result["success"] and (any(item["success"] is True for item in items) or any(
            any(item.get(state) for state in ("partial", "output_truncated", "_lah_partial_response"))
            for item in items
        )):
            batch_result["partial"] = True
            batch_result["retryable"] = False
            batch_result["next_action"] = "inspect_individual_results"
        response_limit = args.get("response_budget_tokens")
        if type(response_limit) is int and response_limit >= 128:
            from .agent_diagnostics import project_agent_response
            from .token_accounting import json_tokens

            # Artifacts can outlive the diagnostics toggle. Store only the
            # normally visible projection, even if diagnostics are enabled now.
            try:
                safe_result = project_agent_response(batch_result, enabled=False)
                for safe_item, original_item in zip(safe_result["results"], batch_result["results"], strict=True):
                    if isinstance(original_item.get("text"), str):
                        safe_item["text"] = original_item["text"]
                item_fields = {
                    "id", "success", "text", "result", "output", "error", "status", "status_code",
                    "terminal", "retryable", "request_not_sent", "outcome_unknown", "in_progress",
                    "cancelled", "timed_out", "partial", "degraded", "stale", "unsupported",
                    "fallback_used", "warning", "warnings", "artifact_id", "output_artifact_id",
                    "evidence_id", "evidence_ids", "request_id", "job_id", "context_id", "next_action",
                }
                safe_result["results"] = [
                    {key: value for key, value in item.items() if key in item_fields}
                    for item in safe_result["results"]
                ]
                from .batch_contract import restore_batch_recovery_fields
                restore_batch_recovery_fields(batch_result["results"], safe_result["results"])
                # Recovery artifacts retain full result text; wire previews may be shortened.
                for original, projected in zip(batch_result["results"], safe_result["results"]):
                    if isinstance(original, dict) and isinstance(original.get("text"), str):
                        projected["text"] = original["text"]
                if json_tokens(safe_result) * 2 + 256 > response_limit:
                    batch_result["output_artifact_id"] = self.artifacts.put_json(
                        safe_result, kind="batch-result",
                    )
            except Exception:
                # The actual batch outcome remains authoritative; MCP must
                # fail closed if it cannot deliver or recover those items.
                batch_result["output_artifact_unavailable"] = True
        return batch_result

    def optimize_databases(self) -> dict[str, Any]:
        """Checkpoint WAL files and run SQLite's optimize pragma for each store."""
        state_dir = Path(self.config["server"]["state_dir"])
        db_files = _active_sqlite_databases(state_dir)
        details = []
        bytes_freed = 0
        succeeded = 0
        for db in db_files:
            try:
                before_size = db.stat().st_size
                with closing(connect_sqlite(db, timeout_seconds=10.0)) as con:
                    checkpoint = con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    checkpoint_result = checkpoint.fetchone()
                    if checkpoint_result and checkpoint_result[0]:
                        raise RuntimeError("WAL checkpoint remained busy")
                    con.execute("PRAGMA optimize;")
                after_size = db.stat().st_size
                freed = max(0, before_size - after_size)
                bytes_freed += freed
                succeeded += 1
                details.append({"db": db.name, "success": True, "before_kb": before_size // 1024, "after_kb": after_size // 1024, "freed_kb": freed // 1024})
            except Exception as exc:
                details.append({"db": db.name, "success": False, "error": f"{type(exc).__name__}: {str(exc)[:400]}"})
        attempted = len(db_files)
        failed = attempted - succeeded
        return {
            "success": failed == 0,
            "partial": succeeded > 0 and failed > 0,
            **({"error": f"{failed} of {attempted} database maintenance operations failed"} if failed else {}),
            "databases_attempted": attempted,
            "databases_failed": failed,
            "databases_optimized": succeeded,
            "total_freed_kb": bytes_freed // 1024,
            "details": details,
        }

    def purge_stale_cache(self, days: int = 7) -> dict[str, Any]:
        """Purge cache entries older than N days to free disk space."""
        state_dir = Path(self.config["server"]["state_dir"])
        cutoff = time.time() - (days * 86400)
        cache_db = state_dir / "cache.sqlite"
        deleted_entries = 0
        if cache_db.is_file():
            try:
                with closing(connect_sqlite(cache_db, timeout_seconds=10.0)) as con:
                    cur = con.execute("DELETE FROM cache_entries WHERE accessed_at < ?", (cutoff,))
                    deleted_entries = cur.rowcount
                    con.commit()
                    con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except Exception as exc:
                return {"success": False, "error": str(exc)}
        return {"success": True, "purged_entries": deleted_entries, "days_threshold": days}

    def resolve_all_errors(self, *, timeout_seconds: float = 2.0) -> dict[str, Any]:
        """Acknowledge and resolve all operational failures, crashes, errors, and agent incidents."""
        deadline = time.monotonic() + max(0.001, min(10.0, float(timeout_seconds)))

        def remaining() -> float:
            budget = deadline - time.monotonic()
            if budget <= 0:
                raise TimeoutError("error resolution time budget exceeded")
            return budget

        telemetry_res: dict[str, Any] = {}
        retryable = False
        if self.telemetry:
            try:
                telemetry_res = self.telemetry.resolve_errors(timeout_seconds=remaining())
            except TimeoutError:
                telemetry_res = {"success": False, "retryable": True, "error": "telemetry resolution time budget exceeded"}
            except Exception as exc:
                telemetry_res = {"success": False, "error_type": type(exc).__name__}
            retryable = retryable or bool(telemetry_res.get("retryable"))

        resolved_incidents = 0
        if self.incident_store:
            try:
                resolved_incidents = self.incident_store.resolve_all(
                    timeout_seconds=remaining(),
                )
            except TimeoutError:
                resolved_incidents = -1
                retryable = True
            except Exception:
                resolved_incidents = -1

        success = telemetry_res.get("success", True) is not False and resolved_incidents >= 0
        if not success:
            return {"success": False, "degraded": True, "retryable": retryable,
                    "telemetry": telemetry_res, "resolved_incidents": resolved_incidents}
        try:
            state_dir = Path(self.config["server"]["state_dir"])
            sup_status_path = state_dir / "supervisor.status.json"
            if sup_status_path.exists():
                raw = json.loads(sup_status_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    raw["restarts"] = 0
                    raw["last_error"] = ""
                    sup_status_path.write_text(json_dumps(raw, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

        return {
            "success": True,
            "telemetry": telemetry_res,
            "resolved_incidents": resolved_incidents,
        }

    def run_doctor(self) -> dict[str, Any]:
        """Run comprehensive system, GPU, model, and database diagnostics."""
        from .gpu_monitor import get_gpu_telemetry
        from .llama_cpp_runtime import llama_cpp_backend_selection
        checks = []

        selected = llama_cpp_backend_selection(self.config)
        native_cfg = self.config.get("basalt", {})
        native_enabled = isinstance(native_cfg, dict) and native_cfg.get("enabled") is True
        native_status = None
        installed_snapshot = None
        if native_enabled:
            from .resident_model_projection import native_backend_summary

            owner = getattr(getattr(self.runtime, "fast", self.runtime), "basalt", None)
            if owner is not None and callable(getattr(self.runtime, "model_listing_inventory", None)):
                # Explicit diagnostics reuse one installed inventory for all
                # backend rows. No native health probe or model load here.
                try:
                    installed_snapshot = self.runtime.model_listing_inventory()
                except Exception as exc:
                    logger.warning("doctor native inventory unavailable error_type=%s", type(exc).__name__)
                    installed_snapshot = {"complete": False, "models": []}
            native_status = native_backend_summary(self.config, self.runtime, installed_snapshot, None)
        if selected == "disabled":
            checks.append({"component": "Inference Backend (legacy)" if native_enabled else "Inference Backend",
                           "status": "OFF", "detail": "Ollama and llama.cpp are disabled."})
        if selected in {"ollama", "ollama + llama.cpp (managed)"}:
            online = self.runtime.is_online()
            if native_enabled:
                rows = installed_snapshot.get("models") if isinstance(installed_snapshot, dict) else None
                count = str(len(rows)) if isinstance(rows, list) and installed_snapshot.get("complete") is True else "unavailable"
                detail = f"Combined installed inventory: {count}"
            else:
                detail = f"Installed models: {len(self.runtime.installed_models())}"
            checks.append({"component": "Inference Backend (Ollama)", "status": "OK" if online else "FAIL", "detail": detail})
        if selected not in {"disabled", "ollama"}:
            online = self.runtime.llama_cpp.is_online()
            managed = selected in {"llama.cpp (managed)", "ollama + llama.cpp (managed)"}
            runtime_status = self.runtime.llama_cpp_managed.status() if managed else {}
            mode = str(runtime_status.get("mode", "") or "device unreported")
            detail = f"Selected provider: {selected}; server {'online' if online else 'unavailable'}"
            if managed:
                detail += f"; execution device: {mode}"
                if not online and runtime_status.get("last_error"):
                    detail += f"; {runtime_status['last_error']}"
            checks.append({"component": "Inference Backend (llama.cpp)", "status": "OK" if online else "FAIL", "detail": detail})
        if native_status is not None:
            count = native_status["configured_models"]
            verified = sum(row["artifact_identity_verified"] is True for row in native_status["models"])
            complete = native_status["installed_inventory_complete"] is True
            detail = (f"Installed identity verified: {verified}/{count}; residency not checked" if complete else
                      f"Installed inventory unavailable or incomplete ({count} configured); residency not checked")
            checks.append({"component": "Inference Backend (Basalt)",
                           "status": "OK" if count and complete and verified == count else "WARN", "detail": detail})

        gpu = get_gpu_telemetry()
        checks.append({
            "component": "NVIDIA GPU",
            "status": "OK" if gpu.get("available") else "WARN",
            "detail": f"{gpu.get('gpu_name', 'N/A')} · {gpu.get('vram_used_mb', 0):.0f} / {gpu.get('vram_total_mb', 0):.0f} MB VRAM ({gpu.get('temperature_c', 0)}°C)"
        })

        state_dir = Path(self.config["server"]["state_dir"])
        dbs = _active_sqlite_databases(state_dir)
        checks.append({"component": "SQLite Databases", "status": "OK", "detail": f"{len(dbs)} active databases in {state_dir.name}"})

        prep_status = self.preprocessor.status() if self.preprocessor else {}
        checks.append({"component": "Preprocessor", "status": "OK" if prep_status.get("enabled") else "OFF", "detail": f"{len(prep_status.get('projects', []))} projects tracked"})

        return {"success": True, "timestamp": time.time(), "checks": checks,
                **({"native_backend": native_status} if native_status is not None else {})}

    @request_budgeted
    def eval_suite(self, payload: dict[str, Any]) -> dict[str, Any]:
        from .service_eval import eval_suite
        return eval_suite(self, payload)

    @request_budgeted
    def prompt_eval(self, payload: dict[str, Any]) -> dict[str, Any]:
        from .service_eval import prompt_eval
        return prompt_eval(self, payload)

    @request_budgeted
    def eval_drift(self, payload: dict[str, Any]) -> dict[str, Any]:
        from .service_eval import eval_drift
        return eval_drift(self, payload)

