from __future__ import annotations

import math
import re
from typing import Any

from .agent_task_models import ConcurrentTaskUpdateError, TaskRepositorySnapshotUnavailableError


def _bind_expected_revision(self: Any, payload: dict[str, Any], task: Any) -> bool:
    """Expand only an exact immutable binding readback, before any mutation."""
    if "expected_binding_revision" not in payload:
        return True
    from .agent_task_binding import validate_task_binding_revision
    from .agent_task_models import _task_scope_root

    action = payload.get("action")
    if action not in {"checkpoint", "resume", "complete", "transition"} or (
        action == "transition" and payload.get("status") != "cancelled"
    ):
        self._send(400, {"success": False, "error": "expected_binding_revision is supported only for checkpoint, resume, complete, and cancellation",
                         "terminal": True, "retryable": False, "mutation_applied": False})
        return False
    try:
        expected = payload["expected_binding_revision"]
        if expected is None:
            raise ValueError("expected_binding_revision must be a lowercase SHA-256 binding digest")
        validate_task_binding_revision(task, expected)
        if task.context.session_id:
            binding = {
                "expected_binding": {"goal": task.contract.goal, "session_id": task.context.session_id},
                "expected_root": _task_scope_root(task),
                "expected_criteria": list(task.contract.acceptance_criteria),
            }
            if any(key in payload and payload[key] != value for key, value in binding.items()):
                raise ConcurrentTaskUpdateError("explicit task binding does not match expected_binding_revision")
            payload.update(binding)
    except ConcurrentTaskUpdateError as exc:
        self._send(409, {"success": False, "error_code": "task_binding_revision_mismatch", "error": str(exc),
                         "terminal": True, "retryable": False, "mutation_applied": False})
        return False
    except (TypeError, ValueError) as exc:
        self._send(400, {"success": False, "error": str(exc), "terminal": True,
                         "retryable": False, "mutation_applied": False})
        return False
    return True


def _task_with_binding_revision(task: Any) -> dict[str, Any]:
    from .agent_task_binding import task_binding_revision

    return {**task.to_dict(), "binding_revision": task_binding_revision(task)}

def _session_bound_fields_missing(
    task: Any,
    payload: dict[str, Any],
    idempotency_key: str,
    *,
    checkpoint: bool = False,
) -> bool:
    context = getattr(task, "context", None)
    if not getattr(context, "session_id", ""):
        return False
    required = ("expected_binding", "expected_root", "expected_criteria")
    if checkpoint:
        required += ("expected_revision",)
    return not idempotency_key or any(
        key not in payload or payload[key] is None or payload[key] == "" or payload[key] == []
        for key in required
    )



def _task_conflict_body(exc: ConcurrentTaskUpdateError) -> dict[str, Any]:
    message = str(exc)
    code = "task_binding_conflict" if any(word in message for word in ("binding", "root", "owner")) else "task_revision_conflict"
    return {"success": False, "error": message, "error_code": code, "terminal": True, "retryable": False}


def _preflight_task_claim_response(
    self: Any, payload: dict[str, Any], task: Any, *, attempt_fence: dict[str, Any] | None = None,
) -> bool:
    """Reject an undeliverable claim before ownership or its fencing epoch changes."""
    budget = payload.get("response_budget_tokens")
    if budget is None:
        return True
    if type(budget) is not int or budget < 128:
        self._send(400, {
            "success": False, "error": "response_budget_tokens must be an integer of at least 128",
            "terminal": True, "retryable": False, "mutation_applied": False, "operation_not_started": True,
        })
        return False
    from .task_memory_wire import task_minimal_wire_tokens

    prospective = {
        "success": True,
        "task": {"task_id": task.task_id, "status": getattr(task.status, "value", task.status),
                 "binding_revision": "f" * 64},
        # HTTP attaches a printable correlation identifier of at most 128 bytes.
        "request_id": "\\" * 128,
    }
    if attempt_fence is not None:
        prospective["attempt_fence"] = attempt_fence
    required = task_minimal_wire_tokens(prospective, budget)
    if required <= budget:
        return True
    self._send(413, {
        "success": False, "error": "task_claim_response_budget_too_small",
        "terminal": True, "retryable": False, "mutation_applied": False, "operation_not_started": True,
        "next_action": "request_larger_response_budget",
        "response_budget": {
            "requested_tokens": budget, "required_tokens": required, "unit": "estimated_tokens",
        },
    })
    return False


def _reaper_validation_error(payload: dict[str, Any]) -> str | None:
    task_id = payload.get("task_id")
    if (
        not isinstance(task_id, str)
        or not task_id
        or task_id != task_id.strip()
        or type(payload.get("auto_recover", False)) is not bool
    ):
        return "reap_expired requires a nonempty canonical task_id and boolean auto_recover"
    return None


def _handle_agent_state_tasks_with_fence(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module

    if not getattr(services_module.APP, "agent_tasks", None) or not services_module.APP.agent_tasks.state_store.enabled:
        return _handle_agent_state_tasks_impl(self, payload)
    action = payload.get("action", "")
    if action not in {
        "transition", "claim", "adopt", "complete", "fail", "checkpoint", "reap_expired",
        "rollback", "resume", "heartbeat", "cleanup_worktree",
    }:
        return _handle_agent_state_tasks_impl(self, payload)

    if action == "reap_expired" and (error := _reaper_validation_error(payload)):
        self._send(400, {"success": False, "error": error, "terminal": True, "retryable": False})
        return

    task_id = str(payload.get("task_id", "")).strip()
    root = str(payload.get("root", ""))
    task = self._request_task(task_id, root) if task_id else None
    if task is None:
        return
    if not _bind_expected_revision(self, payload, task):
        return
    bound_session = getattr(getattr(task, "context", None), "session_id", "")
    session_id = payload.get("session_id")
    if action == "complete" and isinstance(payload.get("expected_binding"), dict):
        session_id = payload["expected_binding"].get("session_id")
    if not bound_session and session_id is None:
        if action in {"claim", "adopt"} and not _preflight_task_claim_response(self, payload, task):
            return
        return _handle_agent_state_tasks_impl(self, payload)
    if not isinstance(session_id, str) or not session_id or bound_session != session_id:
        self._send(409, {
            "success": False, "error_code": "task_session_binding_mismatch",
            "error": "task is not bound to the supplied session",
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return

    from .work_fencing import (
        FencingLeaseStore, LeaseLostError, LeaseUnavailableError, canonical_resource,
    )

    store = getattr(services_module.APP.agent_tasks, "fencing_store", None)
    if not isinstance(store, FencingLeaseStore):
        self._send(503, {
            "success": False, "error_code": "task_fence_unavailable",
            "error": "task/session fencing is unavailable",
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return
    actor = self._agent() or "agent"
    if action in {"claim", "adopt"}:
        client_instance_id = payload.get("client_instance_id")
        if not isinstance(client_instance_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", client_instance_id):
            self._send(400, {
                "success": False, "error_code": "task_fence_client_identity_required",
                "error": "claim requires a bounded client_instance_id",
                "terminal": True, "retryable": False, "mutation_applied": False,
            }); return
        prospective_fence = {
            "resource": canonical_resource(services_module.APP.agent_state.db_path),
            "work_id": task_id, "attempt_id": "f" * 32,
            "owner_id": f"{actor}:{client_instance_id}",
            # SQLite fencing counters are signed 64-bit integers; expiry is a
            # finite double. Reserve their longest encodings before allocation.
            "fencing_token": 2**63 - 1, "expires_at": -1.7976931348623157e308,
            "scope_id": f"project:{session_id}",
        }
        if not _preflight_task_claim_response(self, payload, task, attempt_fence=prospective_fence):
            return
        attempt = None
        try:
            attempt = store.claim_attempt(
                services_module.APP.agent_state.db_path,
                task_id,
                f"{actor}:{client_instance_id}",
                ttl_seconds=300,
                coordination_id=session_id,
            )
            with store.attempt_guard(attempt):
                claimed = services_module.APP.agent_tasks.claim(
                    task_id, str(payload.get("owner") or actor), actor=actor,
                    **({"same_owner_only": True} if payload.get("same_owner_only") is True else {}),
                )
        except PermissionError as exc:
            if attempt is not None:
                store.release_attempt(attempt)
            self._send(409, {
                "success": False, "error_code": "task_owner_mismatch", "error": str(exc),
                "terminal": True, "retryable": False, "mutation_applied": False,
            }); return
        except LeaseUnavailableError as exc:
            self._send(409, {
                "success": False, "error_code": "task_attempt_already_active",
                "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False,
            }); return
        except (KeyError, ValueError) as exc:
            if attempt is not None:
                store.release_attempt(attempt)
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except LeaseLostError as exc:
            if attempt is not None:
                store.release_attempt(attempt)
            self._send(409, {
                "success": False, "error_code": "task_fence_lost", "error": str(exc),
                "terminal": True, "retryable": False, "mutation_applied": False,
            }); return
        self._send(200, {
            "success": True, "task": _task_with_binding_revision(claimed),
            "attempt_fence": _attempt_fence_payload(attempt),
        }); return

    _run_fenced_task_operation(
        self, payload, task_id=task_id, session_id=session_id, store=store, actor=actor,
        operation=lambda: _handle_agent_state_tasks_impl(self, payload),
    )


def handle_agent_state_tasks(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module

    if "same_owner_only" in payload and (payload.get("action") != "claim" or type(payload["same_owner_only"]) is not bool):
        self._send(400, {
            "success": False, "error": "same_owner_only must be a boolean on claim",
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return

    try:
        return _handle_agent_state_tasks_with_fence(self, payload)
    except services_module.TaskPlanCheckpointSyncError as exc:
        self._send(500, {
            "success": False,
            "error_code": "task_plan_checkpoint_sync_failed",
            "error": str(exc),
            "task_id": exc.task_id,
            "terminal": True,
            "retryable": False,
            "mutation_applied": True,
            "plan_sync_pending": True,
            "reconciliation_required": True,
            **({"attempt_fence": exc.attempt_fence}
               if isinstance(getattr(exc, "attempt_fence", None), dict) else {}),
        })


def _run_fenced_task_operation(
    self: Any,
    payload: dict[str, Any],
    *,
    task_id: str,
    session_id: str,
    operation: Any,
    store: Any = None,
    actor: str | None = None,
) -> tuple[bool, Any]:
    from . import http_server as services_module
    from .work_fencing import FencingLeaseStore, LeaseLostError, canonical_resource

    store = store or getattr(services_module.APP.agent_tasks, "fencing_store", None)
    if not isinstance(store, FencingLeaseStore):
        self._send(503, {
            "success": False, "error_code": "task_fence_unavailable",
            "error": "task/session fencing is unavailable",
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return False, None
    actor = actor or self._agent() or "agent"
    attempt = _parse_task_attempt_fence(
        payload.get("attempt_fence"),
        task_id=task_id,
        session_id=session_id,
        actor=actor,
        resource=canonical_resource(services_module.APP.agent_state.db_path),
    )
    if attempt is None:
        self._send(409, {
            "success": False, "error_code": "task_fence_required",
            "error": "session-bound task mutation requires its active fencing token",
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return False, None
    try:
        renewed = store.renew_attempt(attempt, ttl_seconds=300)
        attempt_fence = _attempt_fence_payload(renewed)
        original_send = self._send
        had_instance_send = "_send" in getattr(self, "__dict__", {})
        instance_send = self.__dict__.get("_send") if had_instance_send else None

        def send_with_renewed_fence(status: int, data: Any, *args: Any, **kwargs: Any) -> None:
            if isinstance(status, int) and not isinstance(status, bool) and isinstance(data, dict):
                data = {**data, "attempt_fence": attempt_fence}
            original_send(status, data, *args, **kwargs)

        self._send = send_with_renewed_fence
        try:
            with store.attempt_guard(renewed):
                result = operation()
        except services_module.TaskPlanCheckpointSyncError as exc:
            exc.attempt_fence = attempt_fence
            raise
        finally:
            if had_instance_send:
                self._send = instance_send
            else:
                del self._send
        if isinstance(result, dict):
            result = {**result, "attempt_fence": attempt_fence}
        return True, result
    except LeaseLostError as exc:
        self._send(409, {
            "success": False, "error_code": "task_fence_lost", "error": str(exc),
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return False, None


def _attempt_fence_payload(attempt: Any) -> dict[str, Any]:
    return {
        "resource": attempt.resource,
        "work_id": attempt.work_id,
        "attempt_id": attempt.attempt_id,
        "owner_id": attempt.owner_id,
        "fencing_token": attempt.fencing_token,
        "expires_at": attempt.expires_at,
        "scope_id": attempt.scope_id,
    }


def _parse_task_attempt_fence(
    value: Any,
    *,
    task_id: str,
    session_id: str,
    actor: str,
    resource: str,
) -> Any | None:
    from .work_fencing import WorkAttemptFence

    if type(value) is not dict or set(value) != {
        "resource", "work_id", "attempt_id", "owner_id", "fencing_token", "expires_at", "scope_id",
    }:
        return None
    if (
        value.get("resource") != resource
        or value.get("work_id") != task_id
        or not isinstance(value.get("attempt_id"), str)
        or not re.fullmatch(r"[0-9a-f]{32}", value["attempt_id"])
        or not isinstance(value.get("owner_id"), str)
        or not value["owner_id"].startswith(f"{actor}:")
        or type(value.get("fencing_token")) is not int
        or value["fencing_token"] < 1
        or isinstance(value.get("expires_at"), bool)
        or not isinstance(value.get("expires_at"), (int, float))
        or not math.isfinite(float(value["expires_at"]))
        or value.get("scope_id") != f"project:{session_id}"
    ):
        return None
    return WorkAttemptFence(
        resource=value["resource"], work_id=value["work_id"],
        attempt_id=value["attempt_id"], owner_id=value["owner_id"],
        fencing_token=value["fencing_token"], expires_at=float(value["expires_at"]),
        scope_id=value["scope_id"],
    )


def _handle_agent_state_tasks_impl(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    if not getattr(services_module.APP, "agent_tasks", None) or not services_module.APP.agent_tasks.state_store.enabled:
        self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
    action = payload.get("action", "")
    idempotency_key = str(payload.get("idempotency_key", "")).strip()
    actor = self._agent() or "agent"
    if action not in services_module._AGENT_TASK_ACTIONS:
        self._send(400, {
            "success": False,
            "error": f"unknown task action '{action}'",
            "terminal": True,
            "retryable": False,
        }); return
    response_budget = payload.get("response_budget_tokens")
    if type(response_budget) is int and response_budget > 0:
        if response_budget < 128:
            self._send(400, {"success": False, "error": "response_budget_tokens must be at least 128",
                             "terminal": True, "retryable": False}); return
        payload["response_budget_tokens"] = response_budget
    if "handoff_resume" in payload and action != "create":
        self._send(400, {"success": False, "error": "handoff_resume is only supported for task creation",
                         "terminal": True, "retryable": False}); return
    if action == "budget_increase":
        self._task_budget_increase(payload)
        return
    if action == "repair_session":
        self._task_repair_session(payload)
        return
    if action in {"projection_restore_preview", "projection_restore"}:
        root = str(payload.get("root", ""))
        task_id = str(payload.get("task_id", "")).strip()
        if not root or not task_id:
            self._send(400, {"success": False, "error": "root and task_id are required", "terminal": True, "retryable": False}); return
        if action == "projection_restore_preview":
            result = services_module.APP.agent_tasks.preview_task_projection_restore(task_id, root)
            self._send(200 if result.get("success") else 400, result); return
        result = services_module.APP.agent_tasks.restore_task_projection(
            task_id, root, str(payload.get("event_digest", ""))
        )
        self._send(200 if result.get("success") else 409, result); return
    if action == "projection_restore_batch_preview":
        root = str(payload.get("root", ""))
        if not root:
            self._send(400, {"success": False, "error": "root is required", "terminal": True, "retryable": False}); return
        result = services_module.APP.agent_tasks.preview_missing_task_projection_recovery(
            root, limit=payload.get("limit", 100), offset=payload.get("offset", 0)
        )
        self._send(200 if result.get("success") else 400, result); return
    if action == "projection_restore_batch":
        root = str(payload.get("root", ""))
        if not root:
            self._send(400, {"success": False, "error": "root is required", "terminal": True, "retryable": False}); return
        result = services_module.APP.agent_tasks.restore_task_projections(root, payload.get("entries"))
        self._send(200 if result.get("success") else 409, result); return
    scoped_task_actions = {
        "curate_dataset",
        "ask", "answer",
        "projection_restore_preview", "projection_restore", "projection_restore_batch_preview",
        "projection_restore_batch",
    }
    repo_root = str(getattr(self, "_authorization_root", "") or "")
    if action in scoped_task_actions and not repo_root:
        self._send(403, {"success": False, "error": "task root scope is required", "terminal": True, "retryable": False}); return
    if action == "curate_dataset":
        laya_operation = payload.get("laya_operation")
        if laya_operation is not None:
            if type(laya_operation) is not dict:
                self._send(400, {"success": False, "error": "laya_operation must be an object", "terminal": True, "retryable": False}); return
            operator_annotation = laya_operation.get("action") == "annotate_language"
            if operator_annotation and (
                getattr(self, "_authorization_actor", None) != "local"
                or not services_module._is_loopback_client_address(getattr(self, "client_address", None))
            ):
                self._send(403, {"success": False, "error_code": "loopback_operator_required",
                                 "terminal": True, "retryable": False})
                return
            try:
                if laya_operation.get("action") in {
                    "evaluate_context_source", "evaluate_decision", "runtime_status",
                }:
                    self._send(400, {
                        "success": False,
                        "error": "request-scoped Laya inference uses POST /api/laya/decision",
                        "terminal": True,
                        "retryable": False,
                    }); return
                result = services_module.APP.laya_candidates.handle(
                    laya_operation,
                    root=repo_root,
                    task_store=services_module.APP.agent_tasks,
                    evidence_store=services_module.APP.evidence,
                    **({"local_operator": True} if operator_annotation else {}),
                )
                self._send(200, result); return
            except RuntimeError as exc:
                self._send(503, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
            except Exception as exc:
                self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        if "include_laya_candidates" in payload or "candidate_file_path" in payload:
            self._send(400, {"success": False, "error": "repo-root Laya JSONL import is retired; use laya_operation", "terminal": True, "retryable": False}); return
        task_id = str(payload.get("task_id", "")).strip() or None
        output_path = str(payload.get("output_path", payload.get("path", "training_dataset.jsonl")))
        min_receipts = int(payload.get("min_receipts", 1))
        dataset_format = str(payload.get("format", "jsonl"))
        include_laya_candidates = payload.get("include_laya_candidates", False)
        if type(include_laya_candidates) is not bool:
            self._send(400, {"success": False, "error": "include_laya_candidates must be a boolean", "terminal": True, "retryable": False}); return
        candidate_file_path = payload.get("candidate_file_path")
        if candidate_file_path is not None and not isinstance(candidate_file_path, str):
            self._send(400, {"success": False, "error": "candidate_file_path must be a string", "terminal": True, "retryable": False}); return
        if candidate_file_path is not None and not include_laya_candidates:
            self._send(400, {"success": False, "error": "candidate_file_path requires explicit opt-in", "terminal": True, "retryable": False}); return
        candidate_options = (
            {"include_laya_candidates": True, "candidate_file_path": candidate_file_path}
            if include_laya_candidates else {}
        )
        try:
            result = services_module.APP.agent_tasks.curate_training_dataset(
                output_path,
                min_receipts=min_receipts,
                format=dataset_format,
                repo_root=repo_root,
                task_id=task_id,
                **candidate_options,
            )
            self._send(200, result); return
        except Exception as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    request_root = str(payload.get("root", ""))
    if action in {"ask", "answer"}:
        try:
            request_root = services_module._agent_question_scope(
                payload=payload,
                authorized_root=repo_root,
            )
        except ValueError as exc:
            self._send(403, {
                "success": False,
                "error": str(exc),
                "terminal": True,
                "retryable": False,
            }); return
    task_id = str(payload.get("task_id", "")).strip()
    if action not in {"create", "list", "reap_expired", "curate_dataset"} and task_id:
        bound_task = self._request_task(task_id, request_root)
        if bound_task is None:
            return
        if action in {
            "transition", "claim", "adopt", "complete", "fail", "checkpoint", "reap_expired",
            "rollback", "resume", "heartbeat", "cleanup_worktree",
        }:
            session_id = payload.get("session_id")
            if action == "complete" and isinstance(payload.get("expected_binding"), dict):
                session_id = payload["expected_binding"].get("session_id")
            bound_session = getattr(getattr(bound_task, "context", None), "session_id", "")
            if bound_session or session_id is not None:
                if not isinstance(session_id, str) or not session_id or bound_session != session_id:
                    self._send(409, {
                        "success": False, "error_code": "task_session_binding_mismatch",
                        "error": "task is not bound to the supplied session",
                        "terminal": True, "retryable": False, "mutation_applied": False,
                    }); return
    if action in {"ask", "answer"}:
        try:
            question_id = str(payload.get("question_id", "")).strip()
            if action == "ask":
                if task_id and "session_id" in payload:
                    self._send(400, {
                        "success": False,
                        "error": "task-scoped questions must not include session_id",
                        "terminal": True,
                        "retryable": False,
                    }); return
                result = services_module.APP.agent_tasks.ask_question(
                    root=request_root,
                    session_id=payload.get("session_id", ""),
                    question=payload.get("question", ""),
                    task_id=task_id,
                    actor=actor,
                    question_id=question_id,
                    response_budget_tokens=payload.get("response_budget_tokens"),
                )
            else:
                result = services_module.APP.agent_tasks.answer_question(
                    question_id=question_id,
                    root=request_root,
                    answer=payload.get("answer", ""),
                    task_id=task_id,
                    actor=actor,
                    response_budget_tokens=payload.get("response_budget_tokens"),
                )
            if result is None:
                self._send(404, {
                    "success": False,
                    "error": "question not found in the requested repository/session/task scope",
                    "terminal": True,
                    "retryable": False,
                }); return
            self._send(200, {"success": True, "question": result}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {
                    "requested_tokens": exc.requested_tokens,
                    "required_tokens": exc.required_tokens,
                    "unit": "estimated_tokens",
                },
            }); return
        except (TypeError, ValueError, RuntimeError) as exc:
            self._send(400, {
                "success": False,
                "error": str(exc),
                "terminal": True,
                "retryable": False,
            }); return
    if action == "create":
        from .repo_plan.schema_validation import (
            RepoPlanConflictError, RepoPlanError, RepoPlanValidationError,
        )

        declared_repo_root = str(payload.get("repo_root", "")).strip()
        if declared_repo_root and declared_repo_root != request_root:
            self._send(400, {
                "success": False,
                "error": "repo_root must match the authorized root",
                "terminal": True,
                "retryable": False,
            }); return

        declared_repo_root = str(payload.get("repo_root", "")).strip()
        if declared_repo_root and declared_repo_root != request_root:
            self._send(400, {
                "success": False,
                "error": "repo_root must match the authorized root",
                "terminal": True,
                "retryable": False,
            }); return

        if "handoff_resume" in payload:
            from .repo_task_handoff import validate_resume_creation

            try:
                validate_resume_creation(payload)
            except (OSError, ValueError, RepoPlanError):
                self._send(409, {"success": False, "error": "Handoff preview invalid or source dependencies changed",
                                 "terminal": True, "retryable": False, "mutation_applied": False,
                                 "operation_not_started": True}); return
        auto_worktree = payload.get("auto_worktree", False)
        if not isinstance(auto_worktree, bool):
            self._send(400, {
                "success": False, "error": "auto_worktree must be a boolean",
                "terminal": True, "retryable": False,
            }); return
        try:
            from subprocess import SubprocessError

            from .execution_inventory import compile_repository_contract, repository_scope
            from .verified_execution import EXECUTION_KEY

            raw_contract = payload.get("contract")
            if isinstance(raw_contract, dict):
                profile = raw_contract.get("slo_profile")
                config = profile.get(EXECUTION_KEY) if isinstance(profile, dict) else None
                if repository_scope(config):
                    from .agent_task_models import _canonical_repository_root

                    requested = _canonical_repository_root(payload.get("repo_root", ""))
                    if not repo_root or requested != _canonical_repository_root(repo_root):
                        raise ValueError("repository inventory requires the authorized task repository root")
                    if auto_worktree or "handoff_resume" in payload:
                        raise ValueError("repository inventory must be created in the actual review checkout")
                    payload = {**payload, "contract": compile_repository_contract(
                        raw_contract, requested, code_index=getattr(services_module.APP, "code_index", None),
                        reviewer_public_keys=getattr(services_module.APP.agent_tasks, "problem_reviewer_public_keys", {}),
                        requester_id=actor,
                    )}
            contract = services_module._task_create_contract(payload)
        except (TypeError, ValueError, OSError, RuntimeError, SubprocessError) as exc:
            self._send(400, {
                "success": False, "error": str(exc),
                "terminal": True, "retryable": False,
            }); return
        ctx_data = payload.get("context") or {}
        context = services_module.ScopeContext(
            repository_id=ctx_data.get("repository_id", ""),
            clone_id=ctx_data.get("clone_id", ""),
            worktree_id=ctx_data.get("worktree_id", ""),
            branch=ctx_data.get("branch", ""),
            task_id=ctx_data.get("task_id", ""),
            session_id=ctx_data.get("session_id", ""),
        )
        try:
            task = services_module.APP.agent_tasks.create(
                contract,
                context,
                task_id=str(payload.get("task_id", "") or ""),
                actor=actor,
                idempotency_key=idempotency_key,
                auto_worktree=auto_worktree,
                repo_root=request_root,
                response_budget_tokens=payload.get("response_budget_tokens"),
                **({"_handoff_resume": payload["handoff_resume"]} if "handoff_resume" in payload else {}),
            )
        except RepoPlanConflictError as exc:
            self._send(409, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }); return
        except RepoPlanValidationError as exc:
            if "handoff_resume" in payload:
                self._send(409, {"success": False, "error": "Handoff adoption could not be verified",
                                 "terminal": True, "retryable": False}); return
            self._send(400, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }); return
        except RepoPlanError:
            self._send(409, {"success": False, "error": "Canonical project task publication failed",
                             "terminal": True, "retryable": False}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except services_module.TaskIdempotencyConflictError as exc:
            self._send(409, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
            }); return
        except services_module.TaskWorktreeError as exc:
            error_payload = {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }
            if exc.mutation_applied is not None:
                error_payload["mutation_applied"] = exc.mutation_applied
            error_payload["operation_not_started"] = exc.operation_not_started
            if exc.outcome_unknown:
                error_payload["outcome_unknown"] = True
            if exc.cleanup_succeeded is not None:
                error_payload["cleanup_succeeded"] = exc.cleanup_succeeded
            self._send(409 if exc.operation_not_started else 500, error_payload); return
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        # A prediction is optional and must never fail task persistence.
        try:
            warm = getattr(services_module.APP.services, "schedule_task_context_warmup", None)
            if callable(warm):
                paths = payload.get("changed_paths")
                if paths is not None and (not isinstance(paths, list) or any(not isinstance(p, str) for p in paths)):
                    paths = None
                warm(task, root=repo_root, changed_paths=paths)
        except Exception:
            pass
        self._send(200, {"success": True, "task": task.to_dict()}); return
    if action == "get":
        task = services_module.APP.agent_tasks.get(str(payload.get("task_id", "")))
        if not task:
            self._send(404, {"success": False, "error": "task not found", "terminal": True, "retryable": False}); return
        from .agent_task_mutation import _checkpoint_revision
        task_data = _task_with_binding_revision(task)
        task_data["checkpoint_revision"] = _checkpoint_revision(task.checkpoint)
        self._send(200, {"success": True, "task": task_data}); return
    if action == "revise":
        if not task_id:
            self._send(400, {"success": False, "error": "task_id is required",
                             "terminal": True, "retryable": False}); return
        contract_data = payload.get("contract")
        context_data = payload.get("context")
        expected_revision = payload.get("expected_revision")
        contract_fields = {
            "goal", "description", "acceptance_criteria", "scope", "non_goals",
            "constraints", "risk_profile", "slo_profile",
        }
        if type(contract_data) is not dict or set(contract_data) != contract_fields:
            self._send(400, {"success": False, "error": "contract must be a canonical object", "terminal": True, "retryable": False}); return
        try:
            contract = services_module.GoalContract.from_dict(contract_data)
        except (TypeError, ValueError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        session_id = None
        # _bind_task_payload adds the authorized repository to every request.
        # It is scope metadata, never a requested change of task identity.
        if isinstance(context_data, dict) and "repository_id" in context_data:
            repository_id = getattr(getattr(bound_task, "context", None), "repository_id", "")
            if not repository_id or context_data["repository_id"] != repository_id:
                self._send(403, {"success": False, "error": "task repository identity mismatch",
                                 "terminal": True, "retryable": False}); return
            context_data = {k: v for k, v in context_data.items() if k != "repository_id"} or None
        if context_data is not None:
            if (type(context_data) is not dict or set(context_data) != {"session_id"}
                    or type(context_data["session_id"]) is not str):
                self._send(400, {"success": False, "error": "context must contain only a string session_id", "terminal": True, "retryable": False}); return
            session_id = context_data["session_id"]
        if type(expected_revision) is not int or expected_revision < 1:
            self._send(400, {"success": False, "error": "expected_revision must be a positive contract revision", "terminal": True, "retryable": False}); return
        try:
            task = services_module.APP.agent_tasks.revise_contract(
                task_id, contract, actor=actor, reason=payload.get("reason"),
                expected_revision=expected_revision, session_id=session_id,
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except ConcurrentTaskUpdateError as exc:
            self._send(409, {"success": False, "error": str(exc), "error_code": "task_contract_conflict", "terminal": True, "retryable": False}); return
        except PermissionError as exc:
            self._send(403, {"success": False, "error": str(exc), "error_code": "task_owner_mismatch", "terminal": True, "retryable": False}); return
        except KeyError as exc:
            self._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "transition":
        target_status_str = str(payload.get("status", "")).strip().lower()
        try:
            target_status = services_module.TaskStatus(target_status_str)
        except ValueError:
            self._send(400, {"success": False, "error": f"invalid status {target_status_str}", "terminal": True, "retryable": False}); return
        expected_binding = payload.get("expected_binding")
        if expected_binding is not None and target_status is not services_module.TaskStatus.CANCELLED:
            self._send(400, {"success": False, "error": "expected_binding is supported only for cancellation", "terminal": True, "retryable": False}); return
        if target_status is services_module.TaskStatus.CANCELLED:
            task_state = services_module.APP.agent_tasks.get(str(payload.get("task_id", "")))
            if _session_bound_fields_missing(task_state, payload, idempotency_key):
                self._send(409, {
                    "success": False, "error": "session-bound transition requires exact binding and idempotency_key",
                    "error_code": "task_binding_required", "terminal": True, "retryable": False,
                }); return
        checkpoint_data = payload.get("checkpoint")
        if checkpoint_data is not None and not isinstance(checkpoint_data, dict):
            self._send(400, {"success": False, "error": "checkpoint must be an object", "terminal": True, "retryable": False}); return
        checkpoint = services_module.TaskCheckpoint.from_dict(checkpoint_data) if checkpoint_data is not None else None
        task_id = str(payload.get("task_id", ""))
        current_task = services_module.APP.agent_tasks.get(task_id)
        contract_profile = getattr(getattr(current_task, "contract", None), "slo_profile", {})
        if (
            target_status is services_module.TaskStatus.COMPLETED
            and isinstance(contract_profile, dict)
            and "verified_execution" in contract_profile
        ):
            try:
                from .verification_rules import _task_execution_root

                trusted_root = _task_execution_root(services_module.APP.agent_tasks, current_task)
                revision, revision_stop = services_module._completion_revision_or_stop(
                    trusted_root,
                    getattr(services_module.APP, "repo_tools", None),
                    getattr(services_module.APP, "repo_state", None),
                )
                if revision_stop:
                    self._send(409, revision_stop); return
                checkpoint = checkpoint or current_task.checkpoint
                state_data = dict(checkpoint.state_data)
                requested_revision = state_data.get("repository_revision", "")
                if requested_revision not in ("", revision):
                    self._send(409, {
                        "success": False,
                        "error": "requested repository revision does not match the current repository revision",
                        "stop_code": "completion_repository_revision_mismatch",
                        "terminal": True,
                        "retryable": False,
                    }); return
                state_data["repository_revision"] = revision
                checkpoint = services_module.TaskCheckpoint(
                    phase=checkpoint.phase,
                    next_action=checkpoint.next_action,
                    affected_paths=checkpoint.affected_paths,
                    evidence_ids=checkpoint.evidence_ids,
                    blockers=checkpoint.blockers,
                    state_data=state_data,
                )
            except (KeyError, ValueError, TypeError):
                self._send(409, {
                    "success": False,
                    "error": "trusted task repository revision could not be resolved",
                    "stop_code": "completion_repository_revision_unavailable",
                    "terminal": True,
                    "retryable": False,
                }); return
        try:
            task = services_module.APP.agent_tasks.transition(
                task_id,
                target_status,
                reason=str(payload.get("reason", "")),
                actor=actor,
                idempotency_key=idempotency_key,
                expected_binding=expected_binding,
                expected_root=(str(payload.get("expected_root", payload.get("root", "")))
                               if expected_binding is not None else None),
                expected_criteria=payload.get("expected_criteria") if expected_binding is not None else None,
                **({"expected_binding_revision": payload["expected_binding_revision"]} if "expected_binding_revision" in payload else {}),
                checkpoint=checkpoint,
                response_budget_tokens=payload.get("response_budget_tokens"),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except ConcurrentTaskUpdateError as exc:
            self._send(409, _task_conflict_body(exc)); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except (KeyError, ValueError, services_module.CompletionGateError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action in {"claim", "adopt"}:
        try:
            task_id = str(payload.get("task_id", "")).strip()
            new_owner = str(payload.get("owner") or actor or "").strip()
            task = services_module.APP.agent_tasks.claim(
                task_id, new_owner, actor=actor,
                **({"same_owner_only": True} if payload.get("same_owner_only") is True else {}),
            )
            self._send(200, {"success": True, "task": _task_with_binding_revision(task)}); return
        except PermissionError as exc:
            self._send(409, {
                "success": False, "error_code": "task_owner_mismatch", "error": str(exc),
                "terminal": True, "retryable": False, "mutation_applied": False,
            }); return
        except (KeyError, ValueError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "complete":
        current_revision = ""
        root = ""
        try:
            task_id = str(payload.get("task_id", ""))
            task_state = services_module.APP.agent_tasks.get(task_id)
            if task_state is None:
                raise KeyError(f"Task {task_id} not found")
            task_owner = str(getattr(task_state, "owner", "") or "").strip()
            allow_adopt = bool(payload.get("allow_adopt") or payload.get("adopt"))
            if "operator_waiver" in payload and allow_adopt:
                raise ValueError("operator waiver cannot adopt a task")
            if "operator_waiver" in payload and payload["operator_waiver"] is None:
                raise ValueError("operator waiver must be an explicit object")
            if ("expected_criteria" in payload or "expected_binding" in payload) and allow_adopt:
                raise ValueError("criteria-bound completion cannot adopt a task")
            if not task_owner or (str(actor or "").strip() != task_owner and not allow_adopt):
                self._send(403, {
                    "success": False,
                    "error": "task completion is restricted to its owner",
                    "error_code": "task_owner_mismatch",
                    "terminal": True,
                    "retryable": False,
                }); return
            if "expected_criteria" in payload:
                from .verification_rules import validate_expected_criteria
                validate_expected_criteria(task_state, payload["expected_criteria"])
            if "expected_binding" in payload:
                from .verification_rules import validate_expected_binding
                if "expected_criteria" not in payload:
                    raise services_module.CompletionGateError("expected goal binding requires acceptance criteria")
                validate_expected_binding(task_state, payload["expected_binding"])
            if _session_bound_fields_missing(task_state, payload, idempotency_key):
                self._send(409, {
                    "success": False, "error": "session-bound completion requires exact binding and idempotency_key",
                    "error_code": "task_binding_required", "terminal": True, "retryable": False,
                }); return
            if allow_adopt and task_owner and str(actor or "").strip() != task_owner:
                task_state = services_module.APP.agent_tasks.claim(task_id, actor, actor=actor)
            contract_profile = getattr(getattr(task_state, "contract", None), "slo_profile", {})
            if "verified_execution" not in contract_profile and "operator_waiver" not in payload:
                # Ordinary tasks need no repository fingerprint or receipt workflow.
                # Explicit bindings still constrain the mutation and are checked again
                # by the store using the immutable binding revision.
                from .agent_task_binding import task_binding_revision, validate_task_binding_revision
                from .verification_rules import (
                    _canonical_project_root, _task_execution_root, validate_task_mutation_binding,
                )
                validate_task_binding_revision(task_state, payload.get("expected_binding_revision"))
                binding_options = {
                    key: payload[key] for key in ("expected_binding", "expected_root", "expected_criteria")
                    if key in payload
                }
                validate_task_mutation_binding(task_state, actor=actor, **binding_options)
                if payload.get("root") and _canonical_project_root(payload["root"]) != _canonical_project_root(
                    _task_execution_root(services_module.APP.agent_tasks, task_state)
                ):
                    raise services_module.CompletionGateError("requested project root does not match task project root")
                task = services_module.APP.agent_tasks.complete(
                    task_id, reason=str(payload.get("reason", "completed by agent")), actor=actor,
                    idempotency_key=idempotency_key, response_budget_tokens=payload.get("response_budget_tokens"),
                    expected_binding_revision=task_binding_revision(task_state),
                )
                self._send(200, {"success": True, "task": task.to_dict()}); return
            task_context = getattr(task_state, "context", None)
            root = str(
                payload.get("root")
                or getattr(task_context, "repository_id", "")
                or ""
            ).strip()
            verification_store = getattr(services_module.APP, "agent_verification", None)
            if verification_store is None:
                raise services_module.CompletionGateError("completion verification store unavailable")
            if not root:
                self._send(400, {
                    "success": False,
                    "error": "project root is required for task completion verification",
                    "terminal": True,
                    "retryable": False,
                }); return
            current_revision, revision_stop = services_module._completion_revision_or_stop(
                root,
                getattr(services_module.APP, "repo_tools", None),
                getattr(services_module.APP, "repo_state", None),
            )
            contract_profile = getattr(getattr(task_state, "contract", None), "slo_profile", {})
            if "verified_execution" in contract_profile:
                from .execution_progress import record_completion_attempt
                try:
                    audit = record_completion_attempt(
                        verification_store.task_store.state_store, task_state,
                        repository_revision=current_revision, actor=str(actor or task_owner),
                        idempotency_key=idempotency_key,
                    )
                except ValueError as exc:
                    self._send(409, {
                        "success": False, "error": str(exc),
                        "error_code": "completion_attempt_idempotency_conflict",
                        "terminal": True, "retryable": False,
                    }); return
                if not audit.succeeded():
                    self._send(503 if audit.retryable else 500, {
                        "success": False, "error": "completion attempt audit could not be persisted",
                        "error_code": "completion_attempt_audit_unavailable",
                        "terminal": not audit.retryable, "retryable": audit.retryable,
                    }); return
            if revision_stop:
                self._send(409, revision_stop); return
            from .verification_rules import complete_task_with_project_rules

            task = complete_task_with_project_rules(
                services_module.APP.agent_tasks,
                verification_store,
                task_id,
                root=root,
                state_dir=verification_store.state_store.db_path.parent,
                current_revision=current_revision,
                reason=str(payload.get("reason", "completed by agent")),
                actor=actor,
                idempotency_key=idempotency_key,
                response_budget_tokens=payload.get("response_budget_tokens"),
                **({"operator_waiver": payload["operator_waiver"]} if "operator_waiver" in payload else {}),
                **({"expected_criteria": payload["expected_criteria"]} if "expected_criteria" in payload else {}),
                **({"expected_binding": payload["expected_binding"]} if "expected_binding" in payload else {}),
                **({"expected_root": payload["expected_root"]} if "expected_root" in payload else {}),
                **({"expected_binding_revision": payload["expected_binding_revision"]} if "expected_binding_revision" in payload else {}),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except ConcurrentTaskUpdateError as exc:
            self._send(409, {**_task_conflict_body(exc), "mutation_applied": False}); return
        except services_module.CompletionGateError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except (KeyError, ValueError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "fail":
        try:
            fail_reason = str(payload.get("reason") or payload.get("error") or payload.get("message") or "failed by agent")
            task = services_module.APP.agent_tasks.fail(
                str(payload.get("task_id", "")),
                reason=fail_reason,
                actor=actor,
                idempotency_key=idempotency_key,
                response_budget_tokens=payload.get("response_budget_tokens"),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except (KeyError, ValueError, services_module.CompletionGateError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "checkpoint":
        from .repo_plan.schema_validation import RepoPlanConflictError

        chk_data = payload.get("checkpoint")
        expected_revision = payload.get("expected_revision")
        if payload.get("session_id") is not None and expected_revision is None:
            self._send(409, {
                "success": False, "error_code": "task_checkpoint_revision_required",
                "error": "session-bound checkpoint requires the revision returned by task get",
                "terminal": True, "retryable": False, "mutation_applied": False,
            }); return
        if not isinstance(chk_data, dict):
            self._send(400, {
                "success": False, "error": "checkpoint must be an object",
                "terminal": True, "retryable": False,
            }); return
        checkpoint = services_module.TaskCheckpoint.from_dict(chk_data)
        task_id = str(payload.get("task_id", ""))
        task_state = services_module.APP.agent_tasks.get(task_id)
        if _session_bound_fields_missing(task_state, payload, idempotency_key, checkpoint=True):
            self._send(409, {
                "success": False, "error": "session-bound checkpoint requires binding, expected_revision, and idempotency_key",
                "error_code": "task_binding_required", "terminal": True, "retryable": False,
            }); return
        try:
            task = services_module.APP.agent_tasks.checkpoint(
                task_id,
                checkpoint,
                response_budget_tokens=payload.get("response_budget_tokens"),
                expected_revision=expected_revision,
                actor=actor,
                idempotency_key=idempotency_key,
                expected_binding=payload.get("expected_binding"),
                expected_root=payload.get("expected_root"),
                expected_criteria=payload.get("expected_criteria"),
                **({"expected_binding_revision": payload["expected_binding_revision"]} if "expected_binding_revision" in payload else {}),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except ConcurrentTaskUpdateError as exc:
            conflict = _task_conflict_body(exc)
            if conflict["error_code"] == "task_revision_conflict":
                conflict["error_code"] = "task_checkpoint_revision_mismatch"
            conflict["mutation_applied"] = False
            self._send(409, conflict); return
        except TaskRepositorySnapshotUnavailableError:
            self._task_snapshot_unavailable(); return
        except RepoPlanConflictError as exc:
            self._send(409, {
                "success": False,
                "error_code": "task_repository_publication_conflict",
                "error": str(exc),
                "terminal": True,
                "retryable": False,
            }); return
        except KeyError as exc:
            self._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False,
                "error": str(exc),
                "terminal": True,
                "retryable": False,
                "mutation_applied": False,
                "operation_not_started": True,
                "response_budget": {
                    "requested_tokens": exc.requested_tokens,
                    "required_tokens": exc.required_tokens,
                    "unit": "estimated_tokens",
                },
            }); return
        except PermissionError as exc:
            self._send(403, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except services_module.CompletionGateError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "rollback":
        from .agent_task_rollback import TaskRollbackRecoveryError

        try:
            task = services_module.APP.agent_tasks.rollback(
                str(payload.get("task_id", "")),
                actor=actor,
                idempotency_key=idempotency_key,
                reason=str(payload.get("reason", "manual rollback")),
                response_budget_tokens=payload.get("response_budget_tokens"),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except KeyError as exc:
            self._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except services_module.TaskPlanCheckpointSyncError:
            raise
        except services_module.ConcurrentTaskUpdateError as exc:
            self._send(409, {"success": False, "error": str(exc), "terminal": True,
                             "retryable": False, "mutation_applied": False}); return
        except TaskRollbackRecoveryError as exc:
            self._send(500, {
                "success": False, "error_code": "task_rollback_recovery_required", "error": str(exc),
                "task_id": exc.task_id, "terminal": True, "retryable": False,
                "reconciliation_required": True, "outcome_unknown": exc.outcome_unknown,
                "mutation_applied": exc.mutation_applied,
            }); return
        except Exception as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "resume":
        task_id = str(payload.get("task_id", ""))
        task_state = services_module.APP.agent_tasks.get(task_id)
        if _session_bound_fields_missing(task_state, payload, idempotency_key):
            self._send(409, {
                "success": False, "error": "session-bound resume requires exact binding and idempotency_key",
                "error_code": "task_binding_required", "terminal": True, "retryable": False,
            }); return
        try:
            task_id = str(payload.get("task_id", ""))
            current = services_module.APP.agent_tasks.get(task_id)
            context = getattr(current, "context", None)
            if getattr(context, "session_id", "") and (
                not idempotency_key
                or not isinstance(payload.get("expected_binding"), dict)
                or not payload.get("expected_binding")
                or not isinstance(payload.get("expected_root"), str)
                or not payload.get("expected_root")
                or not isinstance(payload.get("expected_criteria"), list)
                or not payload.get("expected_criteria")
            ):
                self._send(409, {
                    "success": False,
                    "error": "session-bound resume requires exact binding and idempotency_key",
                    "error_code": "task_binding_required",
                    "terminal": True,
                    "retryable": False,
                    "mutation_applied": False,
                }); return
            task = services_module.APP.agent_tasks.resume(
                task_id,
                actor=actor,
                idempotency_key=idempotency_key,
                response_budget_tokens=payload.get("response_budget_tokens"),
                expected_binding=payload.get("expected_binding"),
                expected_root=payload.get("expected_root"),
                expected_criteria=payload.get("expected_criteria"),
                **({"expected_binding_revision": payload["expected_binding_revision"]} if "expected_binding_revision" in payload else {}),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except ConcurrentTaskUpdateError as exc:
            self._send(409, _task_conflict_body(exc)); return
        except KeyError as exc:
            self._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "heartbeat":
        t_id = str(payload.get("task_id", "")).strip()
        ttl_val = payload.get("ttl_seconds", payload.get("ttl"))
        ttl_sec = float(ttl_val) if ttl_val is not None and float(ttl_val) > 0 else None
        try:
            task = services_module.APP.agent_tasks.heartbeat(
                t_id,
                ttl_seconds=ttl_sec,
                actor=actor,
                idempotency_key=idempotency_key,
                response_budget_tokens=payload.get("response_budget_tokens"),
            )
            self._send(200, {"success": True, "task": task.to_dict()}); return
        except KeyError as exc:
            self._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {"requested_tokens": exc.requested_tokens,
                                    "required_tokens": exc.required_tokens,
                                    "unit": "estimated_tokens"},
            }); return
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "cleanup_worktree":
        t_id = str(payload.get("task_id", ""))
        del_br = bool(payload.get("delete_branch", True))
        try:
            result = services_module.APP.agent_tasks.cleanup_worktree(
                t_id,
                delete_branch=del_br,
                actor=self._agent(),
                response_budget_tokens=payload.get("response_budget_tokens"),
            )
            self._send(200, result); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {
                    "requested_tokens": exc.requested_tokens,
                    "required_tokens": exc.required_tokens,
                    "unit": "estimated_tokens",
                },
            }); return
        except ValueError as exc:
            self._send(400, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }); return
    if action == "reap_expired":
        requested_task_id = payload.get("task_id")
        auto_recover = payload.get("auto_recover", False)
        if error := _reaper_validation_error(payload):
            self._send(400, {"success": False, "error": error, "terminal": True, "retryable": False}); return
        if not repo_root:
            self._send(403, {"success": False, "error": "task root scope is required", "terminal": True, "retryable": False}); return
        scoped_task = self._request_task(requested_task_id, repo_root)
        if scoped_task is None:
            return
        if not self._task_matches_request(scoped_task, repo_root):
            self._send(404, {"success": False, "error": "task not found", "terminal": True, "retryable": False}); return
        try:
            reaped = services_module.APP.agent_tasks.reap_expired_heartbeats(
                auto_recover=auto_recover,
                repo_root=repo_root,
                task_id=requested_task_id,
                response_budget_tokens=payload.get("response_budget_tokens"),
            )
            self._send(200, {"success": True, "reaped": reaped}); return
        except services_module.CheckpointResponseBudgetError as exc:
            self._send(413, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
                "mutation_applied": False, "operation_not_started": True,
                "response_budget": {
                    "requested_tokens": exc.requested_tokens,
                    "required_tokens": exc.required_tokens,
                    "unit": "estimated_tokens",
                },
            }); return
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "list":
        status_filter = None
        if payload.get("status"):
            try:
                status_filter = services_module.TaskStatus(str(payload.get("status")).strip().lower())
            except ValueError:
                pass
        limit = int(payload.get("limit", 100))
        include_stale = bool(payload.get("include_stale", False))
        task_query = payload.get("query")
        if task_query is not None and not isinstance(task_query, str):
            self._send(400, {
                "success": False,
                "error": "query must be a string",
                "terminal": True,
                "retryable": False,
            }); return
        task_page = services_module.APP.agent_tasks.list_tasks(
            status=status_filter,
            limit=limit,
            include_stale=include_stale,
            query=task_query,
        )
        owner_filter = payload.get("owner")
        request_root = getattr(self, "_request_root", "") or getattr(self, "_authorization_root", "")
        filtered_tasks = [t for t in task_page.tasks if (not owner_filter or getattr(t, "owner", "") == str(owner_filter)) and self._task_matches_request(t, request_root)]
        response = {"success": True, "tasks": [t.to_dict() for t in filtered_tasks]}
        if task_page.query_truncated:
            response["query_truncated"] = True
        self._send(200, response); return
    self._send(400, {"success": False, "error": f"unknown task action '{action}'", "terminal": True, "retryable": False}); return
