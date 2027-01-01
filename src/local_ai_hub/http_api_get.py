from __future__ import annotations

import re
from typing import Any

from .http_event_cursor import MAX_EVENT_SEQUENCE
from .http_server_proxy import services_module
from .preprocess_status import project_directory_available
from .rag_constants import RAG_WORKSPACE_DEFAULT_LIMIT, RAG_WORKSPACE_MAX_LIMIT, RAG_WORKSPACE_MAX_OFFSET
from .repo_plan.schema_validation import RepoPlanValidationError
from .recipe_candidate_store import RecipeCandidateStore, RecipeCandidateStoreError
from .state_paths import configured_state_dir

_OPERATIONAL_PAGE_LIMIT = 100
_OPERATIONAL_MAX_OFFSET = 100_000


def _model_list_response(runtime: Any) -> dict[str, Any]:
    details_reader = getattr(runtime, "model_listing_details", None)
    details = None
    if callable(details_reader):
        try:
            details = details_reader()
        except Exception:
            details = None
    if not isinstance(details, list):
        details = [{"name": model, "installed": True} for model in runtime.installed_models()]
    digest_reader = getattr(runtime, "model_listing_digest", None)
    data = []
    for detail in details:
        if not isinstance(detail, dict) or not isinstance(detail.get("name"), str) or not detail["name"]:
            continue
        model = detail["name"]
        installed = detail.get("installed", True)
        if installed is not True and installed is not False:
            installed = None
        size_bytes = detail.get("size_bytes")
        context_length = detail.get("context_length")
        backend = detail.get("backend")
        item = {
            "id": model,
            "object": "model",
            "owned_by": "basalt" if backend == "basalt-cuda" else "ollama",
            "installed": installed,
            "loaded": None,
            "size_bytes": size_bytes if type(size_bytes) is int and size_bytes > 0 else None,
            "size_bytes_scope": "on_disk",
            "context_length": context_length if type(context_length) is int and context_length > 0 else None,
            "backend": backend.strip() if isinstance(backend, str) and backend.strip() else None,
        }
        if callable(digest_reader):
            try:
                digest = digest_reader(model)
            except Exception:
                digest = None
            if isinstance(digest, str) and digest:
                item["digest"] = digest
        data.append(item)
    return {"object": "list", "data": data}


def _host_stop_continuation(completion: dict, config: dict) -> str | None:
    execution = completion.get("execution")
    if not isinstance(execution, dict) or execution.get("checkpoint_blocker_count") != 0:
        return None
    scope = execution.get("scope_check")
    if scope and (not isinstance(scope, dict) or scope.get("complete") is not True):
        return None
    knowledge = execution.get("knowledge_check")
    if config.get("knowledge_guard") is True and (
        not isinstance(knowledge, dict) or knowledge.get("complete") is not True
    ):
        return None
    progress = execution.get("progress", {}).get("status")
    if progress in {
        "checkpoint_blocked", "no_recent_verified_evidence",
        "repeated_failed_verification", "repeated_completion_attempts",
        "completion_attempt_history_unavailable", "repeated_checkpoint_pattern",
        "checkpoint_cycle", "checkpoint_churn_without_evidence",
    }:
        return None
    next_obligation = execution.get("next_obligation")
    if isinstance(next_obligation, dict) and next_obligation.get("criterion") in execution.get(
        "problems", {},
    ).get("owner_handoff_criteria", []):
        return None
    if progress == "open_blocking_problem":
        return "resolve_blocking_problem"
    if execution.get("ready_for_completion_attempt") is True and completion.get("complete") is True:
        return "verify_completion"
    if completion.get("complete") is False and isinstance(next_obligation, dict):
        return "remaining_work"
    return None


def _training_count_map(value: Any, *, allowed: frozenset[str] | None = None) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, int] = {}
    for key, count in value.items():
        if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key):
            continue
        if allowed is not None and key not in allowed:
            continue
        if type(count) is int and count >= 0:
            result[key] = count
    return dict(sorted(result.items()))


def _training_count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _training_decision_artifacts(value: Any) -> dict[str, Any]:
    """Return bounded artifact identity and activation state without local paths."""
    if (not isinstance(value, dict) or value.get("status") != "available"
            or _training_count(value.get("revision")) is None or not isinstance(value.get("roles"), dict)):
        return {"status": "unavailable", "revision": None, "roles": {},
                "runtime_execution": "not_assessed"}
    roles: dict[str, dict[str, Any]] = {}
    for role, entry in value["roles"].items():
        if (not isinstance(role, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", role)
                or not isinstance(entry, dict)):
            continue
        artifact_status = entry.get("status")
        summary: dict[str, Any] = {
            "status": artifact_status if isinstance(artifact_status, str)
            and artifact_status in {"files_verified", "unverified"} else "unknown"
        }
        for key in ("contract_version", "qualification_id"):
            item = entry.get(key)
            if isinstance(item, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", item):
                summary[key] = item
        artifact_sha256 = entry.get("artifact_sha256")
        if isinstance(artifact_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", artifact_sha256):
            summary["artifact_sha256"] = artifact_sha256
        activated_revision = _training_count(entry.get("activated_revision"))
        if activated_revision is not None:
            summary["activated_revision"] = activated_revision
        roles[role] = summary
    runtime_execution = value.get("runtime_execution")
    if (not isinstance(runtime_execution, str)
            or runtime_execution not in {"not_assessed", "verified", "unverified"}):
        runtime_execution = "not_assessed"
    return {"status": "available", "revision": value["revision"], "roles": dict(sorted(roles.items())),
            "runtime_execution": runtime_execution}


def _training_recent_artifacts(store: Any, items: list[dict] | None) -> dict[str, dict]:
    """Project recorded receipts from at most the 25 most recent jobs."""
    import sqlite3

    from .training_role_artifact_status import training_role_artifact_status

    read = getattr(store, "get_job", None)
    if not callable(read) or not isinstance(items, list):
        return {}
    roles = {"nomic": "embedding_nomic", "qwen": "preprocessing_qwen", "gemma": "preprocessing_gemma"}
    result = {}
    for item in items[:25]:
        if item.get("state") != "complete":
            continue
        try:
            job = read(item["job_id"])
            if not isinstance(job, dict) or job.get("state") != "complete" or job.get("revision") != item["revision"]:
                continue
            status = training_role_artifact_status(job)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error):
            continue
        role = roles.get(status.get("role"))
        if role and status.get("artifact_status") == "receipt_recorded" and role not in result:
            result[role] = {key: value for key, value in status.items() if key != "role"}
    return result


def _training_model_lifecycle(decision_artifacts: dict[str, Any], recorded: dict | None = None) -> dict[str, dict[str, Any]]:
    """Expose per-role evidence states without inventing qualification or benchmark results."""
    registry_available = decision_artifacts.get("status") == "available"
    registered_roles = decision_artifacts.get("roles") if registry_available else {}
    registered_roles = registered_roles if isinstance(registered_roles, dict) else {}
    decision = registered_roles.get("decision")
    if isinstance(decision, dict):
        artifact_status = decision.get("status", "unknown")
        qualification_id = decision.get("qualification_id")
        artifact_sha256 = decision.get("artifact_sha256")
        activated_revision = decision.get("activated_revision")
    else:
        artifact_status = "not_registered" if registry_available else "unavailable"
        qualification_id = None
        artifact_sha256 = None
        activated_revision = None

    decision_state = {
        "artifact_status": artifact_status,
        "qualification_status": "id_recorded" if qualification_id is not None else "not_assessed",
        "benchmark_status": "not_assessed",
        "hardware_compatibility_status": "not_assessed",
        "activation_status": "revision_recorded" if activated_revision is not None else "not_assessed",
        "artifact_sha256": artifact_sha256,
        "qualification_id": qualification_id,
        "activated_revision": activated_revision,
    }
    unassessed = {
        "artifact_status": "not_assessed",
        "qualification_status": "not_assessed",
        "benchmark_status": "not_assessed",
        "hardware_compatibility_status": "not_assessed",
        "activation_status": "not_assessed",
        "artifact_sha256": None,
        "qualification_id": None,
        "activated_revision": None,
    }
    roles = {
        "decision": decision_state,
        "embedding_nomic": dict(unassessed),
        "preprocessing_qwen": dict(unassessed),
        "preprocessing_gemma": dict(unassessed),
    }
    for role in ("embedding_nomic", "preprocessing_qwen", "preprocessing_gemma"):
        if recorded and role in recorded:
            roles[role] = recorded[role]
    return roles


def _training_capture_configuration(config: object, collector: object | None = None) -> dict | None:
    """Expose configured and effective scope counts without disclosing authorized paths."""
    if not isinstance(config, dict):
        return None
    capture = config.get("training_capture")
    if not isinstance(capture, dict):
        return None
    enabled, mode = capture.get("enabled"), capture.get("mode")
    roots, code_roots = capture.get("personal_roots"), capture.get("personal_code_roots")
    teacher = capture.get("teacher")
    teacher_enabled = isinstance(teacher, dict) and teacher.get("enabled") is True
    if (type(enabled) is not bool or mode not in ("metadata", "personal")
            or not isinstance(roots, (list, tuple)) or not isinstance(code_roots, (list, tuple))
            or not all(isinstance(item, str) and item.strip() for item in (*roots, *code_roots))):
        return None
    effective_roots = getattr(collector, "personal_roots", None)
    effective_count = (
        len(effective_roots) if isinstance(effective_roots, (set, frozenset, list, tuple)) else None
    )
    capture_configured = enabled and mode == "personal" and bool(roots) and bool(code_roots)
    capture_active = (
        capture_configured and getattr(collector, "enabled", None) is True
        and getattr(collector, "mode", None) == "personal"
        and getattr(getattr(getattr(collector, "_retrieval_store", None), "state_store", None), "enabled", None) is True
        and effective_count is not None and effective_count > 0
    )
    return {
        "enabled": enabled,
        "mode": mode,
        "teacher_enabled": teacher_enabled,
        "configured_root_count": len(roots),
        "configured_code_root_count": len(code_roots),
        "effective_personal_root_count": effective_count,
        "content_capture_configured": capture_configured,
        "content_capture_status": (
            "active" if capture_active else "not_active" if effective_count is not None else "not_assessed"
        ),
    }


class HttpGetMixin:
    def _handle_get_model_training_status(self, query: dict[str, list[str]]) -> None:
        if query:
            self._send(400, {
                "success": False, "error": "training status does not accept query parameters",
                "terminal": True, "retryable": False,
            })
            return

        app = services_module.APP
        capture_configuration = _training_capture_configuration(
            getattr(app, "config", None), getattr(app, "training_collector", None),
        )
        status_reader = getattr(app, "_model_training_pipeline_status", None)
        decision_reader = getattr(app, "_decision_artifact_status", None)
        try:
            status = status_reader() if callable(status_reader) else None
        except Exception:
            status = None
        try:
            decision_artifacts = _training_decision_artifacts(
                decision_reader() if callable(decision_reader) else None
            )
        except Exception:
            decision_artifacts = _training_decision_artifacts(None)
        if not isinstance(status, dict) or status.get("storage_status") != "available":
            self._send(200, {
                "success": True,
                "storage_status": "unavailable",
                "capture_configuration": capture_configuration,
                "roles": None,
                "examples": None,
                "teacher_queue": None,
                "training_jobs": None,
                "qualification_status": "not_assessed",
                "artifact_status": "not_assessed",
                "activation_status": "not_assessed",
                "decision_artifacts": decision_artifacts,
                "model_lifecycle": _training_model_lifecycle(decision_artifacts),
            })
            return

        role_review = status.get("role_review")
        role_rows = role_review.get("roles") if isinstance(role_review, dict) else None
        role_data_available = (
            isinstance(role_review, dict)
            and role_review.get("status") == "available"
            and isinstance(role_rows, dict)
        )
        roles: dict[str, dict[str, Any]] = {}
        if role_data_available:
            for role, counts in role_rows.items():
                if not isinstance(role, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", role) or not isinstance(counts, dict):
                    continue
                roles[role] = {
                    "by_stage": _training_count_map(counts.get("stages")),
                    "approved_groups": _training_count(counts.get("approved_groups")),
                    "unbound_approved_examples": _training_count(counts.get("unbound_approved_examples")),
                }

        teacher_statuses = frozenset({"queued", "running", "paused", "verified", "abstained", "cancelled"})
        job_statuses = frozenset({"queued", "running", "paused", "failed", "complete", "cancelled"})
        import sqlite3

        queue_reader = getattr(getattr(app, "model_pipeline", None), "list_teacher_queue", None)
        queue_items = None
        if callable(queue_reader):
            try:
                rows = queue_reader(limit=25, offset=0)
                queue_items = [
                    {key: row.get(key) for key in ("queue_id", "task", "status", "revision")}
                    for row in rows if isinstance(row, dict)
                    and isinstance(row.get("queue_id"), str) and re.fullmatch(r"[0-9a-f]{32}", row["queue_id"])
                    and row.get("task") in ("decision", "embedding", "preprocessing")
                    and isinstance(row.get("status"), str) and row["status"] in teacher_statuses
                    and type(row.get("revision")) is int and row["revision"] > 0
                ]
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
                queue_items = None
        teacher_counts = _training_count_map(status.get("teacher_queue_by_status"), allowed=teacher_statuses)
        job_reader = getattr(getattr(app, "model_pipeline", None), "list_training_jobs", None)
        job_items = None
        if callable(job_reader):
            try:
                job_items = [
                    {**{key: row.get(key) for key in ("job_id", "state", "revision")},
                     "control_request": row.get("control_request") if row.get("control_request") in ("pause", "cancel") else None}
                    for row in job_reader(limit=25) if isinstance(row, dict)
                    and isinstance(row.get("job_id"), str)
                    and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", row["job_id"])
                    and isinstance(row.get("state"), str) and row["state"] in job_statuses
                    and type(row.get("revision")) is int and row["revision"] > 0
                ]
            except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
                job_items = None
        job_counts = _training_count_map(status.get("training_jobs_by_status"), allowed=job_statuses)
        self._send(200, {
            "success": True,
            "storage_status": "available",
            "capture_configuration": capture_configuration,
            "roles": dict(sorted(roles.items())) if role_data_available else None,
            "role_count": len(roles) if role_data_available else None,
            "approved_group_count": (
                sum(row["approved_groups"] or 0 for row in roles.values()) if role_data_available else None
            ),
            "examples": {
                "total": _training_count(status.get("example_count")),
                "by_stage": _training_count_map(status.get("by_stage")),
            },
            "teacher_queue": {
                "total": _training_count(status.get("teacher_queue_count")),
                "items": queue_items,
                "by_status": teacher_counts,
            },
            "training_jobs": {
                "items": job_items,
                "total": _training_count(status.get("training_job_count")),
                "open": sum(job_counts.get(state, 0) for state in ("queued", "running", "paused")),
                "by_state": job_counts,
            },
            "qualification_status": (
                role_review.get("qualification")
                if isinstance(role_review, dict) and role_review.get("qualification") in {"not_assessed", "unknown"}
                else "not_assessed"
            ),
            "artifact_status": "not_assessed",
            "activation_status": "not_assessed",
            "decision_artifacts": decision_artifacts,
            "model_lifecycle": _training_model_lifecycle(
                decision_artifacts, _training_recent_artifacts(getattr(app, "model_pipeline", None), job_items)
            ),
        })

    def _handle_host_stop_decision(self, root: str, query: dict[str, list[str]]) -> None:
        from .agent_task_models import TaskScopeSnapshot, TaskStatus
        from .verification_rules import evaluate_project_completion
        from .verified_execution import EXECUTION_KEY

        if set(query) != {"root", "stop_session_id"} or any(len(values) != 1 for values in query.values()):
            self._send(400, {"success": False, "error": "Stop requires one root and one session ID",
                             "terminal": True, "retryable": False})
            return
        session_id = query["stop_session_id"][0]
        if not session_id or session_id != session_id.strip() or len(session_id) > 256 or "\x00" in session_id:
            self._send(400, {"success": False, "error": "Invalid Stop session ID",
                             "terminal": True, "retryable": False})
            return
        app = services_module.APP
        tasks = app.agent_tasks
        verifier = getattr(app, "agent_verification", None)
        allow = {"success": True, "continuation": None}
        if verifier is None or not verifier.state_store.enabled:
            self._send(200, allow)
            return
        try:
            scope = TaskScopeSnapshot.capture(root)

            def bound_tasks():
                return tasks.list_tasks(
                    status=TaskStatus.ACTIVE, limit=2, repo_root=root, observed_scope=scope,
                    bound_session_id=session_id, require_current_snapshot=True,
                )

            page = bound_tasks()
            if page.query_truncated or len(page.tasks) != 1:
                self._send(200, allow)
                return
            task = page.tasks[0]
            config = task.contract.slo_profile.get(EXECUTION_KEY)
            if (not scope.matches(task) or task.is_stale or task.checkpoint.blockers
                    or not isinstance(config, dict) or config.get("host_continuation") is not True):
                self._send(200, allow)
                return
            revision, revision_stop = services_module._completion_revision_or_stop(
                root, getattr(app, "repo_tools", None), getattr(app, "repo_state", None),
            )
            if revision_stop:
                self._send(200, allow)
                return
            result = evaluate_project_completion(
                verifier, task.task_id, root=root, current_revision=revision,
                state_dir=verifier.state_store.db_path.parent, obligation_limit=1,
            )
            continuation = _host_stop_continuation(result.to_dict(), config)
            if continuation is not None:
                if services_module.authorized_repository_root(app.config, root) != root or not scope.is_current():
                    self._send(200, allow)
                    return
                latest = bound_tasks()
                if latest.query_truncated or latest.tasks != (task,) or latest.tasks[0].is_stale:
                    self._send(200, allow)
                    return
        except (OSError, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
            self._send(200, allow)
            return
        self._send(200, {"success": True, "continuation": continuation})

    @staticmethod
    def _operational_inventory_page(query: dict[str, list[str]], *, default_limit: int) -> tuple[int, int]:
        values = []
        for field, default in (("limit", default_limit), ("offset", 0)):
            supplied = query.get(field, [str(default)])
            if (len(supplied) != 1 or not supplied[0].isascii() or not supplied[0].isdecimal()
                    or len(supplied[0]) > 6):
                raise ValueError("limit must be one integer in 1..100 and offset one integer in 0..100000")
            values.append(int(supplied[0]))
        limit, offset = values
        if not 1 <= limit <= _OPERATIONAL_PAGE_LIMIT or not 0 <= offset <= _OPERATIONAL_MAX_OFFSET:
            raise ValueError("limit must be one integer in 1..100 and offset one integer in 0..100000")
        return limit, offset

    def _handle_get_registered_operations(self, query: dict[str, list[str]]) -> None:
        from .registered_operation_inventory import (
            OperationInventoryChanged, OperationInventoryDeadline, OperationInventoryDisabled,
            OperationInventoryUnavailable, read_registered_operation_inventory,
        )
        try:
            result = read_registered_operation_inventory(services_module.APP, query)
        except OperationInventoryChanged:
            self._send(409, {"success": False, "error_code": "operation_scope_changed",
                             "error": "Registered operation scope changed; restart from offset zero.",
                             "terminal": True, "retryable": False, "restart_offset": 0})
            return
        except OperationInventoryDisabled:
            self._send(403, {"success": False, "error": "Coordination inventory is disabled.",
                             "error_code": "capability_disabled", "terminal": True, "retryable": False})
            return
        except ValueError:
            self._send(400, {"success": False, "error": "Invalid registered operation inventory query.",
                             "error_code": "invalid_operation_inventory_query",
                             "terminal": True, "retryable": False})
            return
        except OperationInventoryDeadline:
            self._send(408, {"success": False, "error": "Operation inventory deadline exceeded.",
                             "error_code": "request_deadline_exceeded", "timed_out": True,
                             "terminal": True, "retryable": False})
            return
        except OperationInventoryUnavailable:
            self._send(503, {"success": False, "error": "Registered operation inventory unavailable",
                             "error_code": "operation_inventory_unavailable", "retryable": True})
            return
        self._send(200, result)

    def _handle_get_recipe_candidates(self, query: dict[str, list[str]]) -> None:
        if query:
            self._send(400, {
                "success": False,
                "error_code": "invalid_recipe_candidate_query",
                "terminal": True,
                "retryable": False,
            })
            return
        try:
            state_dir = configured_state_dir(services_module.APP.config, create=False)
            versions = RecipeCandidateStore(state_dir).list_versions()
        except RecipeCandidateStoreError:
            self._send(503, {
                "success": False,
                "error_code": "recipe_candidate_store_unavailable",
                "terminal": True,
                "retryable": False,
            })
            return
        self._send(200, {
            "success": True,
            "candidate_versions": versions,
            "execution": {"performed": False, "activation_performed": False},
        })

    def _handle_get_task_daemons(self, query: dict[str, list[str]]) -> None:
        if set(query) - {"root", "task_id", "daemon_id", "limit", "offset"} or any(len(values) != 1 for values in query.values()):
            self._send(400, {"success": False, "error": "Daemon status accepts one root, task_id, optional daemon_id, and list limit/offset.",
                             "error_code": "invalid_daemon_query", "terminal": True, "retryable": False})
            return
        try:
            limit, offset = self._operational_inventory_page(query, default_limit=100)
            if "daemon_id" in query and {"limit", "offset"}.intersection(query):
                raise ValueError("limit and offset apply only to daemon lists")
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "error_code": "invalid_page",
                             "terminal": True, "retryable": False})
            return
        if not self._bind_repository_root_query(query):
            return
        task_id = (query.get("task_id") or [""])[0]
        daemon_id = (query.get("daemon_id") or [None])[0]
        if not task_id or len(task_id) > 256 or (daemon_id is not None and (
            not daemon_id or daemon_id != daemon_id.strip() or "\x00" in daemon_id or len(daemon_id) > 128
        )):
            self._send(400, {"success": False, "error": "A canonical task_id and optional daemon_id are required.",
                             "error_code": "invalid_daemon_query", "terminal": True, "retryable": False})
            return
        tasks = getattr(services_module.APP, "agent_tasks", None)
        if tasks is None or not getattr(getattr(tasks, "state_store", None), "enabled", False):
            self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False})
            return
        root = query["root"][0]
        if not self._validate_memory_task_identity(root, [task_id]):
            return
        if daemon_id is not None and not services_module.detailed_diagnostics_enabled(
            services_module.APP.config, store=getattr(services_module.APP, "debug_traces", None),
        ):
            self._send(409, services_module.diagnostics_disabled_response())
            return
        # The service repeats command-policy authorization and filters by this
        # registered task. Never fall back to the process registry or log files.
        result = services_module.APP.services.daemon_status(daemon_id, task_id=task_id)
        if not isinstance(result, dict):
            self._send(502, {"success": False, "error": "Daemon status unavailable.", "retryable": True})
            return
        if result.get("success") is False:
            status, response = services_module._api_result_http_response(result)
            if result.get("policy_blocked") is True:
                status = 403
                response = {**response, "status_code": status}
            self._send(status, response)
            return
        if daemon_id is not None:
            self._send(200, {**result, "root": root, "task_id": task_id})
            return
        items = result.get("daemons")
        if not isinstance(items, list):
            self._send(502, {"success": False, "error": "Daemon status unavailable.", "retryable": True})
            return
        total = len(items)
        page = items[offset:offset + limit]
        has_more = offset + len(page) < total
        next_offset = offset + len(page) if has_more and offset + len(page) <= _OPERATIONAL_MAX_OFFSET else None
        self._send(200, {
            **result, "root": root, "task_id": task_id, "daemons": page,
            "count": total, "total": total, "returned_count": len(page), "limit": limit, "offset": offset,
            "complete": offset == 0 and not has_more, "has_more": has_more, "next_offset": next_offset,
            "pagination_limited": has_more and next_offset is None,
        })

    @staticmethod
    def _registered_rag_workspace_roots(workspaces: list[dict]) -> tuple[dict[str, dict | None], bool]:
        workspace_ids = [str(item.get("workspace", "")) for item in workspaces if item.get("workspace")]
        if not workspace_ids:
            return {}, True
        preprocessor = getattr(services_module.APP, "preprocessor", None)
        if preprocessor is None:
            return {}, False
        con = None
        try:
            con = preprocessor._connect()
            placeholders = ",".join("?" for _ in workspace_ids)
            rows = con.execute(
                f"SELECT workspace, root, status, phase, updated_at FROM projects WHERE workspace IN ({placeholders})",
                workspace_ids,
            ).fetchall()
            registrations: dict[str, dict | None] = {}
            for row in rows:
                workspace = str(row["workspace"])
                if workspace in registrations:
                    # A workspace shared by multiple roots cannot identify one
                    # project's status or authorize a project navigation target.
                    registrations[workspace] = None
                else:
                    registrations[workspace] = dict(row)
            return registrations, True
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError, services_module.sqlite3.Error):
            return {}, False
        finally:
            if con is not None:
                con.close()

    def _identify_rag_workspaces(self, workspaces: list[dict]) -> list[dict]:
        roots, registry_known = self._registered_rag_workspace_roots(workspaces)
        identified = []
        for item in workspaces:
            row = dict(item)
            workspace_id = str(row.pop("workspace", ""))
            row["workspace_id"] = workspace_id
            registration = roots.get(workspace_id)
            root = str(registration["root"]) if registration else None
            if root:
                row["root"] = root
                row["project"] = services_module.Path(root).name
                row["root_available"] = project_directory_available(root)
                row["registration_status"] = "registered"
                row["preprocessing"] = {key: registration[key] for key in ("status", "phase", "updated_at")}
            else:
                row["registration_status"] = "unregistered" if registry_known and workspace_id not in roots else "unknown"
            identified.append(row)
        return identified

    def _handle_get_rag_workspaces(self, query: dict[str, list[str]]) -> None:
        try:
            limit, offset = RAG_WORKSPACE_DEFAULT_LIMIT, 0
            workspace_query = ""
            if query:
                keys = set(query)
                if keys not in ({"limit", "offset"}, {"limit", "offset", "query"}):
                    raise ValueError
                limit_raw, offset_raw = query["limit"], query["offset"]
                for values in (limit_raw, offset_raw):
                    if len(values) != 1 or len(values[0]) > 10 or not values[0].isascii() or not values[0].isdecimal():
                        raise ValueError
                limit, offset = int(limit_raw[0]), int(offset_raw[0])
                query_raw = query.get("query", [""])
                if (len(query_raw) != 1 or len(query_raw[0]) > 256
                        or any(ord(char) < 32 for char in query_raw[0])):
                    raise ValueError
                workspace_query = query_raw[0].strip()
            if not 1 <= limit <= RAG_WORKSPACE_MAX_LIMIT or offset > RAG_WORKSPACE_MAX_OFFSET:
                raise ValueError
        except ValueError:
            self._send(400, {
                "success": False,
                "error": "limit and offset must be single integers; limit must be 1..100 and offset 0..2147483647",
                "error_code": "invalid_page",
            })
            return
        workspaces, total = services_module.APP.rag.list_workspaces(
            limit, offset, query=workspace_query,
        )
        if total == 0 and workspace_query and services_module.Path(workspace_query).is_absolute():
            # The RAG store indexes workspace IDs, while users often paste a
            # registered project path. Resolve that path before searching.
            preprocessor = getattr(services_module.APP, "preprocessor", None)
            con = None
            try:
                if preprocessor is None:
                    raise RuntimeError("project registry unavailable")
                con = preprocessor._connect()
                normalize = lambda path: services_module.os.path.normcase(
                    services_module.os.path.normpath(str(path))
                )
                target = normalize(workspace_query)
                matches = {
                    str(row["workspace"]) for row in con.execute(
                        "SELECT root, workspace FROM projects WHERE workspace IS NOT NULL"
                    ) if normalize(row["root"]) == target
                }
            except (AttributeError, OSError, RuntimeError, services_module.sqlite3.Error):
                self._send(503, {"success": False, "error_code": "project_registry_unavailable",
                                 "retryable": True})
                return
            finally:
                if con is not None:
                    con.close()
            if len(matches) == 1:
                workspace_id = next(iter(matches))
                _, count = services_module.APP.rag.list_workspaces(0, 0, query=workspace_id)
                candidates, _ = services_module.APP.rag.list_workspaces(count, 0, query=workspace_id)
                exact = [row for row in candidates if row["workspace"] == workspace_id]
                workspaces, total = exact[offset:offset + limit], len(exact)
            else:
                workspaces, total = [], 0
        response = {
            "success": True,
            "workspaces": self._identify_rag_workspaces(workspaces),
            "total": total,
            "limit": limit,
            "offset": offset,
        }
        if workspace_query:
            response["query"] = workspace_query
        self._send(200, response)

    def do_GET(self) -> None:
        self._handler_execution_started = services_module.time.perf_counter()
        parsed = services_module.urlparse(self.path)
        path = parsed.path
        if not self._reject_identity_fields(query_params := services_module.parse_qs(parsed.query, keep_blank_values=True)):
            return
        try:
            self._reject_retired_http_fields(path, query_params)
        except services_module.RequestBodyError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
            return
        static_surface_request = path == "/api/capabilities" and "surface" in query_params
        if (not static_surface_request
                and path not in {"/api/coord/plan-catalog", "/api/operations/inventory"}
                and "root" in query_params and query_params["root"]):
            self._request_root = str(query_params["root"][0])
        if path == "/health":
            self._handle_health_route(path)
            return
        if path == "/ready":
            self._handle_health_route(path)
            return
        if path.rstrip("/") in {"", "/favicon.ico"}:
            self._send(404, {"success": False, "error": "Route not found."})
            return
        if not path.startswith("/api/"):
            self._send(404, {"success": False, "error": "Route not found."})
            return
        if services_module.APP is None:
            self._send(503, {"success": False, "error": "hub starting up; please retry", "status_code": 503, "retryable": True})
            return
        # Loopback mode reads expose only local
        # runtime state, while mode mutations remain authenticated.
        if path == "/api/mode" and not services_module._is_loopback_peer(self):
            self._send(403, {"success": False, "error": "local_control_requires_loopback"})
            return
        elif path == "/api/mode":
            if not self._validate_host_and_origin():
                return
        elif not self._require_authorized():
            return
        if path == "/api/updates":
            self._handle_desktop_updates()
            return
        if path == "/api/managed-updates":
            self._handle_managed_updates()
            return
        mode_error = services_module._http_mode_gate_error("GET", path)
        if mode_error is not None:
            self._send(503, mode_error)
            return
        if path == "/api/coord/plan-catalog":
            from .registered_plan_catalog import build_plan_catalog, plan_catalog_page_size, plan_catalog_query
            try:
                page_size = plan_catalog_page_size(query_params)
                offset, revision, plan_offset, plan_revision = plan_catalog_query(
                    {key: value for key, value in query_params.items() if key != "page_size"}
                )
            except ValueError:
                self._send(400, {"success": False, "error_code": "invalid_catalog_pagination",
                                 "error": "Invalid plan catalog pagination.", "terminal": True, "retryable": False})
                return
            app = services_module.APP
            status, catalog = build_plan_catalog(app.config, getattr(app, "preprocessor", None),
                                                 root_offset=offset, registry_revision=revision,
                                                 plan_offset=plan_offset, plan_revision=plan_revision,
                                                 page_size=page_size)
            self._send(status, catalog)
            return
        if path == "/api/operations/inventory":
            self._handle_get_registered_operations(query_params)
            return
        if static_surface_request:
            # One rootless configured capability projection for MCP bootstrap.
            # Unlike the full diagnostic capability report it never reads
            # historical evidence or probes/loads providers or hardware.
            if query_params != {"surface": ["static"]}:
                self._send(400, {"success": False, "error_code": "invalid_static_surface_request",
                                 "error": "Use only surface=static.", "terminal": True, "retryable": False})
                return
            from .static_capability_surface import build_static_capability_surface
            status, surface = build_static_capability_surface(services_module.APP.config)
            self._send(status, surface)
            return
        self._begin_trace(path)
        query = query_params if path in {
            "/api/logs/sources", "/api/logs/tail", "/api/agent-state/daemons",
            "/api/agent-state/memory", "/api/agent-state/swarm",
        } else services_module.parse_qs(parsed.query)
        trace_store = getattr(services_module.APP, "debug_traces", None) if services_module.APP is not None else None
        trace_id = str(getattr(self, "_debug_trace_id", "") or "")
        detail_enabled = services_module.detailed_diagnostics_enabled(getattr(services_module.APP, "config", {}), store=trace_store)
        if not detail_enabled and services_module.diagnostic_http_operation("GET", path):
            self._send(409, services_module.diagnostics_disabled_response())
            return
        if not detail_enabled and path in {"/api/status", "/api/live/status"}:
            full_requested = (query.get("detail") or [""])[0] == "full"
            full_live_requested = path == "/api/live/status" and "light" in query and (
                str(query["light"][0]).lower() not in {"1", "true", "yes"}
            )
            if full_requested or full_live_requested:
                self._send(409, services_module.diagnostics_disabled_response())
                return
        if not detail_enabled:
            if path == "/api/debug-traces":
                self._send(200, {"success": True, "enabled": False, "items": [], "total": 0})
                return
            if path.startswith("/api/debug-traces/") or path in {"/api/telemetry/timeline", "/api/logs/sources", "/api/logs/tail"}:
                self._send(409, {
                    "success": False, "error_code": "detailed_diagnostics_disabled",
                    "error": "Enable detailed diagnostics in desktop settings to read diagnostic detail.",
                    "terminal": True, "retryable": False,
                })
                return
        if trace_store is not None and trace_id and query:
            try:
                trace_store.update(trace_id, request={"query": query})
            except Exception:
                pass

        allowed_agent_state_get = {
            "/api/agent-state/memory",
            "/api/agent-state/daemons",
            "/api/agent-state/tasks",
            "/api/agent-state/incidents",
            "/api/agent-state/events",
            "/api/agent-state/events/stream",
            "/api/agent-state/blackboard",
            "/api/agent-state/swarm",
        }
        if path.startswith("/api/agent-state/") and path not in allowed_agent_state_get and not path.startswith("/api/agent-state/swarm/"):
            self._send(403, {"success": False, "error": "agent_state route has no root-scoped access contract", "terminal": True, "retryable": False}); return
        if path == "/api/agent-state/memory" and not self._bind_memory_query(query):
            return
        if path in {"/api/agent-state/events", "/api/agent-state/events/stream"}:
            if services_module.APP is None or not getattr(services_module.APP, "agent_state", None) or not services_module.APP.agent_state.enabled:
                self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False})
                return
            history = path == "/api/agent-state/events" and query.get("history") == ["true"]
            if not self._bind_task_event_query(query, history=history):
                return
        if path == "/api/agent-state/blackboard" and not self._bind_task_board_query(query):
            return
        if path == "/api/agent-state/swarm" or path.startswith("/api/agent-state/swarm/"):
            if not self._bind_swarm_query(query):
                return
        root_scoped_repo_get_paths = {
            "/api/git/status", "/api/git/diff", "/api/git/history_search",
            "/api/symbol_callgraph", "/api/audit_dependencies", "/api/refactor_impact", "/api/test_matrix",
            "/api/resolve_imports", "/api/security_audit", "/api/search",
            "/api/preprocess", "/api/preprocess/status", "/api/coord/worktrees", "/api/project/config",
            "/api/leases",
        }
        if (
            path.startswith("/api/repo/")
            or path.startswith("/api/code/")
            or path in root_scoped_repo_get_paths
        ) and not self._bind_repository_root_query(query):
            return
        if path == "/api/cross_project_graph" and not self._bind_multi_repository_query(query):
            return
        if path in {"/api/agent-state/tasks", "/api/agent-state/incidents"}:
            roots = query.get("root", [])
            if not roots or not roots[0]:
                name = "task" if path == "/api/agent-state/tasks" else "incident"
                self._send(400, {
                    "success": False, "error": f"canonical {name} listing requires root",
                    "error_code": "root_required", "terminal": True, "retryable": False,
                }); return
            if not self._bind_repository_root_query(query):
                return
        try:
            get_handler_name = services_module.select_get_handler(path)
            if get_handler_name is not None:
                getattr(self, get_handler_name)(query)
                return
            if path == "/api/mode":
                try:
                    mode_api = services_module._operational_mode_api()
                    jobs_path = getattr(getattr(services_module.APP, "async_jobs", None), "path", None)
                    config = getattr(services_module.APP, "config", {})
                    state_dir = services_module.Path(jobs_path).parent if jobs_path is not None else config.get("server", {}).get("state_dir", "state")
                    snapshot = mode_api.load_operational_mode(state_dir=state_dir)
                except Exception:
                    self._send(503, {"success": False, "error": "operational mode state unavailable", "retryable": True})
                    return
                response = {
                    "success": True,
                    "mode": str(getattr(snapshot, "mode", "maintenance")),
                    "revision": int(getattr(snapshot, "revision", -1)),
                    "degraded": bool(getattr(snapshot, "degraded", True)),
                }
                if response["mode"] == "preprocessing":
                    from .operational_mode import preprocessing_mode_ready
                    response["preprocessing_ready"] = preprocessing_mode_ready(state_dir, snapshot)
                if response["mode"] == "gaming":
                    unload_status = services_module._get_mode_unload_status(services_module.APP, response["revision"])
                    if unload_status is not None:
                        response["runtime_unload"] = services_module._public_gaming_unload_status(unload_status)
                if response["degraded"]:
                    response["error"] = "operational mode state is invalid"
                self._send(200, response); return
            if path == "/api/status":
                self._handle_api_status(path, query, detail_enabled)
                return
            if path == "/api/repair-priorities":
                self._handle_repair_priorities(path, query)
                return
            if path == "/api/agent-state/tasks":
                if not getattr(services_module.APP, "agent_tasks", None) or not services_module.APP.agent_tasks.state_store.enabled:
                    self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
                if "stop_session_id" in query_params:
                    self._handle_host_stop_decision(query["root"][0], query_params)
                    return
                request_root = (query.get("root") or [""])[0]
                if not request_root:
                    self._send(400, {"success": False, "error": "canonical task listing requires root", "error_code": "root_required", "terminal": True, "retryable": False}); return
                if "managed_process_metadata_preview" in query:
                    from .agent_task_models import TaskScopeSnapshot
                    from .registered_process_metadata import preview_recorded_processes
                    import sqlite3

                    if (query.get("managed_process_metadata_preview") != ["true"] or query.get("root") != [request_root]
                            or set(query) - {"root", "managed_process_metadata_preview"}):
                        self._send(400, {"success": False, "error": "Invalid recorded process metadata request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        app = services_module.APP
                        if services_module.authorized_repository_root(app.config, request_root) != request_root:
                            raise ValueError("Process metadata repository scope changed")
                        scope = TaskScopeSnapshot.capture(request_root, require_current_snapshot=False)
                        preview = preview_recorded_processes(app.agent_tasks, app.commands, scope)
                        if (preview.get("root") != request_root or
                                services_module.authorized_repository_root(app.config, request_root) != request_root):
                            raise ValueError("Process metadata repository scope changed")
                    except (AttributeError, OSError, sqlite3.Error, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
                        self._send(503, {"success": False, "error": "Recorded process metadata unavailable",
                                         "retryable": True}); return
                    self._send(200, preview); return
                if "event_metadata_preview" in query:
                    from .agent_task_models import TaskScopeSnapshot
                    from .registered_task_event_preview import preview_recorded_task_events
                    import sqlite3

                    if (query.get("event_metadata_preview") != ["true"] or query.get("root") != [request_root]
                            or set(query) - {"root", "event_metadata_preview"}):
                        self._send(400, {"success": False, "error": "Invalid task event metadata request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        app = services_module.APP
                        if services_module.authorized_repository_root(app.config, request_root) != request_root:
                            raise ValueError("Event metadata repository scope changed")
                        scope = TaskScopeSnapshot.capture(request_root, require_current_snapshot=False)
                        preview = preview_recorded_task_events(app.agent_tasks, app.agent_state, scope)
                        if (preview.get("root") != request_root or
                                services_module.authorized_repository_root(app.config, request_root) != request_root):
                            raise ValueError("Event metadata repository scope changed")
                    except (AttributeError, OSError, sqlite3.Error, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
                        self._send(503, {"success": False, "error": "Task event metadata unavailable",
                                         "retryable": True}); return
                    self._send(200, preview); return
                if "board_metadata_preview" in query:
                    from .agent_task_models import TaskScopeSnapshot
                    from .registered_task_board_preview import preview_recorded_task_boards
                    import sqlite3

                    if (query.get("board_metadata_preview") != ["true"] or query.get("root") != [request_root]
                            or set(query) - {"root", "board_metadata_preview"}):
                        self._send(400, {"success": False, "error": "Invalid task board metadata request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        app = services_module.APP
                        if services_module.authorized_repository_root(app.config, request_root) != request_root:
                            raise ValueError("Board metadata repository scope changed")
                        scope = TaskScopeSnapshot.capture(request_root, require_current_snapshot=False)
                        preview = preview_recorded_task_boards(app.agent_tasks, app.agent_blackboard, scope)
                        if (preview.get("root") != request_root or
                                services_module.authorized_repository_root(app.config, request_root) != request_root):
                            raise ValueError("Board metadata repository scope changed")
                    except (AttributeError, OSError, sqlite3.Error, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
                        self._send(503, {"success": False, "error": "Task board metadata unavailable",
                                         "retryable": True}); return
                    self._send(200, preview); return
                task_id = (query.get("task_id") or [""])[0]
                if task_id:
                    task = self._request_task(task_id, request_root, history=query.get("history") == ["true"])
                    if task is None:
                        self._send(404, {"success": False, "error": "task not found", "terminal": True, "retryable": False}); return
                    if query.get("current_snapshot") == ["true"] and self._report_task_snapshot_conflict(task, request_root):
                        return
                    from .agent_task_binding import task_binding_revision
                    from .agent_task_mutation import _checkpoint_revision

                    self._send(200, {"success": True, "task": {
                        **task.to_dict(), "binding_revision": task_binding_revision(task),
                        "checkpoint_revision": _checkpoint_revision(task.checkpoint),
                    }}); return
                status_filter = None
                if query.get("status"):
                    try:
                        status_filter = services_module.TaskStatus(str(query.get("status")[0]).strip().lower())
                    except ValueError:
                        pass
                try:
                    limit = int((query.get("limit") or [20])[0])
                    offset = int((query.get("offset") or [0])[0])
                    if not 1 <= limit <= 1000:
                        raise ValueError("limit must be between 1 and 1000")
                    if not 0 <= offset <= (1 << 31) - 1:
                        raise ValueError("offset must be between 0 and 2147483647")
                except (TypeError, ValueError) as exc:
                    self._send(400, {
                        "success": False,
                        "error": str(exc) or "limit and offset must be integers",
                        "terminal": True,
                        "retryable": False,
                    }); return
                include_stale = str((query.get("include_stale") or ["false"])[0]).lower() in ("true", "1", "yes")
                include_counts = (
                    str((query.get("include_counts") or ["true"])[0]).lower()
                    not in ("false", "0", "no")
                )
                history = query.get("history") == ["true"]
                current_snapshot = not history and query.get("current_snapshot") == ["true"]
                task_query = (query.get("query") or [""])[0]
                from .agent_task_models import TaskScopeSnapshot
                from .http_scoped_tasks import grouped_task_page, page_scoped_tasks

                scope_error = {
                    "success": False, "error": "repository scope changed during task paging",
                    "terminal": True, "retryable": False,
                }
                try:
                    canonical_root = str(services_module._strict_root_path(request_root))
                    scope = (TaskScopeSnapshot.capture(canonical_root) if current_snapshot else
                             TaskScopeSnapshot.capture(canonical_root, require_current_snapshot=False))
                except (OSError, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
                    self._send(409, scope_error); return

                task_store = services_module.APP.agent_tasks

                def scoped_task_list(**kwargs):
                    kwargs["observed_scope"] = scope
                    kwargs["require_current_snapshot"] = current_snapshot
                    if history:
                        # History reads recorded attempts without rebuilding them.
                        kwargs["refresh_projection"] = False
                    return task_store.list_tasks(
                        **kwargs, include_counts=include_counts
                    )

                def read_page():
                    return page_scoped_tasks(
                        scoped_task_list,
                        lambda task: scope.matches(task, require_current_snapshot=current_snapshot),
                        status=status_filter, limit=limit, offset=offset,
                        include_stale=include_stale, query=task_query, repo_root=request_root,
                    )

                if history or current_snapshot:
                    page = read_page()
                else:
                    page = grouped_task_page((
                        id(task_store), request_root, scope, status_filter, limit, offset,
                        include_stale, include_counts, task_query,
                    ), read_page)
                response = {
                    "success": True,
                    "tasks": [task.to_dict() for task in page["tasks"]],
                    "root": request_root,
                    "offset": offset,
                    "limit": limit,
                    "next_offset": page["next_offset"],
                    "has_more": page["has_more"],
                    "query_truncated": page["incomplete"],
                }
                if include_counts:
                    # Counts belong to this already authorized repository
                    # snapshot. Do not query or expose other repositories.
                    response.update({
                        "total_count": page["total_count"],
                        "active_count": page["active_count"],
                        "count_scope": "repository",
                    })
                # Recheck authorization and project identity immediately before sending.
                # Current tasks also require unchanged source contents.
                # No per-record Git launch and no cross-request scope cache.
                try:
                    current_root = str(services_module._strict_root_path(request_root))
                    allowed_root = services_module.authorized_repository_root(services_module.APP.config, request_root)
                    current = current_root == allowed_root == scope.root and scope.is_current()
                except (OSError, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
                    current = False
                if not current:
                    self._send(409, scope_error); return
                self._send(200, response); return
            if path == "/api/agent-state/incidents":
                if not getattr(services_module.APP, "agent_incidents", None) or not services_module.APP.agent_incidents.state_store.enabled:
                    self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
                try:
                    limit = int((query.get("limit") or [100])[0])
                    if not 1 <= limit <= 100:
                        raise ValueError("limit must be between 1 and 100")
                except (TypeError, ValueError) as exc:
                    self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
                resolved_raw = (query.get("resolved") or [None])[0]
                request_root = (query.get("root") or [""])[0]
                if not request_root:
                    self._send(400, {"success": False, "error": "canonical incident listing requires root", "terminal": True, "retryable": False}); return
                if "preview" in query:
                    from .repo_project_incidents import INCIDENT_PREVIEW_LIMIT, preview_project_incidents
                    from .repo_plan.schema_validation import RepoPlanConflictError

                    if (query.get("preview") != ["true"] or limit != INCIDENT_PREVIEW_LIMIT
                            or set(query) - {"root", "limit", "preview"}):
                        self._send(400, {"success": False, "error": "Invalid bounded incident preview request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        if services_module.authorized_repository_root(services_module.APP.config, request_root) != request_root:
                            raise RepoPlanConflictError("Incident preview repository scope changed")
                        preview = preview_project_incidents(request_root, limit=limit)
                        if (preview.get("root") != request_root or
                                services_module.authorized_repository_root(services_module.APP.config, request_root) != request_root):
                            raise RepoPlanConflictError("Incident preview repository scope changed")
                    except RepoPlanConflictError:
                        self._send(409, {"success": False, "error": "Incident preview changed during read",
                                         "terminal": True, "retryable": False}); return
                    except (OSError, ValueError, RepoPlanValidationError):
                        self._send(400, {"success": False, "error": "Incident preview unavailable",
                                         "terminal": True, "retryable": False}); return
                    self._send(200, preview); return
                from .http_post_agent_state import _canonical_project_incidents
                try:
                    resolved_filter = {}
                    if resolved_raw is not None:
                        resolved_value = str(resolved_raw).strip().lower()
                        if resolved_value not in {"true", "1", "yes", "false", "0", "no"}:
                            raise ValueError("resolved must be a boolean")
                        resolved_filter["resolved"] = resolved_value in {"true", "1", "yes"}
                    incidents = _canonical_project_incidents(request_root, limit=limit, **resolved_filter)
                except (OSError, ValueError, RepoPlanValidationError) as exc:
                    self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
                self._send(200, {"success": True, "incidents": incidents[:max(1, min(100, limit))]}); return
            if path == "/api/agent-state/memory":
                from .http_post_memory import handle_agent_state_memory

                memory_query = {name: values[0] for name, values in query.items()}
                memory_query["action"] = "get" if memory_query.get("record_id") else "find"
                memory_query.setdefault("limit", 20)
                return handle_agent_state_memory(self, memory_query)
            if path == "/api/agent-state/events":
                agent_state = getattr(services_module.APP, "agent_state", None)
                stream_id = (query.get("stream_id") or [""])[0]
                after_seq = (query.get("after_seq") or [0])[0]
                through_seq = (query.get("through_seq") or [None])[0]
                limit = (query.get("limit") or [100])[0]
                try:
                    after_seq = max(0, min(int(after_seq), MAX_EVENT_SEQUENCE))
                except (TypeError, ValueError, OverflowError):
                    after_seq = 0
                if agent_state is None:
                    self._send(403, {
                        "success": False, "events": [], "next_seq": 0,
                        "first_retained_seq": 0, "last_seq": 0, "has_more": False,
                        "gap_ranges": [], "cursor_reset": False,
                        "error": {"code": "agent_state_disabled", "message": "agent state is disabled"},
                    }); return
                try:
                    requested_limit = int(limit)
                except (TypeError, ValueError, OverflowError):
                    requested_limit = 100
                snapshot_bound = None
                if through_seq is not None:
                    try:
                        snapshot_bound = int(through_seq)
                        if snapshot_bound < 0:
                            raise ValueError("through_seq cannot be negative")
                    except (TypeError, ValueError, OverflowError):
                        try:
                            error_cursor = max(0, int(after_seq))
                        except (TypeError, ValueError, OverflowError):
                            error_cursor = 0
                        self._send(400, {
                            "success": False, "events": [], "next_seq": error_cursor,
                            "first_retained_seq": 0, "last_seq": 0, "has_more": False,
                            "gap_ranges": [], "cursor_reset": False,
                            "error": {"code": "invalid_through_seq", "message": "through_seq must be a non-negative integer"},
                        }); return
                page_kwargs = {
                    "stream_id": stream_id,
                    "after_seq": after_seq,
                    "limit": max(1, min(requested_limit, services_module.AGENT_EVENT_PAGE_MAX_LIMIT)),
                }
                if snapshot_bound is not None:
                    page_kwargs["through_seq"] = through_seq
                try:
                    page = agent_state.event_page(**page_kwargs)
                except Exception as exc:
                    logger = getattr(services_module.APP, "logger", None)
                    if logger is not None:
                        logger.warning("agent event page failed error_type=%s", type(exc).__name__)
                    try:
                        error_cursor = max(0, int(after_seq))
                    except (TypeError, ValueError, OverflowError):
                        error_cursor = 0
                    self._send(503, {
                        "success": False,
                        "events": [],
                        "next_seq": error_cursor,
                        "first_retained_seq": 0,
                        "last_seq": 0,
                        "has_more": False,
                        "gap_ranges": [],
                        "cursor_reset": False,
                        "error": {"code": "event_page_unavailable", "message": "agent event page is temporarily unavailable"},
                        "retryable": True,
                        "terminal": False,
                    }); return
                status = 200 if page.get("success") is True else (
                    403 if (page.get("error") or {}).get("code") == "agent_state_disabled" else 503
                )
                status, page = services_module._bound_agent_event_page(status, page, after_seq)
                self._send(status, page); return
            if path == "/api/agent-state/blackboard":
                if not getattr(services_module.APP, "agent_blackboard", None):
                    self._send(503, {"success": False, "error": "blackboard unavailable"}); return
                board_id = query["board_id"][0]
                section = (query.get("section") or [None])[0]
                from .agent_blackboard import scoped_board_id

                storage_id = scoped_board_id("task", query["root"][0], query["task_id"][0])
                result = services_module.APP.agent_blackboard.get(storage_id, section=section)
                if "board_id" in result:
                    result["board_id"] = board_id
                self._send(200, result); return
            if path == "/api/agent-state/swarm":
                if not getattr(services_module.APP, "swarm", None):
                    self._send(503, {"success": False, "error": "swarm coordinator unavailable"}); return
                try:
                    limit, offset = self._operational_inventory_page(query, default_limit=50)
                except ValueError as exc:
                    self._send(400, {"success": False, "error": str(exc), "error_code": "invalid_page",
                                     "terminal": True, "retryable": False}); return
                st = (query.get("state") or [None])[0]
                root = (query.get("root") or [None])[0]
                self._send(200, services_module.APP.swarm.list_swarms(state=st, limit=limit, offset=offset, root=root)); return
            if path.startswith("/api/agent-state/swarm/"):
                swarm_id = path.split("/api/agent-state/swarm/", 1)[1].strip()
                if not getattr(services_module.APP, "swarm", None):
                    self._send(503, {"success": False, "error": "swarm coordinator unavailable"}); return
                root = (query.get("root") or [None])[0]
                self._send(200, services_module.APP.swarm.get_status(swarm_id, root=root)); return
            if path == "/api/agent-state/events/stream":
                if not getattr(services_module.APP, "agent_state", None) or not services_module.APP.agent_state.enabled:
                    self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
                stream_filter = (query.get("stream_id") or [""])[0]
                kind_filter = (query.get("kind") or [""])[0]
                after_seq = max(0, min(int((query.get("after_seq") or [0])[0]), MAX_EVENT_SEQUENCE))
                timeout = float((query.get("timeout") or [0.0])[0])
                last_event_id = str(self.headers.get("Last-Event-ID", "") or (query.get("last_event_id") or [""])[0])
                self._stream_agent_events(
                    stream_id=stream_filter,
                    kind=kind_filter,
                    after_seq=after_seq,
                    timeout=timeout,
                    last_event_id=last_event_id,
                )
                return
            if path == "/api/capabilities":
                self._send(200, services_module.APP.capabilities()); return
            if path == "/api/benchmark/summary":
                if not getattr(services_module.APP, "benchmark_runner", None):
                    self._send(200, {"available": False}); return
                self._send(200, services_module.APP.benchmark_runner.get_latest_summary()); return
            if path == "/api/adoption":
                store = getattr(getattr(services_module.APP, "services", None), "adoption_metrics", None)
                if store is None:
                    self._send(200, {"success": True, "available": False}); return
                diagnostics_enabled = services_module.detailed_diagnostics_enabled(
                    getattr(services_module.APP, "config", {}),
                    store=getattr(services_module.APP, "debug_traces", None),
                )
                adoption_7d = store.report(days=7, include_activity=diagnostics_enabled)
                adoption_30d = store.report(days=30, include_activity=diagnostics_enabled)
                action_rows = adoption_30d["action_adoption"]
                action_limit = 32
                response = {
                    "success": True,
                    "available": True,
                    # Preserve the original field and shape for existing clients.
                    "adoption": adoption_7d,
                    "adoption_30d": {
                        "days": adoption_30d["days"],
                        "totals": adoption_30d["totals"],
                        "routing_adoption": adoption_30d["routing_adoption"],
                        "action_adoption": action_rows[:action_limit],
                        "action_adoption_status": {
                            "rows_returned": min(len(action_rows), action_limit),
                            "rows_total": len(action_rows),
                            "row_limit": action_limit,
                            "truncated": len(action_rows) > action_limit,
                        },
                        "blocked_reasons": adoption_30d["blocked_reasons"],
                        "terminal_failures": adoption_30d["terminal_failures"],
                        **({
                            "mcp_activity": adoption_30d["mcp_activity"],
                            "mcp_clients": adoption_30d["mcp_clients"],
                            "mcp_activity_status": adoption_30d["mcp_activity_status"],
                        } if diagnostics_enabled else {}),
                    },
                    "measurement": {
                        "collection_enabled_now": diagnostics_enabled,
                        "historical_window_coverage": "unknown",
                        "retention_days": int(getattr(store, "retention_days", 35)),
                        "zero_means_no_recorded_events": True,
                        "traffic_classification": "client_profile_outcome_only",
                        "client_attribution": "adapter_or_protocol_declared_unverified",
                        "opportunity_measurement": "unavailable_without_controlled_client_traces",
                        "activity_detail_included": diagnostics_enabled,
                    },
                }
                self._send(200, response); return
            if path == "/api/desktop/resources":
                from .desktop_resources import resource_snapshot

                ollama = services_module.APP.config.get("ollama", {})
                backend_url = (
                    ollama.get("url", "http://localhost:11434")
                    if isinstance(ollama, dict)
                    else None
                )
                snapshot = resource_snapshot(backend_url)
                scheduler = getattr(services_module.APP, "scheduler", None)
                reservation_snapshot = getattr(scheduler, "gpu_reservation_snapshot", None)
                gpu_reservation = (
                    reservation_snapshot()
                    if callable(reservation_snapshot)
                    else {"success": False, "error": "GPU reservation status unavailable"}
                )
                if isinstance(snapshot, dict):
                    snapshot = {**snapshot, "gpu_reservation": gpu_reservation}
                self._send(200, snapshot); return
            if path == "/api/metrics":
                try:
                    days = int((query.get("days") or [30])[0])
                except (TypeError, ValueError, OverflowError):
                    self._send(400, {
                        "success": False,
                        "error": "days must be an integer",
                        "terminal": True,
                        "retryable": False,
                    }); return
                scope = str((query.get("scope") or ["window"])[0])
                flush_requested = str((query.get("flush") or ["0"])[0]).lower() in {"1", "true", "yes"}
                try:
                    metrics = services_module.APP.telemetry.summary(days, scope=scope, _flush=flush_requested)
                    from .retrieval_fallback_metrics import retrieval_fallback_summary
                    metrics["retrieval_fallbacks"] = retrieval_fallback_summary(services_module.APP.telemetry, days)
                    if "retrieval_trace_id" in query:
                        from .retrieval_trace import retrieval_trace_page
                        metrics["retrieval_trace"] = retrieval_trace_page(
                            services_module.APP.telemetry, query["retrieval_trace_id"][0])
                except ValueError as exc:
                    self._send(400, {
                        "success": False, "error": str(exc), "terminal": True, "retryable": False,
                    }); return
                self._send(200, {"success": True, "metrics": metrics}); return
            if path == "/api/telemetry/report":
                try:
                    days = int((query.get("days") or [30])[0])
                except (TypeError, ValueError, OverflowError):
                    self._send(400, {
                        "success": False,
                        "error": "days must be an integer",
                        "terminal": True,
                        "retryable": False,
                    }); return
                scope = str((query.get("scope") or ["window"])[0])
                try:
                    recent_errors = int((query.get("error_limit") or [25])[0])
                    query_values = services_module.parse_qs(parsed.query, keep_blank_values=True)
                    if "error_offset" in query_values:
                        raise ValueError("error_offset is retired; use error_cursor")
                    error_cursor_values = query_values.get("error_cursor")
                    error_cursor = error_cursor_values[0] if error_cursor_values else ""
                except (TypeError, ValueError):
                    self._send(400, {
                        "success": False,
                        "error": "recent_errors must be an integer; use error_cursor for paging",
                        "terminal": True,
                        "retryable": False,
                    }); return
                flush_requested = str((query.get("flush") or ["0"])[0]).lower() in {"1", "true", "yes"}
                try:
                    report = services_module.APP.telemetry.report(
                        days, recent_errors=recent_errors, error_cursor=error_cursor,
                        scope=scope, _flush=flush_requested,
                    )
                except ValueError as exc:
                    self._send(400, {
                        "success": False, "error": str(exc), "terminal": True, "retryable": False,
                    }); return
                diagnostics_enabled = services_module.detailed_diagnostics_enabled(
                    getattr(services_module.APP, "config", {}),
                    store=getattr(services_module.APP, "debug_traces", None),
                )
                report = services_module.project_aggregate_response(
                    report, enabled=diagnostics_enabled,
                )
                self._send(200, {"success": True, "report": report}); return
            if path == "/api/telemetry/timeline":
                limit = (query.get("limit") or [100])[0]
                before_id = (query.get("before_id") or [None])[0]
                event_type = (query.get("event_type") or [None])[0]
                search = (query.get("search") or [None])[0]
                try:
                    page = services_module.APP.telemetry.get_timeline_page(
                        limit, before_id=before_id, event_type=event_type, search=search
                    )
                except (TypeError, ValueError):
                    raise
                except Exception as exc:
                    logger = getattr(services_module.APP, "logger", None)
                    if logger is not None:
                        logger.warning("telemetry timeline page failed error_type=%s", type(exc).__name__)
                    self._send(503, {
                        "success": False,
                        "error": {"code": "telemetry_page_unavailable", "message": "telemetry timeline is temporarily unavailable"},
                        "status_code": 503,
                        "retryable": True,
                        "terminal": False,
                    }); return
                self._send(200, {"success": True, **page}); return
            if path == "/api/telemetry/endpoint-stats":
                req_root = (query.get("root") or [""])[0]
                if req_root in ("all", "__all__"):
                    req_root = ""
                store = getattr(services_module.APP, "endpoint_stats", None)
                if store is None:
                    self._send(200, {"success": True, "available": False, "projects": [], "items": []}); return
                inc_unused = (query.get("unused", ["1"])[0].lower() not in ("0", "false", "no"))
                if query.get("scope", [""])[0].lower() == "active":
                    inc_unused = False
                inc_buckets = (query.get("buckets", ["0"])[0].lower() in ("1", "true", "yes"))
                stats = store.get_stats(root=req_root, include_unused=inc_unused, include_buckets=inc_buckets)
                self._send(200, stats); return
            if path == "/api/audit/tail":
                try:
                    limit = int((query.get("limit") or [20])[0])
                except (TypeError, ValueError, OverflowError):
                    self._send(400, {
                        "success": False,
                        "error": "limit must be an integer",
                        "terminal": True,
                        "retryable": False,
                    }); return
                result = services_module.APP.telemetry.tail_page(limit)
                self._send(200 if result["success"] or result["state"] == "disabled" else 503, result); return
            if path == "/api/debug-traces":
                try:
                    trace_min_duration = int((query.get("min_duration_ms") or [0])[0])
                    trace_action = str((query.get("action") or [""])[0])
                    trace_request_id = str((query.get("request_id") or [""])[0]).strip()
                    trace_query = str((query.get("query") or [""])[0]).strip()
                    if (not 0 <= trace_min_duration <= 86_400_000 or len(trace_action) > 64
                            or len(trace_request_id) > 160 or "\x00" in trace_request_id
                            or len(trace_query) > 160 or "\x00" in trace_query):
                        raise ValueError("trace filter outside allowed bounds")
                except (TypeError, ValueError, OverflowError):
                    self._send(400, {"success": False, "error": "trace filters require min_duration_ms=0..86400000, action of at most 64 characters, and request_id/query of at most 160 characters", "terminal": True, "retryable": False}); return
                result = services_module.APP.debug_traces.list(
                    request_id=trace_request_id,
                    kind=str((query.get("kind") or [""])[0]),
                    state=str((query.get("state") or [""])[0]),
                    agent=str((query.get("agent") or [""])[0]),
                    model=str((query.get("model") or [""])[0]),
                    action=trace_action.strip(),
                    min_duration_ms=trace_min_duration,
                    query=trace_query,
                    limit=services_module._query_int(query, "limit", 50),
                    offset=services_module._query_int(query, "offset", 0),
                )
                for item in result.get("items", []):
                    self._reconcile_debug_trace(item)
                self._send(200 if result.get("success") else 503 if result.get("retryable") else 400, result); return
            trace_prefix = "/api/debug-traces/"
            metrics_suffix = "/metrics"
            export_suffix = "/export"
            if path.startswith(trace_prefix) and path.endswith(export_suffix):
                trace_id = path[len(trace_prefix):-len(export_suffix)]
                if not trace_id or "/" in trace_id:
                    self._send(404, {"success": False, "error": "trace not found"}); return
                result = services_module.APP.debug_traces.detail(
                    trace_id,
                    since_seq=services_module._query_int(query, "since_seq", 0),
                    limit=max(1, min(services_module._query_int(query, "limit", 100), 1000)),
                    max_bytes=max(1024, min(services_module._query_int(query, "max_bytes", services_module.DEBUG_TRACE_HTTP_MAX_BYTES), services_module.DEBUG_TRACE_HTTP_MAX_BYTES)),
                    full_payload=True,
                )
                status = 200
                if result.get("error") == "trace not found":
                    status = 404
                elif result.get("error_code") == "trace_detail_oversize":
                    status = 413
                elif result.get("success") is not True:
                    status = 503 if result.get("retryable") else 500
                if status == 200:
                    result = services_module.redact_trace_export(result)
                    result["redacted_export"] = True
                self._send(status, result); return
            if path.startswith(trace_prefix) and path.endswith(metrics_suffix):
                trace_id = path[len(trace_prefix):-len(metrics_suffix)]
                if not trace_id or "/" in trace_id:
                    self._send(404, {"success": False, "error": "trace not found"}); return
                try:
                    request_id = services_module.APP.debug_traces.request_id_for_trace(trace_id)
                    if request_id is None:
                        self._send(404, {"success": False, "error": "trace not found"}); return
                    metrics_provider = getattr(getattr(services_module.APP, "telemetry", None), "request_metrics", None)
                    if not callable(metrics_provider):
                        raise RuntimeError("trace telemetry unavailable")
                    metrics = metrics_provider(request_id)
                except Exception as exc:
                    logger = getattr(services_module.APP, "logger", None)
                    warning = getattr(logger, "warning", None)
                    if callable(warning):
                        warning("debug trace metrics unavailable error_type=%s", type(exc).__name__)
                    self._send(503, {
                        "success": False,
                        "error": "trace metrics are temporarily unavailable",
                        "retryable": True,
                        "terminal": False,
                    }); return
                self._send(200, {"success": True, "trace_id": trace_id, "metrics": metrics}); return
            if path.startswith("/api/debug-traces/"):
                trace_id = path.rsplit("/", 1)[-1]
                detail_args = {
                    "since_seq": services_module._query_int(query, "since_seq", 0),
                    "limit": services_module._query_int(query, "limit", 100),
                    "max_bytes": max(
                        1024,
                        min(
                            services_module._query_int(query, "max_bytes", services_module.DEBUG_TRACE_HTTP_MAX_BYTES),
                            services_module.DEBUG_TRACE_HTTP_MAX_BYTES,
                        ),
                    ),
                    "before_seq": services_module._query_int(query, "before_seq", 0),
                    "full_payload": str((query.get("full") or [""])[0]).strip().lower()
                    in {"1", "true", "yes", "on"},
                    "content_field": str((query.get("content_field") or [""])[0])[:64],
                    "content_offset": services_module._query_int(query, "content_offset", 0),
                }
                result = services_module.APP.debug_traces.detail(trace_id, **detail_args)
                if result.get("error") == "trace not found":
                    self._send(404, result); return
                if result.get("error_code") == "trace_detail_oversize":
                    self._send(413, result); return
                if result.get("success") and isinstance(result.get("session"), dict):
                    session = result["session"]
                    session_before = services_module._json_bytes(session)
                    session = self._reconcile_debug_trace(session)
                    if services_module._json_bytes(session) != session_before:
                        # Rebuild page after reconciliation so response_bytes still
                        # describes exact response, including refreshed session data.
                        result = services_module.APP.debug_traces.detail(trace_id, **detail_args)
                        if result.get("error_code") == "trace_detail_oversize":
                            self._send(413, result); return
                        if result.get("error") == "trace not found":
                            self._send(404, result); return
                        session = result.get("session", {})
                    result["terminal"] = session.get("state") in services_module.APP.debug_traces.TERMINAL_STATES
                self._send(200, result); return
            if path == "/api/rag/workspaces":
                self._handle_get_rag_workspaces(query_params); return
            if path == "/api/leases":
                root = (query.get("root") or [""])[0]
                if "preview" in query:
                    import sqlite3
                    from .leases import LEASE_PREVIEW_LIMIT

                    if (query.get("preview") != ["true"] or query.get("limit") != [str(LEASE_PREVIEW_LIMIT)]
                            or set(query) - {"root", "limit", "preview"}):
                        self._send(400, {"success": False, "error": "Invalid physical lease preview request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        if not root or services_module.authorized_repository_root(services_module.APP.config, root) != root:
                            raise ValueError("Physical lease preview root changed")
                        preview = services_module.APP.leases.preview_physical(root, limit=LEASE_PREVIEW_LIMIT)
                        if (preview.get("root") != root or
                                services_module.authorized_repository_root(services_module.APP.config, root) != root):
                            raise ValueError("Physical lease preview root changed")
                    except (OSError, sqlite3.Error, ValueError, RuntimeError):
                        self._send(503, {"success": False, "error": "Physical lease preview unavailable",
                                         "retryable": True}); return
                    self._send(200, preview); return
                coordination_id = services_module._lease_coordination_id(root)
                self._send(200, {"success": True, "leases": services_module.APP.leases.list(root, coordination_id=coordination_id), "waits": services_module.APP.leases.waits(root, coordination_id=coordination_id)}); return
            if path == "/api/cross_project_graph":
                roots = [str(root) for root in query.get("roots", []) if root]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.cross_project_graph(roots))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path in {"/api/repo/dead_code"}:
                root = (query.get("root") or ["."])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.dead_code(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/symbol_callgraph":
                root = (query.get("root") or ["."])[0]
                sym = (query.get("symbol") or [None])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.symbol_callgraph(root, sym))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/hardware/gpu":
                from .gpu_monitor import get_gpu_telemetry
                self._send(200, get_gpu_telemetry())
                return
            if path == "/api/hardware/system":
                from .gpu_monitor import get_system_telemetry
                self._send(200, get_system_telemetry())
                return
            if path == "/api/audit_dependencies":
                root = (query.get("root") or ["."])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.audit_dependencies(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/refactor_impact":
                root = (query.get("root") or ["."])[0]
                file_param = (query.get("file") or [""])[0]
                symbol_param = (query.get("symbol") or [None])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.refactor_impact(root, file_param, symbol_param))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/test_matrix":
                root = (query.get("root") or ["."])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.test_matrix(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path in {"/api/repo/affected_tests"}:
                root = (query.get("root") or ["."])[0]
                paths = query.get("paths") or None
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.affected_tests(root, changed_paths=paths))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path in {"/api/repo/topology"}:
                root = (query.get("root") or ["."])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.repo_topology(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/db/query":
                db_name = (query.get("db") or ["agent_state"])[0]
                sql_q = (query.get("query") or ["SELECT name FROM sqlite_master WHERE type='table'"])[0]
                self._send(200, self._handle_db_query(db_name, sql_q))
                return
            if self._handle_admin_get(path, query):
                return
            if path == "/api/code/ast_outline":
                root = (query.get("root") or ["."])[0]
                path_param = (query.get("path") or [""])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.ast_outline(root, path_param))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path in {"/api/project/config"}:
                canonical = (query.get("root") or [None])[0]
                if not canonical:
                    self._send(400, {"success": False, "error": "root is required for project configuration", "terminal": True, "retryable": False})
                    return
                if "metadata_preview" in query:
                    from .project_config import ProjectConfigError, project_config_metadata_preview

                    if (query.get("metadata_preview") != ["true"] or query.get("root") != [canonical]
                            or set(query) - {"root", "metadata_preview"}):
                        self._send(400, {"success": False, "error": "Invalid project configuration metadata request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        if services_module.authorized_repository_root(services_module.APP.config, canonical) != canonical:
                            raise ProjectConfigError("root_identity_changed")
                        preview = project_config_metadata_preview(canonical)
                        if (preview.get("root") != canonical or
                                services_module.authorized_repository_root(services_module.APP.config, canonical) != canonical):
                            raise ProjectConfigError("root_identity_changed")
                    except (OSError, RuntimeError, ValueError, ProjectConfigError):
                        self._send(503, {"success": False, "error": "Project configuration metadata unavailable",
                                         "retryable": True}); return
                    self._send(200, preview); return
                from .project_config import project_config_file_revision, resolve_project_config
                try:
                    resolution = resolve_project_config(canonical)
                    settings = resolution.settings
                    config_file = services_module.Path(canonical) / ".local-ai.toml"
                    config_revision = project_config_file_revision(canonical)
                    sources = list(getattr(resolution, "active_sources", getattr(resolution, "sources", ())))
                    self._send(200, {
                        "success": True,
                        "root": canonical,
                        "config_file": str(config_file),
                        "config_exists": config_file.is_file(),
                        "config_revision": config_revision,
                        "sources": sources,
                        "settings": {
                            "exclude_paths": list(settings.exclude_paths),
                            "force_include_paths": list(settings.force_include_paths),
                            "path_overrides": dict(settings.path_overrides),
                            "custom_extensions": list(settings.text_extensions),
                            "binary_extensions": list(settings.binary_extensions),
                            "skip_phases": list(settings.skip_phases),
                            "commands": {k: (list(v.argv) if hasattr(v, "argv") else str(v)) for k, v in settings.commands.items()},
                            "max_file_size_bytes": settings.max_file_size_bytes,
                            "entry_points": list(settings.entry_points),
                            "pinned_context": list(settings.pinned_context),
                            "model_profile": getattr(settings, "model_profile", None),
                            "system_prompt_prefix": getattr(settings, "system_prompt_prefix", None),
                        }
                    })
                except Exception as exc:
                    self._send(500, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
                return
            if path == "/api/code/symbol":
                root = (query.get("root") or ["."])[0]
                sym = (query.get("symbol") or [""])[0]
                self._send(200, services_module.APP.services.code_inspect_symbol(root, sym))
                return
            if path == "/api/code/find_symbol":
                root = (query.get("root") or ["."])[0]
                pat = (query.get("pattern") or [""])[0]
                depth = int((query.get("depth") or [0])[0])
                include_body = services_module._parse_include_body((query.get("include_body") or [None])[0], query=True)
                if include_body is None:
                    self._send(400, {"success": False, "error": "include_body must be a boolean"})
                    return
                rel_path = (query.get("path") or [None])[0]
                self._send(200, services_module.APP.services.code_find_symbol(root, pat, depth=depth, include_body=include_body, relative_path=rel_path))
                return
            if path == "/api/code/find_implementations":
                root = (query.get("root") or ["."])[0]
                sym = (query.get("symbol") or [""])[0]
                rel_path = (query.get("path") or [None])[0]
                self._send(200, services_module.APP.services.code_find_implementations(root, sym, path=rel_path))
                return
            if path == "/api/code/find_referencing_symbols":
                root = (query.get("root") or ["."])[0]
                sym = (query.get("symbol") or [""])[0]
                rel_path = (query.get("path") or [None])[0]
                limits = query.get("limit", ["100"])
                offsets = query.get("offset", ["0"])
                try:
                    if len(limits) != 1 or len(offsets) != 1:
                        raise ValueError
                    limit, offset = int(limits[0]), int(offsets[0])
                    bounds_error = services_module.pagination_bounds_error(limit, offset)
                except ValueError:
                    bounds_error = "limit and offset must each be a single integer"
                if bounds_error:
                    self._send(400, {"success": False, "status_code": 400, "terminal": True,
                                     "retryable": False, "error": bounds_error})
                    return
                self._send(200, services_module.APP.services.code_find_referencing_symbols(
                    root, sym, path=rel_path, limit=limit, offset=offset,
                ))
                return
            if path == "/api/code/symbols_overview":
                root = (query.get("root") or ["."])[0]
                fpath = (query.get("path") or [""])[0]
                depth = int((query.get("depth") or [1])[0])
                self._send(200, services_module.APP.services.code_symbols_overview(root, fpath, depth=depth))
                return
            if path == "/api/code/diagnostics":
                root = (query.get("root") or ["."])[0]
                fpath = (query.get("path") or [""])[0]
                self._send(200, services_module.APP.services.code_diagnostics(root, fpath))
                return
            if path == "/api/resolve_imports":
                root = (query.get("root") or ["."])[0]
                lang = (query.get("language") or ["auto"])[0]
                symbols = [s for s in query.get("symbols", []) if s]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.services.resolve_imports(root, symbols, lang))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path in {"/api/coord/worktrees"}:
                root = (query.get("root") or ["."])[0]
                self._send(200, services_module.APP.services.list_worktrees(root))
                return

            if path == "/api/git/status":
                root = (query.get("root") or ["."])[0]
                if services_module.APP.deterministic is not None:
                    self._send(200, services_module.APP.deterministic.git_status(root))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/repo/knowledge/metadata-preview":
                from .registered_knowledge_metadata import preview_knowledge_metadata
                from .repo_plan.schema_validation import RepoPlanConflictError
                root = (query.get("root") or [""])[0]
                if not root or query.get("root") != [root] or set(query) != {"root"}:
                    self._send(400, {"success": False, "error": "Invalid declaration metadata request",
                                     "terminal": True, "retryable": False}); return
                try:
                    if services_module.authorized_repository_root(services_module.APP.config, root) != root:
                        raise ValueError("Declaration metadata repository scope changed")
                    result = preview_knowledge_metadata(root)
                    if (result.get("root") != root or
                            services_module.authorized_repository_root(services_module.APP.config, root) != root):
                        raise ValueError("Declaration metadata repository scope changed")
                except (OSError, RuntimeError, TypeError, ValueError, RepoPlanValidationError, RepoPlanConflictError):
                    self._send(503, {"success": False, "error": "Declaration metadata unavailable",
                                     "retryable": True}); return
                self._send(200, result); return
            if path in {"/api/repo/state"}:
                root = (query.get("root") or ["."])[0]
                tracker = getattr(services_module.APP, "repo_state", None) or (getattr(services_module.APP.services, "repo_state", None) if getattr(services_module.APP, "services", None) else None)
                if "cached_git_metadata" in query:
                    if (query.get("cached_git_metadata") != ["true"] or query.get("root") != [root]
                            or set(query) - {"root", "cached_git_metadata"}):
                        self._send(400, {"success": False, "error": "Invalid cached Git metadata request",
                                         "terminal": True, "retryable": False}); return
                    try:
                        if tracker is None or services_module.authorized_repository_root(services_module.APP.config, root) != root:
                            raise ValueError("Cached Git scope unavailable")
                        metadata = tracker.last_git_observation(root)
                        if (metadata.get("root") != root or
                                services_module.authorized_repository_root(services_module.APP.config, root) != root):
                            raise ValueError("Cached Git scope changed")
                    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
                        self._send(503, {"success": False, "error": "Cached Git metadata unavailable",
                                         "retryable": True}); return
                    self._send(200, metadata); return
                if tracker is not None:
                    try:
                        self._send(200, tracker.fingerprint(root))
                    except Exception:
                        self._send(200, {
                            "success": False,
                            "error": "repo state unavailable",
                            "error_code": "repo_state_unavailable",
                        })
                else:
                    self._send(200, {"success": False, "error": "repo_state tracker unavailable"})
                return
            if path == "/api/git/diff":
                root = (query.get("root") or ["."])[0]
                p = (query.get("path") or [None])[0]
                staged = (query.get("staged") or ["false"])[0].lower() in {"1", "true", "yes"}
                if services_module.APP.deterministic is not None:
                    revisions = {key: query[key][0] for key in ("rev1", "rev2") if key in query}
                    max_lines = int((query.get("max_lines") or [1000])[0])
                    base_val = (query.get("base") or ["HEAD"])[0]
                    if not revisions and base_val != "HEAD":
                        revisions = {"rev1": base_val, "rev2": "HEAD"}
                    self._send(200, services_module.APP.services.git_diff(root, path=p, staged=staged, max_lines=max_lines, **revisions))
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/git/history_search":
                from .git_history_search import _git_history_pathspec, _git_history_timestamp

                root = (query.get("root") or ["."])[0]
                q = (query.get("query") or [""])[0]
                raw_max_c = (query.get("max_commits") or ["20"])[0]
                if not isinstance(raw_max_c, str) or not raw_max_c.isascii() or not raw_max_c.isdigit():
                    self._send(400, {"success": False, "error": "max_commits must be an integer from 1 to 100", "terminal": True, "retryable": False}); return
                max_c = int(raw_max_c)
                if not 1 <= max_c <= 100:
                    self._send(400, {"success": False, "error": "max_commits must be an integer from 1 to 100", "terminal": True, "retryable": False}); return
                filters = {
                    name: (query.get(name) or [None])[0]
                    for name in ("author", "since", "until", "path")
                }
                if (
                    not isinstance(q, str)
                    or len(q) > 512
                    or any(ord(char) < 32 or ord(char) == 127 for char in q)
                ):
                    self._send(400, {"success": False, "error": "query must be a bounded literal string", "terminal": True, "retryable": False}); return
                for name, value in filters.items():
                    maximum = 256 if name == "author" else 64 if name in {"since", "until"} else 4096
                    if value is not None and (
                        not isinstance(value, str)
                        or len(value) > maximum
                        or any(ord(char) < 32 or ord(char) == 127 for char in value)
                    ):
                        self._send(400, {"success": False, "error": f"{name} must be a bounded string", "terminal": True, "retryable": False}); return
                try:
                    since_epoch, _since = _git_history_timestamp(filters["since"], "since", upper_bound=False)
                    until_epoch, _until = _git_history_timestamp(filters["until"], "until", upper_bound=True)
                    _git_history_pathspec(root, filters["path"])
                except (OSError, RuntimeError, TypeError, ValueError, OverflowError) as exc:
                    self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
                if since_epoch is not None and until_epoch is not None and since_epoch > until_epoch:
                    self._send(400, {"success": False, "error": "since must be earlier than or equal to until", "terminal": True, "retryable": False}); return
                if services_module.APP.deterministic is not None:
                    result = services_module.APP.services.git_history_search(
                        root,
                        q,
                        max_commits=max_c,
                        author=filters["author"],
                        since=filters["since"],
                        until=filters["until"],
                        path=filters["path"],
                    )
                    result_status = result.get("status_code") if isinstance(result, dict) else None
                    status = (
                        result_status
                        if isinstance(result_status, int) and not isinstance(result_status, bool)
                        and 400 <= result_status <= 599
                        else 200
                    )
                    self._send(status, result)
                else:
                    self._send(200, {"success": False, "error": "deterministic engine disabled"})
                return
            if path == "/api/models":
                runtime = services_module.APP.runtime
                self._send(200, _model_list_response(runtime)); return
            if path == "/api/tags":
                from .http_ollama_compat import tags_response
                response = tags_response(services_module.APP.runtime)
                self._send(200 if response.get("complete") is True else 503, response); return
            if path == "/api/ps":
                from .http_ollama_compat import ps_response
                status, response = ps_response(services_module.APP.runtime)
                self._send(status, response); return
            self._send(404, {"error": "not found"})
        except (ValueError, TypeError, services_module.RequestBodyError) as exc:
            self._send(400, {"success": False, "error": str(exc), "status_code": 400, "terminal": True, "retryable": False})
        except KeyError as exc:
            self._send(404, {"success": False, "error": str(exc), "status_code": 404, "terminal": True, "retryable": False})
        except Exception as exc:
            if services_module._is_client_disconnect(exc):
                self._finish_debug_trace(499, {"success": False, "terminal": True}, error="client disconnected")
                self._close_trace_context()
                return
            if services_module.is_busy_error(exc):
                self._send_database_locked()
                return
            try:
                logger = getattr(services_module.APP, "logger", None)
                if logger is not None:
                    services_module._log_http_failure(
                        logger, "GET", path, exc,
                        request_id=str(getattr(self, "_trace_request_id", "")),
                    )
                self._send(500, {
                    "success": False,
                    "error": "internal server error",
                    "error_code": "internal_error",
                    "terminal": True,
                    "retryable": False,
                })
            except Exception:
                pass
    def _handle_desktop_updates(self, *, mutate: bool = False) -> None:
        marker = self.headers.get("X-LocalAI-Client", "")
        desktop = marker == "desktop" and not self.headers.get("Origin") and not any(
            self.headers.get(name) for name in ("Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest")
        )
        if not services_module._is_loopback_peer(self) or not desktop:
            self._send(403, {"success": False, "error": "Update controls require the local desktop."})
            return
        self._handle_update_controller(getattr(services_module.APP, "desktop_updates", None), mutate=mutate)

    def _handle_managed_updates(self, *, mutate: bool = False) -> None:
        if (not services_module._is_loopback_peer(self)
                or getattr(self, "_authorization_actor", "") != "local"):
            self._send(403, {"success": False, "error": "Managed updates require canonical local authorization."})
            return
        self._handle_update_controller(getattr(services_module.APP, "release_updates", None), mutate=mutate)

    def _handle_update_controller(self, controller, *, mutate: bool) -> None:
        if controller is None:
            self._send(503, {"success": False, "error": "Update controls are unavailable."})
            return
        if not mutate:
            self._send(200, controller.status())
            return
        try:
            payload = self._read_json()
        except services_module.RequestBodyError as exc:
            self._send(exc.status, {"success": False, "error": str(exc)})
            return
        if payload == {"action": "check"}:
            self._send(200, controller.status(refresh=True))
            return
        if set(payload) != {"action", "version", "revision", "confirm_restart"} or (
            payload.get("action") != "install" or payload.get("confirm_restart") is not True
        ):
            self._send(400, {"success": False, "error": "Review the release and confirm a Hub restart."})
            return
        try:
            result = controller.install(payload["version"], payload["revision"])
        except ValueError as exc:
            self._send(409, {"success": False, "error": str(exc)})
        except (OSError, RuntimeError) as exc:
            self._send(503, {"success": False, "error": str(exc)})
        else:
            self._send(202, result)
