from __future__ import annotations

from typing import Any

from .execution_admission import request_budgeted


@request_budgeted
def _run_adaptive_context_pack(services: Any, args: dict[str, Any]) -> dict[str, Any]:
    return services.adaptive_context_pack(
        args["request"],
        mode=args["mode"],
        since_hash=args["since_hash"],
    )


def handle_context_pack(self: Any, path: str, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    collect_timings = services_module.detailed_diagnostics_enabled(
        getattr(services_module.APP, "config", {}),
        store=getattr(services_module.APP, "debug_traces", None),
    )
    clock = services_module.time.perf_counter if collect_timings else lambda: 0.0
    context_request_started = clock()

    def attach_context_phase_timings(
        result: Any, preparation_ms: float, retrieval_ms: float,
    ) -> Any:
        if not collect_timings or not isinstance(result, dict):
            return result
        timings = result.get("phase_timings_ms")
        timings = dict(timings) if isinstance(timings, dict) else {}
        total_ms = round((clock() - context_request_started) * 1000.0, 1)
        timings.update({
            "request_preparation_ms": preparation_ms,
            "context_retrieval_ms": retrieval_ms,
            "post_retrieval_ms": max(0.0, round(total_ms - preparation_ms - retrieval_ms, 1)),
            "total_ms": total_ms,
        })
        result["phase_timings_ms"] = timings
        return result

    root = str(payload.get("root", ".")); query_text = str(payload.get("query", ""))
    configured_tokens = services_module.APP.config.get("token_saving", {}).get("default_repo_context_tokens", 8000)
    raw_max_tokens = payload.get("max_tokens", payload.get("token_budget", configured_tokens))
    raw_token_budget = payload.get("token_budget")
    if isinstance(raw_max_tokens, bool) or not isinstance(raw_max_tokens, int):
        self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "max_tokens must be an integer"}); return
    if raw_token_budget is not None:
        if isinstance(raw_token_budget, bool) or not isinstance(raw_token_budget, int):
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "token_budget must be an integer"}); return
    for name, value in (("max_tokens", raw_max_tokens), ("token_budget", raw_token_budget)):
        if value is None:
            continue
        if value < 0:
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{name} must be non-negative"}); return
        if value and not 128 <= value <= 20_000:
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{name} must be 0 or between 128 and 20000"}); return
    if payload.get("max_tokens") and raw_token_budget and payload["max_tokens"] != raw_token_budget:
        self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "token_budget and max_tokens must match when both are provided"}); return
    max_tokens = raw_token_budget or raw_max_tokens or max(128, min(int(configured_tokens or 8000), 20_000))
    mode = self._context_retrieval_mode(payload)
    if mode is None:
        self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "context mode must be adaptive or fast"}); return
    if "project_config_digest" in payload:
        self._send(400, {
            "success": False, "terminal": True, "retryable": False,
            "error": "project_config_digest is server-resolved",
        }); return
    path_control_fields = ("path_hints", "directory_hints", "exclude_paths", "force_include_paths")
    path_controls_requested = any(field in payload for field in path_control_fields)
    if path_controls_requested and mode != "adaptive":
        self._send(400, {
            "success": False, "terminal": True, "retryable": False,
            "error": "path controls require adaptive context mode",
        }); return
    path_controls = None
    project_config_digest = ""
    project_retrieval_weights = None
    project_memory_revision = ""
    project_memory_revision_unavailable = False
    if path_controls_requested:
        for field in path_control_fields:
            if payload.get(field) is not None and not isinstance(payload.get(field), list):
                self._send(400, {
                    "success": False, "terminal": True, "retryable": False,
                    "error": f"{field} must be a list",
                }); return
        from .project_config import ProjectConfigError, resolve_project_context
        from .state_paths import configured_state_dir
        try:
            project_context = resolve_project_context(
                root, configured_state_dir(services_module.APP.config, create=False)
            )
        except ProjectConfigError as exc:
            self._send(409 if exc.code == "config_changed" else 400, {
                "success": False, "terminal": True, "retryable": False,
                "project_config_error": exc.code, "error": "project configuration unavailable",
            }); return
        project_config_digest = project_context.config_digest
        from .agent_consistency import ConsistencyRequest
        try:
            path_controls = ConsistencyRequest(
                root=root,
                path_hints=payload.get("path_hints") or (),
                directory_hints=payload.get("directory_hints") or (),
                exclude_paths=payload.get("exclude_paths") or (),
                force_include_paths=payload.get("force_include_paths") or (),
                project_config_digest=project_config_digest,
            )
        except (TypeError, ValueError) as exc:
            self._send(400, {
                "success": False, "terminal": True, "retryable": False,
                "error": str(exc),
            }); return
        project_retrieval_weights = dict(project_context.settings.retrieval_weights)
        from .task_context import _project_context_hint_groups
        try:
            project_root = services_module.Path(root).expanduser().resolve(strict=False)
            pinned_hints, entry_hints, saved_hints = _project_context_hint_groups(
                project_context,
                project_root=project_root,
                repository_revision=(
                    payload.get("repository_revision")
                    if isinstance(payload.get("repository_revision"), str)
                    else ""
                ),
                config_digest=project_config_digest,
            )
            path_controls = ConsistencyRequest(
                root=root,
                path_hints=(
                    *pinned_hints,
                    *entry_hints,
                    *path_controls.path_hints,
                    *saved_hints,
                ),
                directory_hints=path_controls.directory_hints,
                exclude_paths=path_controls.exclude_paths,
                force_include_paths=path_controls.force_include_paths,
                project_config_digest=project_config_digest,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._send(400, {
                "success": False, "terminal": True, "retryable": False,
                "error": str(exc),
            }); return
        try:
            project_memory_revision = services_module.APP.services._adaptive_memory_revision(ConsistencyRequest(root=root, query=query_text, workspace=str(payload.get("workspace") or ""), token_budget=max_tokens))
        except (OSError, RuntimeError, TypeError, ValueError, services_module.sqlite3.Error) as exc:
            if not (payload.get("guarded") is True or payload.get("approval") or payload.get("override_reason")):
                # Optional memory metadata must not stop ordinary source retrieval.
                project_memory_revision_unavailable = True
            else:
                self._send(500, {
                    "success": False,
                    "terminal": True,
                    "retryable": False,
                    "stop_code": "context_memory_revision_unavailable",
                    "error": f"context memory revision unavailable: {type(exc).__name__}",
                    "context": "",
                    "evidence": [],
                    "query": query_text,
                    "delivery_mode": mode,
                }); return
    guarded = payload.get("guarded", False)
    if not isinstance(guarded, bool):
        self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "guarded must be boolean"}); return
    guarded_requested = (
        bool(guarded)
        or bool(str(payload.get("task_id", "")).strip())
        or bool(str(payload.get("phase", "")).strip())
        or bool(str(payload.get("session_id", "")).strip())
    )
    for field, limit in (("focus", 16), ("changed_paths", 64)):
        values = payload.get(field)
        if values is not None and not isinstance(values, list):
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{field} must be a list"}); return
        if values is not None and len(values) > limit:
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{field} exceeds maximum of {limit} items"}); return
        if values is not None and any(not isinstance(item, str) for item in values):
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{field} items must be strings"}); return
    if not guarded_requested:
        guard_fields = (
            "focus", "changed_paths",
            "preload_profile", "base", "staged", "since_hash",
            "approval", "override_reason", "token_budget", "session_id", "clone_id",
            "worktree_id", "branch", "repository_id", "repository_revision", "include_diagnostics",
        )
        unexpected = next((field for field in guard_fields if field in payload), None)
        if unexpected is not None:
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"guard-related fields require guarded=true, task_id, or phase: {unexpected}"}); return
    if guarded_requested:
        if payload.get("staged") is not None and not isinstance(payload.get("staged"), bool):
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "staged must be boolean"}); return
        for field in ("task_id", "session_id", "phase", "query", "preload_profile", "base", "since_hash", "override_reason"):
            if payload.get(field) is not None and not isinstance(payload.get(field), str):
                self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{field} must be string"}); return
        for field in ("clone_id", "worktree_id", "branch", "repository_id", "repository_revision"):
            if payload.get(field) is not None and not isinstance(payload.get(field), str):
                self._send(400, {"success": False, "terminal": True, "retryable": False, "error": f"{field} must be string"}); return
        if payload.get("include_diagnostics") is not None and not isinstance(payload.get("include_diagnostics"), bool):
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "include_diagnostics must be boolean"}); return
        from .agent_consistency import ConsistencyRequest, normalize_context_phase
        try:
            phase = normalize_context_phase(payload.get("phase", ""))
        except ValueError as exc:
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": str(exc)}); return
        approval = payload.get("approval", "")
        if not isinstance(approval, (bool, str)):
            self._send(400, {"success": False, "terminal": True, "retryable": False, "error": "approval must be boolean or string"}); return
        enforce_guard = guarded or bool(approval or payload.get("override_reason"))
        focus_values = tuple(str(item).strip() for item in (payload.get("focus") or []) if str(item).strip())
        guarded_query = query_text.strip() or " ".join(focus_values[:8]).strip()
        if not guarded_query:
            guarded_query = f"repository context {str(payload.get('phase', '')).strip() or 'unspecified phase'}"

        request = ConsistencyRequest(root=root, task_id=str(payload.get("task_id", "")), session_id=str(payload.get("session_id", "")), query=guarded_query, phase=phase, focus=focus_values, workspace=str(payload.get("workspace", "")), preload_profile=str(payload.get("preload_profile", "")), token_budget=max_tokens, changed_paths=tuple(str(item) for item in (payload.get("changed_paths") or [])), base=str(payload.get("base", "HEAD")), staged=bool(payload.get("staged", False)), override_reason=str(payload.get("override_reason", "")), approval=approval, path_hints=path_controls.path_hints if path_controls else (), directory_hints=path_controls.directory_hints if path_controls else (), exclude_paths=path_controls.exclude_paths if path_controls else (), force_include_paths=path_controls.force_include_paths if path_controls else (), project_config_digest=project_config_digest, enforce_guard=enforce_guard, memory_revision=project_memory_revision, memory_revision_resolved=path_controls_requested, memory_revision_unavailable=project_memory_revision_unavailable)
        has_task_id = bool(str(payload.get("task_id", "")).strip())
        task_request = None
        if guarded_requested and has_task_id and getattr(services_module.APP, "agent_context", None):
            task_request_payload = {
                "task_id": payload.get("task_id", ""),
                "session_id": payload.get("session_id", ""),
                "token_budget": max_tokens,
                "root": root,
                "phase": payload.get("phase", ""),
                "focus": payload.get("focus") or [],
                "preload_profile": payload.get("preload_profile", ""),
                "changed_paths": payload.get("changed_paths") or [],
                "repository_revision": payload.get("repository_revision", payload.get("repo_revision", "")),
                "since_hash": payload.get("task_since_hash", ""),
                "_scoped_task_only": True,
                "clone_id": payload.get("clone_id", ""),
                "worktree_id": payload.get("worktree_id", ""),
                "branch": payload.get("branch", ""),
                "repository_id": payload.get("repository_id", ""),
                "include_diagnostics": payload.get("include_diagnostics", False),
            }
            task_request = services_module.build_context_request(
                task_request_payload,
                project_context=services_module._trusted_project_context(root),
            )
            if not enforce_guard and phase not in {"review", "test"}:
                from dataclasses import replace
                task_request = replace(task_request, include_git_changes=False)
        task_context_unavailable = False
        if guarded_requested and has_task_id and (enforce_guard or task_request is not None):
            preflight = services_module.APP.services.preflight_guard_task_state(request)
            if preflight is not None:
                if enforce_guard:
                    status_code = int(preflight.get("status_code", 503))
                    response = {key: value for key, value in preflight.items() if key != "status_code"}
                    self._send(status_code, response); return
                # Task context is optional for routine repository retrieval.
                # Never compile it when its scope could not be verified.
                task_context_unavailable = True
                task_request = None
        context_preparation_ms = round(
            (clock() - context_request_started) * 1000.0, 1,
        )
        context_retrieval_started = clock()
        try:
            result = _run_adaptive_context_pack(
                services_module.APP.services,
                {
                    **payload,
                    "request": request,
                    "mode": mode,
                    "since_hash": str(payload.get("since_hash", "")),
                },
            )
        except Exception as exc:
            result = {
                "success": False,
                "terminal": False,
                "retryable": True,
                "degraded": True,
                "degraded_reason": "repository_context_unavailable",
                "error": f"repository context unavailable: {type(exc).__name__}",
            }
        context_retrieval_ms = round(
            (clock() - context_retrieval_started) * 1000.0, 1,
        )
        if (
            isinstance(result, dict)
            and result.get("stop_code") == "context_approval_required"
            and result.get("requires_approval") is True
        ):
            result.update({"context": "", "evidence": [], "evidence_ids": []})
            self._send(200, result); return
        if task_context_unavailable and isinstance(result, dict):
            result["task_context_unavailable"] = True
        repository_failed = isinstance(result, dict) and result.get("success") is False
        if repository_failed and result.get("error_code") in {
            "execution_budget_exceeded", "invalid_execution_budget",
        }:
            status, response = services_module._api_result_http_response(result)
            self._send(status, response); return
        if repository_failed and result.get("stop_code") == "context_diff_incomplete":
            status, response = services_module._api_result_http_response(result)
            self._send(status, response); return
        if repository_failed and (not (guarded_requested and has_task_id) or task_context_unavailable):
            status_code = 503 if result.get("retryable") is True else 500
            self._send(status_code, result); return
        if enforce_guard and has_task_id and not getattr(services_module.APP, "agent_context", None):
            self._send(503, {
                "success": False, "terminal": False, "retryable": True,
                "stop_code": "context_task_context_unavailable",
                "error": "task context compiler unavailable",
            }); return
        if guarded_requested and has_task_id and task_request is not None:
            unified = None
            try:
                compiled = services_module.APP.agent_context.compile(task_request)
                unified = services_module.compose_task_context(
                    task_id=task_request.task_id,
                    compiled=compiled,
                    repository=result if isinstance(result, dict) else {"success": False, "error": "repository context response must be an object"},
                    token_budget=task_request.token_budget,
                )
            except Exception as exc:
                if not enforce_guard and isinstance(result, dict):
                    result["task_context_unavailable"] = True
                if enforce_guard:
                    self._send(503, {
                        "success": False, "terminal": False, "retryable": True,
                        "stop_code": "context_task_context_unavailable",
                        "error": f"task context receipt unavailable: {type(exc).__name__}",
                    }); return
            if unified is not None:
                provenance = unified.get("provenance") if isinstance(unified, dict) else None
                receipt_complete = bool(
                    isinstance(unified, dict)
                    and unified.get("success") is True
                    and unified.get("complete") is True
                    and isinstance(unified.get("text"), str)
                    and str(unified.get("context_id") or "").strip()
                    and str(unified.get("etag") or "").strip()
                    and isinstance(provenance, dict)
                    and str(provenance.get("repository_revision") or "").strip()
                    and provenance.get("status") == "success"
                )
                if not receipt_complete:
                    if not enforce_guard and isinstance(result, dict):
                        result["task_context_unavailable"] = True
                    if repository_failed:
                        if isinstance(result, dict):
                            result.setdefault("stop_code", "context_task_context_incomplete")
                            if isinstance(unified, dict) and isinstance(unified.get("text"), str) and unified["text"].strip():
                                result["task_context"] = unified
                        status_code = 503 if isinstance(result, dict) and result.get("retryable") is True else 500
                        self._send(status_code, result); return
                    if enforce_guard:
                        self._send(503, {
                            "success": False, "terminal": True, "retryable": False,
                            "stop_code": "context_task_context_incomplete",
                            "error": "task context receipt is missing, stale, or incomplete",
                            "task_context": unified if isinstance(unified, dict) else {},
                        }); return
                else:
                    if isinstance(result, dict) and not enforce_guard:
                        result["task_context"] = unified
                        result["task_context_id"] = unified["context_id"]
                    elif isinstance(result, dict):
                        from .context_delivery import persist_compiled_context
                        try:
                            context_artifact_id = persist_compiled_context(
                                services_module.APP.artifacts, unified, root=root,
                                coordination_id=task_request.coordination_id,
                                session_id=task_request.session_id,
                            )
                            unified["artifact_id"] = context_artifact_id
                            result["task_context_artifact_id"] = context_artifact_id
                        except Exception:
                            unified["artifact_unavailable"] = True
                        unified.pop("_omitted_task_goal", None)
                        result["task_context"] = unified
                        result["task_context_id"] = unified["context_id"]
        if repository_failed:
            status_code = 503 if result.get("retryable") is True else 500
            self._send(status_code, result); return
        if isinstance(result, dict) and "query" not in result:
            result["query"] = guarded_query
        attach_context_phase_timings(
            result, context_preparation_ms, context_retrieval_ms,
        )
        self._send(200, result); return
    if mode == "fast":
        context_preparation_ms = round(
            (clock() - context_request_started) * 1000.0, 1,
        )
        context_retrieval_started = clock()
        from .agent_context import ContextRequest
        result = services_module.APP.services.fast_context(
            ContextRequest(task_id=payload.get("task_id", ""), query=query_text, root=root, token_budget=max_tokens, phase="fast")
        )
        context_retrieval_ms = round(
            (clock() - context_retrieval_started) * 1000.0, 1,
        )
        if isinstance(result, dict):
            result["delivery_mode"] = mode
        attach_context_phase_timings(
            result, context_preparation_ms, context_retrieval_ms,
        )
        self._send(200, result); return
    context_preparation_ms = round(
        (clock() - context_request_started) * 1000.0, 1,
    )
    context_retrieval_started = clock()
    result = services_module.APP.services._hybrid_context(
        root, query_text,
        workspace=payload.get("workspace"), max_tokens=max_tokens,
        quality_first=mode == "adaptive",
        context_identity={
            "path_hints": path_controls.path_hints if path_controls else (),
            "directory_hints": path_controls.directory_hints if path_controls else (),
            "exclude_paths": path_controls.exclude_paths if path_controls else (),
            "force_include_paths": path_controls.force_include_paths if path_controls else (),
            "project_config_digest": project_config_digest,
            "memory_revision": project_memory_revision,
            "memory_revision_unavailable": project_memory_revision_unavailable,
        },
        path_hints=path_controls.path_hints if path_controls else (),
        directory_hints=path_controls.directory_hints if path_controls else (),
        exclude_paths=path_controls.exclude_paths if path_controls else (),
        force_include_paths=path_controls.force_include_paths if path_controls else (),
        retrieval_weights=project_retrieval_weights,
    )
    context_retrieval_ms = round(
        (clock() - context_retrieval_started) * 1000.0, 1,
    )
    if isinstance(result, dict):
        result["delivery_mode"] = mode
        if project_memory_revision_unavailable:
            result["memory_revision_unavailable"] = True
    attach_context_phase_timings(
        result, context_preparation_ms, context_retrieval_ms,
    )
    self._send(200, result); return
