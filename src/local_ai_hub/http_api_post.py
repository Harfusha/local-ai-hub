from __future__ import annotations

from typing import Any, Mapping

from .http_server_proxy import services_module
from .telemetry_cache import http_cache_observation
from .delivery import HTTP_DELIVERY_ACTIONS, default_http_delivery, measured_duration_ms, measured_samples
from .telemetry_delivery import async_admission_outcome, http_delivery_stage
from .http_route_registry import (
    is_desktop_monitor_get,
    POST_ROUTE_SERVICE_METHODS,
)


class HttpPostHelpersMixin:
    def _handle_post_model_training_control(self, payload: Any) -> None:
        if (not isinstance(payload, dict)
                or set(payload) != {"job_id", "operation", "expected_revision"}
                or not isinstance(payload.get("job_id"), str)
                or not payload["job_id"].strip()
                or payload.get("operation") not in {"pause", "resume", "cancel"}
                or type(payload.get("expected_revision")) is not int
                or payload["expected_revision"] < 1):
            self._send(400, {"success": False, "error": "provide exactly job_id, operation, and positive expected_revision",
                             "terminal": True, "retryable": False}); return
        store = getattr(services_module.APP, "model_pipeline", None)
        request_control = getattr(store, "request_job_control", None)
        if not callable(request_control):
            self._send(503, {"success": False, "error": "shared model pipeline store is unavailable",
                             "terminal": False, "retryable": True}); return
        try:
            result = request_control(
                payload["job_id"], payload["operation"],
                expected_revision=payload["expected_revision"],
            )
        except KeyError:
            self._send(404, {"success": False, "error": "training job not found",
                             "terminal": True, "retryable": False}); return
        except (TypeError, ValueError) as exc:
            self._send(409, {"success": False, "error": str(exc),
                             "terminal": True, "retryable": False}); return
        self._send(200, {
            "success": True,
            "job": {
                "job_id": result.get("job_id"),
                "state": result.get("state"),
                "revision": result.get("revision"),
                "control_request": result.get("control_request"),
                "reused": result.get("reused") is True,
                "requested_operation": payload["operation"],
            },
        })

    def _handle_post_model_training_teacher_queue(self, payload: Any) -> None:
        if isinstance(payload, dict) and payload.get("action") == "feedback":
            fields = {"action", "record_id", "task", "correction", "reviewer", "reason", "confirm_record_id"}
            if (set(payload) != fields or not isinstance(payload.get("record_id"), str)
                    or payload["confirm_record_id"] != payload["record_id"]
                    or not isinstance(payload.get("task"), str)
                    or not isinstance(payload.get("correction"), dict)
                    or not isinstance(payload.get("reviewer"), str)
                    or not 1 <= len(payload["reviewer"].strip()) <= 148
                    or not isinstance(payload.get("reason"), str)):
                self._send(400, {"success": False, "error": "exact feedback fields and matching confirmation required",
                                 "terminal": True, "retryable": False}); return
            app = services_module.APP
            config = getattr(app, "config", {})
            capture = config.get("training_capture", {}) if isinstance(config, Mapping) else {}
            if not isinstance(capture, Mapping) or capture.get("enabled") is not True or capture.get("mode") != "personal":
                self._send(403, {"success": False, "error": "personal training capture is disabled",
                                 "terminal": True, "retryable": False}); return
            store = getattr(app, "model_pipeline", None)
            if store is None:
                self._send(503, {"success": False, "error": "shared model pipeline store is unavailable",
                                 "terminal": False, "retryable": True}); return
            try:
                result = store.record_feedback(
                    payload["record_id"], payload["task"], payload["correction"],
                    reviewer="http-client:" + payload["reviewer"].strip(), reason=payload["reason"],
                    capture_authorized=True,
                )
                if result["stage"] == "raw":
                    try:
                        store.transition(result["record_id"], "normalized", {"normalizer": "local-feedback-v1"})
                    except ValueError:
                        current = store.get_record(result["record_id"], retrieval_authorized=True)
                        if current is None or current["stage"] == "raw":
                            raise
                        result["stage"] = current["stage"]
                if result["stage"] in ("raw", "normalized"):
                    result["teacher"] = store.enqueue_teacher(result["record_id"], payload["task"],
                                                              capture_authorized=True)
                    result["stage"] = "normalized"
            except KeyError:
                self._send(404, {"success": False, "error": "captured record not found",
                                 "terminal": True, "retryable": False}); return
            except (TypeError, ValueError, PermissionError):
                self._send(400, {"success": False, "error": "feedback failed validation or capture checks",
                                 "terminal": True, "retryable": False}); return
            self._send(200, {"success": True, "feedback": result}); return
        if isinstance(payload, dict) and payload.get("action") == "control":
            if set(payload) != {"action", "queue_id", "operation", "expected_revision", "confirm"}:
                self._send(400, {"success": False, "error": "exact control fields required",
                                 "terminal": True, "retryable": False}); return
            store = getattr(services_module.APP, "model_pipeline", None)
            if store is None:
                self._send(503, {"success": False, "error": "shared model pipeline store is unavailable",
                                 "terminal": False, "retryable": True}); return
            try:
                from .teacher_queue_controls import control_teacher_queue
                result = control_teacher_queue(store, queue_id=payload["queue_id"],
                    operation=payload["operation"], expected_revision=payload["expected_revision"],
                    confirm=payload["confirm"])
            except KeyError:
                self._send(404, {"success": False, "error": "teacher queue item not found",
                                 "terminal": True, "retryable": False}); return
            except (TypeError, ValueError) as exc:
                self._send(409, {"success": False, "error": str(exc),
                                 "terminal": True, "retryable": False}); return
            self._send(200, result); return
        if not isinstance(payload, dict) or str(payload.get("action", "")).strip().lower() != "list":
            self._send(400, {
                "success": False, "error": "action must be list", "terminal": True, "retryable": False,
            }); return
        store = getattr(services_module.APP, "model_pipeline", None)
        list_jobs = getattr(store, "list_teacher_queue", None)
        if not callable(list_jobs):
            self._send(503, {
                "success": False, "error": "shared model pipeline store is unavailable",
                "terminal": False, "retryable": True,
            }); return
        try:
            jobs = list_jobs(
                status=payload.get("status"),
                limit=payload.get("limit", 100),
                offset=payload.get("offset", 0),
            )
        except ValueError as exc:
            self._send(400, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }); return
        self._send(200, {
            "success": True, "jobs": jobs, "count": len(jobs),
            "limit": payload.get("limit", 100), "offset": payload.get("offset", 0),
        }); return

    def _handle_post_model_training_teacher_run(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            self._send(400, {
                "success": False, "error": "JSON object required", "terminal": True, "retryable": False,
            }); return
        if payload.get("action") in ("schedule_review", "review_status"):
            if set(payload) != {"action", "queue_id"}:
                self._send(400, {"success": False, "error": "provide action and queue_id",
                                 "terminal": True, "retryable": False}); return
            try:
                from .teacher_review_service import get_teacher_review_status, schedule_teacher_review

                operation = schedule_teacher_review if payload["action"] == "schedule_review" else get_teacher_review_status
                result = operation(services_module.APP, payload["queue_id"])
            except PermissionError as exc:
                self._send(403, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
            except KeyError:
                self._send(404, {"success": False, "error": "teacher queue item not found",
                                 "terminal": True, "retryable": False}); return
            except ValueError as exc:
                self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
            except RuntimeError as exc:
                self._send(503, {"success": False, "error": str(exc), "terminal": False, "retryable": True}); return
            self._send(202 if payload["action"] == "schedule_review" else 200, result); return
        select_next = payload.get("action") == "schedule_next"
        recover_expired = payload.get("action") == "schedule_expired"
        if (sum(key in payload for key in ("queue_id", "queue_ids")) + int(select_next) + int(recover_expired) != 1
                or ("action" in payload and not (select_next or recover_expired))
                or (select_next and set(payload) - {"action", "limit", "offset", "task"})
                or (recover_expired and set(payload) - {"action", "limit", "offset", "task", "confirm"})):
            self._send(400, {
                "success": False, "error": "provide queue_id, queue_ids, schedule_next, or schedule_expired",
                "terminal": True, "retryable": False,
            }); return
        try:
            from .training_teacher_service import (
                schedule_expired_teacher_batch, schedule_teacher_next_batch,
                schedule_teacher_queue_batch, schedule_teacher_queue_item,
            )

            if recover_expired:
                result = schedule_expired_teacher_batch(
                    services_module.APP, limit=payload.get("limit", 8),
                    offset=payload.get("offset", 0), task=payload.get("task"),
                    confirm=payload.get("confirm", False),
                )
            elif select_next:
                result = schedule_teacher_next_batch(
                    services_module.APP, limit=payload.get("limit", 8),
                    offset=payload.get("offset", 0), task=payload.get("task"),
                )
            elif "queue_ids" in payload:
                result = schedule_teacher_queue_batch(services_module.APP, payload["queue_ids"])
            else:
                result = schedule_teacher_queue_item(services_module.APP, payload["queue_id"])
        except PermissionError as exc:
            self._send(403, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }); return
        except KeyError:
            self._send(404, {
                "success": False, "error": "teacher queue item not found", "terminal": True, "retryable": False,
            }); return
        except ValueError as exc:
            self._send(400, {
                "success": False, "error": str(exc), "terminal": True, "retryable": False,
            }); return
        except RuntimeError as exc:
            self._send(503, {
                "success": False, "error": str(exc), "terminal": False, "retryable": True,
            }); return
        self._send(202 if result.get("success") else 409, result); return

    def _handle_post_ollama_show(self, payload: Any) -> None:
        model = payload.get("model", payload.get("name")) if isinstance(payload, dict) else None
        if (not isinstance(model, str) or not model.strip()
                or ("name" in payload and "model" in payload and payload["name"] != model)):
            self._send(400, {
                "success": False, "error": "one unambiguous model name is required", "terminal": True, "retryable": False,
            }); return
        from .http_ollama_compat import show_response
        verbose = payload.get("verbose", False)
        if type(verbose) is not bool:
            self._send(400, {
                "success": False, "error": "verbose must be a boolean", "terminal": True, "retryable": False,
            }); return
        status, response = show_response(services_module.APP.runtime, model.strip(), verbose=verbose)
        self._send(status, response); return

    def _handle_post_recovery_journal(self, payload: Any) -> None:
        if not isinstance(payload, dict) or payload.get("action") != "inventory":
            self._send(400, {"success": False, "error": "unsupported recovery journal action", "terminal": True, "retryable": False}); return
        try:
            result = services_module.APP.recovery.inventory(
                state=payload.get("state", ""), action=payload.get("journal_action", ""),
                since_seconds=payload.get("since_seconds", 0), limit=payload.get("limit", 50),
                offset=payload.get("offset", 0), sort=payload.get("sort", "updated_at"),
                descending=payload.get("descending", True),
            )
        except (TypeError, ValueError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        self._send(200, result)

    def _handle_post_laya_decision(self, payload: dict[str, Any]) -> None:
        operation = payload.get("laya_operation")
        if type(operation) is not dict:
            self._send(400, {"success": False, "error": "laya_operation must be an object", "terminal": True, "retryable": False}); return
        root = self._bind_root(payload.get("root"))
        if root is None:
            return
        action = operation.get("action")
        try:
            if action == "evaluate_decision":
                result = services_module.APP.evaluate_laya_decision(operation, root=root)
            elif action == "evaluate_context_source":
                result = services_module.APP.evaluate_laya_context_source(operation, root=root)
            elif action == "runtime_status":
                lifecycle = getattr(services_module.APP, "laya_lifecycle", None)
                runtime_status = getattr(lifecycle, "status", None)
                if not isinstance(runtime_status, dict):
                    raise RuntimeError("Laya lifecycle status is unavailable")
                result = {
                    "success": True,
                    "service_available": True,
                    "model_resident": runtime_status.get("available") is True,
                    "runtime": runtime_status,
                }
            else:
                raise ValueError("unsupported taskless Laya operation")
            self._send(200, result); return
        except RuntimeError as exc:
            self._send(503, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        except Exception as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return

    def _handle_post_agent_state_tasks(self, payload: dict[str, Any]) -> None:
        from .http_post_tasks import handle_agent_state_tasks

        self._authorized_opencode_goal_binding = None
        action = payload.get("action") if isinstance(payload, dict) else None
        root = payload.get("root") if isinstance(payload, dict) else None
        task_id = payload.get("task_id") if isinstance(payload, dict) else None
        session_id = payload.get("session_id") if isinstance(payload, dict) else None
        actor = self._agent()
        if (
            isinstance(action, str) and action in {"get", "checkpoint"}
            and getattr(self, "command", "") == "POST"
            and getattr(self, "_authorization_actor", "unrecognized") == "local"
            and isinstance(root, str) and root == getattr(self, "_authorization_root", None)
            and isinstance(task_id, str) and task_id and task_id == task_id.strip() and "\x00" not in task_id
            and isinstance(session_id, str) and session_id and session_id == session_id.strip() and "\x00" not in session_id
            and isinstance(actor, str) and actor and actor == actor.strip() and "\x00" not in actor
        ):
            self._authorized_opencode_goal_binding = (action, root, task_id, session_id, actor)
        handle_agent_state_tasks(self, payload)

    def _handle_post_agent_state_memory(self, payload: dict[str, Any]) -> None:
        from .http_post_memory import handle_agent_state_memory

        handle_agent_state_memory(self, payload)

    def _handle_post_agent_state_incidents(self, payload: dict[str, Any]) -> None:
        from .http_post_agent_state import handle_agent_state_incidents

        handle_agent_state_incidents(self, payload)

    def _handle_post_agent_state_verification(self, payload: dict[str, Any]) -> None:
        from .http_post_agent_state import handle_agent_state_verification

        handle_agent_state_verification(self, payload)

    def _handle_post_agent_state_context(self, payload: dict[str, Any]) -> None:
        from .http_post_agent_state import handle_agent_state_context

        handle_agent_state_context(self, payload)

    def _handle_post_agent_state_learning(self, payload: dict[str, Any]) -> None:
        from .http_post_agent_state import handle_agent_state_learning

        handle_agent_state_learning(self, payload)

    def _handle_post_agent_state_blackboard(self, payload: dict[str, Any]) -> None:
        from .http_post_agent_state import handle_agent_state_blackboard

        handle_agent_state_blackboard(self, payload)

    def _handle_post_agent_state_cleanup(self, payload: dict[str, Any]) -> None:
        if not getattr(services_module.APP, "agent_state", None) or not services_module.APP.agent_state.enabled:
            self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
        retention = int(payload.get("retention_days") or services_module.APP.config.get("agent_state", {}).get("retention_days", 30))
        self._send(200, services_module.APP.agent_state.cleanup(retention_days=retention)); return

    def _handle_post_agent_state_swarm_dispatch(self, payload: dict[str, Any]) -> None:
        if not getattr(services_module.APP, "swarm", None):
            self._send(503, {"success": False, "error": "swarm coordinator unavailable"}); return
        goal = str(payload.get("goal", payload.get("task", "")))
        target_paths = payload.get("target_paths", payload.get("paths", []))
        if not isinstance(target_paths, list):
            target_paths = [str(target_paths)] if target_paths else []
        test_command = str(payload.get("test_command", payload.get("command", "")))
        author = str(payload.get("author", "agent"))
        root = str(payload.get("root", "."))
        result = services_module.APP.swarm.dispatch(
            goal=goal, target_paths=target_paths, test_command=test_command, author=author, root=root,
        )
        self._send(200, result); return

    def _handle_post_agent_state_swarm_step(self, payload: dict[str, Any]) -> None:
        if not getattr(services_module.APP, "swarm", None):
            self._send(503, {"success": False, "error": "swarm coordinator unavailable"}); return
        swarm_id = str(payload.get("swarm_id", payload.get("task_id", "")))
        role = str(payload.get("role", "Coder"))
        action = str(payload.get("action", "submit_patch"))
        step_payload = payload.get("payload", payload.get("content", {}))
        result = services_module.APP.swarm.step(
            swarm_id=swarm_id, role=role, action=action, payload=step_payload,
            root=str(payload.get("root", "")),
        )
        self._send(200, result); return

    def _handle_post_agent_state_swarm_cancel(self, payload: dict[str, Any]) -> None:
        if not getattr(services_module.APP, "swarm", None):
            self._send(503, {"success": False, "error": "swarm coordinator unavailable"}); return
        swarm_id = str(payload.get("swarm_id", payload.get("task_id", "")))
        reason = str(payload.get("reason", ""))
        result = services_module.APP.swarm.cancel(
            swarm_id=swarm_id, reason=reason, root=str(payload.get("root", "")),
        )
        self._send(200, result); return

    def _handle_post_cancellable_task_service(
        self,
        payload: dict[str, Any],
        *,
        route_ids: tuple[str, ...],
    ) -> None:
        route_id = next((route_id for route_id in route_ids if route_id in POST_ROUTE_SERVICE_METHODS), None)
        if route_id is None:
            raise RuntimeError("cancellable task handler requires a registered route ID")
        service_method = getattr(services_module.APP.services, POST_ROUTE_SERVICE_METHODS[route_id])
        connection = (
            getattr(self, "connection", None)
            if getattr(self, "headers", {}).get("X-LocalAI-Cancel-On-Disconnect") == "1"
            else None
        )
        if connection is not None:
            result = services_module._invoke_cancellable_request(
                services_module._ACTIVE_DELEGATES, service_method, payload, connection=connection,
            )
        else:
            result = service_method(payload)
        if isinstance(result, dict) and result.get("in_progress") is True:
            self._send(202, result); return
        if (route_id == "post_delegate_batch_1" and isinstance(result, dict)
                and result.get("partial") is True and isinstance(result.get("results"), list)):
            # The batch was processed and contains individual outcomes. Preserve
            # those results without converting a partial product into HTTP 500.
            self._send(200, result); return
        status, response = services_module._api_result_http_response(result)
        self._send(status, response); return

    def _handle_post_work_orders(self, payload: Any) -> None:
        action = str(payload.get("action", "submit")).strip().lower()
        work = getattr(services_module.APP, "work_orchestrator", None)
        if work is None or (not work.enabled and action in {"submit", "continue"}):
            self._send(403, {"success": False, "unsupported": True, "error": "work orchestrator is disabled", "terminal": True}); return
        work_id = str(payload.get("work_id", "")).strip()

        def send_work_result(result: Any) -> None:
            if isinstance(result, dict) and result.get("error") == "work order not found":
                self._send(404, {**result, "terminal": True, "retryable": False}); return
            self._send(200, result)

        if action == "submit":
            self._send(200, services_module.APP.work_orchestrator.submit(payload)); return
        if action == "inventory":
            result = services_module.APP.work_orchestrator.inventory(
                str(payload.get("root", "")), status=str(payload.get("status", "")),
                limit=payload.get("limit", 50), offset=payload.get("offset", 0),
                sort=payload.get("sort", "created_at"), descending=payload.get("descending", True),
            )
            self._send(200, result); return
        if action == "status":
            send_work_result(services_module.APP.work_orchestrator.status(work_id)); return
        if action == "wait":
            send_work_result(services_module.APP.work_orchestrator.wait(work_id, float(payload.get("timeout_seconds", 90)))); return
        if action == "get":
            send_work_result(services_module.APP.work_orchestrator.get(work_id, profile=str(payload.get("response_profile", "")), return_fields=payload.get("return_fields") if isinstance(payload.get("return_fields"), list) else None, max_output_tokens=int(payload.get("max_output_tokens", 0) or 0))); return
        if action == "cancel":
            send_work_result(services_module.APP.work_orchestrator.cancel(work_id)); return
        if action == "continue":
            send_work_result(services_module.APP.work_orchestrator.continue_work(work_id, str(payload.get("answer", "")))); return
        self._send(400, {"success": False, "error": "unknown work-order action", "terminal": True}); return

    def _handle_post_async_jobs(self, payload: Any) -> None:
        action = str(payload.get("action", "")).strip().lower()
        if action == "submit":
            if bool(payload.get("conversation", False)):
                self._send(400, {"success": False, "error": "conversations require delivery=sync", "terminal": True, "retryable": False}); return
            raw_job_action = payload.get("job_action", "reason")
            if not isinstance(raw_job_action, str) or not raw_job_action.strip():
                self._send(400, {
                    "success": False,
                    "error": "job_action must be a non-empty string",
                    "terminal": True,
                    "retryable": False,
                }); return
            job_action = raw_job_action.strip().lower()
            supported_actions = getattr(services_module.APP.async_jobs, "ACTIONS", None)
            if not isinstance(supported_actions, (set, frozenset)) or job_action not in supported_actions:
                self._send(400, {
                    "success": False,
                    "error": "unsupported async task action",
                    "terminal": True,
                    "retryable": False,
                }); return
            job_payload = dict(payload)
            response = services_module.APP.async_jobs.submit(job_action, job_payload)
            status_code = services_module._async_job_http_status(response)
            if status_code != 200 and isinstance(response, dict):
                response = {**response, "status_code": status_code}
            self._send(status_code, response); return
        if action in {"status", "wait", "result", "cancel", "retry"}:
            raw_job_id = payload.get("job_id")
            if not isinstance(raw_job_id, str) or not raw_job_id.strip():
                self._send(400, {
                    "success": False,
                    "error": "job_id must be a non-empty string",
                    "terminal": True,
                    "retryable": False,
                }); return
            job_id = raw_job_id.strip()

        def send_async_job_response(response: Any) -> None:
            status_code = services_module._async_job_http_status(response)
            if status_code != 200 and isinstance(response, dict):
                response = {**response, "status_code": status_code}
            self._send(status_code, response)

        if action == "inventory":
            send_async_job_response(services_module.APP.async_jobs.inventory(
                str(payload.get("root", "")), state=str(payload.get("state", "")),
                action=str(payload.get("job_action", "")), since_seconds=payload.get("since_seconds", 0),
                limit=payload.get("limit", 50), offset=payload.get("offset", 0),
                sort=payload.get("sort", "created_at"), descending=payload.get("descending", True),
            )); return
        if action == "status":
            send_async_job_response(services_module.APP.async_jobs.status(job_id)); return
        if action == "wait":
            raw_timeout = payload.get("timeout_seconds", 90)
            if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float, str)):
                self._send(400, {
                    "success": False,
                    "error": "timeout_seconds must be a finite number",
                    "terminal": True,
                    "retryable": False,
                }); return
            try:
                timeout_seconds = float(raw_timeout)
            except (OverflowError, TypeError, ValueError):
                self._send(400, {
                    "success": False,
                    "error": "timeout_seconds must be a finite number",
                    "terminal": True,
                    "retryable": False,
                }); return
            if not services_module.math.isfinite(timeout_seconds) or timeout_seconds < 0:
                self._send(400, {
                    "success": False,
                    "error": "timeout_seconds must be a finite number",
                    "terminal": True,
                    "retryable": False,
                }); return
            send_async_job_response(services_module.APP.async_jobs.wait(job_id, timeout_seconds)); return
        if action == "result":
            diagnostic_result = getattr(services_module.APP.async_jobs, "diagnostic_result", None)
            if (
                not services_module.detailed_diagnostics_enabled(getattr(services_module.APP, "config", {}), store=getattr(services_module.APP, "debug_traces", None))
                and callable(diagnostic_result)
                and diagnostic_result(job_id=str(payload.get("job_id", ""))) is True
            ):
                self._send(409, services_module.diagnostics_disabled_response())
                return
            send_async_job_response(services_module.APP.async_jobs.result(job_id)); return
        if action == "cancel":
            send_async_job_response(services_module.APP.async_jobs.cancel(job_id)); return
        if action == "retry":
            if set(payload) != {"action", "job_id", "root"}:
                self._send(400, {"success": False, "error": "safe retry accepts only job_id and root", "terminal": True, "retryable": False}); return
            root = payload.get("root")
            if not isinstance(root, str):
                self._send(400, {"success": False, "error": "retry root must be a string", "terminal": True, "retryable": False}); return
            send_async_job_response(services_module.APP.async_jobs.retry(job_id, root)); return
        self._send(400, {"success": False, "error": "unknown async job action", "terminal": True, "retryable": False}); return

    def _handle_post_db_query(self, payload: Any) -> None:
        db_name = str(payload.get("db", "agent_state"))
        sql_q = str(payload.get("query", "SELECT name FROM sqlite_master WHERE type='table'"))
        self._send(200, self._handle_db_query(db_name, sql_q))

    def _handle_post_telemetry_timeline(self, payload: Any) -> None:
        limit = payload.get("limit", 100) if isinstance(payload, dict) else 100
        before_id = payload.get("before_id") if isinstance(payload, dict) else None
        event_type = payload.get("event_type") if isinstance(payload, dict) else None
        search = payload.get("search") if isinstance(payload, dict) else None
        try:
            page = services_module.APP.telemetry.get_timeline_page(
                limit, before_id=before_id, event_type=event_type, search=search,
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
            })
            return
        self._send(200, {"success": True, **page})

    def _handle_post_repository_analysis(
        self, payload: Any, *, route_ids: tuple[str, ...] = ()
    ) -> None:
        services_module.handle_post_repository_analysis(
            self, payload, route_ids, services_module.APP,
            invoke_cancellable_request=services_module._invoke_cancellable_request,
            active_delegates=services_module._ACTIVE_DELEGATES,
        )

    def _async_delivery(self, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        """Convert eligible long foreground work into an existing durable job when requested."""
        if path == "/api/chat/completions":
            return None
        if path == "/api/reason":
            # The direct HTTP contract is identical for sync, async and auto.
            # Do not let delivery normalization invent task input or queue it.
            from .service_delegation import reason_request_error

            error = reason_request_error(payload)
            if error is not None:
                return error["status_code"], error
        if services_module.APP is None:
            return None
        action_by_path = HTTP_DELIVERY_ACTIONS
        job_action = action_by_path.get(path)
        if not job_action:
            return None
        docset_name = None
        if path == "/api/rag/docset/index":
            name = payload.get("name")
            if not isinstance(name, str) or not name.strip():
                return 400, {"success": False, "error": "docset name is required",
                             "terminal": True, "retryable": False}
            docset_name = name.strip().lower().replace(" ", "_")
        if bool(payload.get("conversation", False)):
            if str(payload.get("delivery", "sync")).strip().lower() != "sync":
                return 400, {"success": False, "error": "conversations require delivery=sync", "terminal": True, "retryable": False}
            return None
        try:
            default_delivery = default_http_delivery(path, payload)
            delivery = str(payload.get("delivery", default_delivery))
            if path == "/api/review/diff" and delivery.strip().lower() == "auto" and default_delivery == "sync":
                # AST review has no model work or durable queue requirement.
                delivery = "sync"
            default_budget_ms = (
                20_000 if job_action in {"review", "review_diff"}
                else 30_000 if job_action == "rag_index" else 0
            )
            raw_budget = payload.get("latency_budget_ms")
            budget_ms = measured_duration_ms(default_budget_ms if raw_budget is None else raw_budget)
            if budget_ms is None:
                raise ValueError("latency_budget_ms must be a finite nonnegative number")
            default_queue_limit = (
                getattr(services_module.APP, "config", {}).get("review", {}).get("max_queue_age_ms", 30_000)
                if job_action in {"review", "review_diff"} else 0
            )
            raw_queue_limit = payload.get("max_queue_age_ms")
            max_queue_age_ms = measured_duration_ms(default_queue_limit if raw_queue_limit is None else raw_queue_limit)
            if max_queue_age_ms is None:
                raise ValueError("max_queue_age_ms must be a finite nonnegative number")
            # History only informs an automatic choice with a latency budget.
            # Explicit delivery must not wait for the telemetry writer.
            automatic = delivery.strip().lower() == "auto" and budget_ms > 0
            estimate = {}
            if automatic:
                try:
                    history = services_module.APP.telemetry.http_latency_estimate(path)
                    if isinstance(history, Mapping):
                        estimate = history
                except Exception:
                    # Missing optional history uses the endpoint's cold-start policy.
                    pass
            samples = measured_samples(estimate.get("samples")) or 0
            queue_age_ms = measured_duration_ms(payload.get("queue_age_ms", estimate.get("queue_age_ms")))
            if payload.get("queue_age_ms") is not None and queue_age_ms is None:
                raise ValueError("queue_age_ms must be a finite nonnegative number")
            decision = services_module.decide_delivery(
                delivery, latency_budget_ms=budget_ms,
                observed_p95_ms=estimate.get("p95_duration_ms"), samples=estimate.get("samples"),
                observed_p99_ms=estimate.get("p99_duration_ms"),
                queue_age_ms=queue_age_ms, max_queue_age_ms=max_queue_age_ms,
            )
            if automatic and decision["mode"] != "bypass":
                if job_action == "rag_index" and samples < 10:
                    decision = {"mode": "async", "reason": "cold_start_rag_index"}
                elif job_action in {"review", "review_diff"} and samples < 5:
                    decision = {"mode": "async", "reason": f"cold_start_{job_action}"}
        except (TypeError, ValueError) as exc:
            return 400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}
        if decision["mode"] == "bypass":
            return 503, {
                "success": False,
                "terminal": True,
                "retryable": False,
                "error": "queue age exceeded delivery budget",
                "delivery": decision,
                "next_action": "retry_with_bounded_sync_or_inspect_existing_job",
            }
        if decision["mode"] != "async":
            return None
        job_payload = dict(payload)
        job_payload.pop("delivery", None); job_payload.pop("latency_budget_ms", None)
        if docset_name is not None:
            job_payload.pop("name", None)
            job_payload["workspace"] = f"docset:{docset_name}"
        if job_action == "reason":
            job_payload["task"] = job_payload["problem"]
        elif job_action == "review":
            job_payload["task"] = str(job_payload.get("instructions", job_payload.get("task", "Report actionable defects only.")))
            job_payload["context"] = str(job_payload.get("code", job_payload.get("context", "")))
        elif job_action == "second_opinion":
            job_payload["task"] = str(job_payload.get("question", job_payload.get("task", "")))
        elif job_action == "compress":
            job_payload["task"] = str(job_payload.get("instruction", job_payload.get("task", "Compress while preserving facts.")))
            job_payload["context"] = str(job_payload.get("text", job_payload.get("context", "")))
        elif job_action == "route":
            job_payload["task"] = str(job_payload.get("query", job_payload.get("task", "")))
            job_payload["context"] = str(job_payload.get("text", job_payload.get("context", "")))
        elif job_action == "review_diff":
            job_payload["_async_job"] = True
        result = services_module.APP.async_jobs.submit(job_action, job_payload)
        status_code = services_module._async_job_http_status(result)
        if status_code != 200 and isinstance(result, dict):
            result = {**result, "status_code": status_code}
        if isinstance(result, dict):
            result["delivery"] = decision
        trace_store = getattr(services_module.APP, "debug_traces", None)
        api_trace_id = str(getattr(self, "_debug_trace_id", "") or "")
        if trace_store is not None and api_trace_id and isinstance(result, dict):
            outcome = async_admission_outcome(result)
            event = "async_job_submitted" if outcome == "accepted" else "async_job_" + outcome
            detail = {"delivery": decision, "state": result.get("state", "")}
            try:
                if outcome != "rejected" and result.get("job_id"):
                    detail.update(job_id=result["job_id"], trace_id=result.get("trace_id", ""))
                    trace_store.link(api_trace_id, async_job_id=str(result["job_id"]))
                trace_store.event(api_trace_id, event, detail)
            except Exception:
                # Admission is already committed. A diagnostic write cannot undo it.
                pass
        return status_code, result

    def _send_database_locked(self) -> None:
        mutation = str(getattr(self, "command", "GET")).upper() not in {"GET", "HEAD", "OPTIONS"}
        response = {
            "success": False,
            "degraded": True,
            "error": "database_locked",
            "error_code": "database_locked",
            "status_code": 503,
            "terminal": mutation,
            "retryable": not mutation,
            "outcome_unknown": mutation,
        }
        self._send(503, response)

    def _send(
        self, status: int, data: Any, *, headers: Mapping[str, str] | None = None,
        raw_body: bytes | None = None, content_type: str = "application/json; charset=utf-8",
    ) -> None:
        response_path = services_module.urlparse(str(getattr(self, "path", ""))).path
        if (
            isinstance(status, int)
            and not isinstance(status, bool)
            and 200 <= status < 300
            and isinstance(data, dict)
            and data.get("success") is False
            and response_path not in {"/api/status", "/api/live/status"}
            and not (response_path == "/api/work-orders" and isinstance(data.get("work_id"), str)
                     and data.get("status") in {"failed", "cancelled", "needs_agent", "partial", "finalizing"})
            and not (response_path == "/api/search" and services_module.search_execution_stopped(data))
            and not (response_path == "/api/delegate/batch" and data.get("partial") is True
                     and isinstance(data.get("results"), list))
            and not (response_path == "/api/benchmark" and data.get("partial") is True
                     and data.get("error_code") == "benchmark_partial_failure")
        ):
            status, data = services_module._api_result_http_response(data)
        execution_started = getattr(self, "_handler_execution_started", None)
        if getattr(self, "_admin_action", ""):
            # Record the operation outcome when possible; telemetry failure must not
            # rewrite a known handler result or make an ordinary mutation unusable.
            self._audit_admin_result(status)
        if status >= 400:
            data = services_module.normalize_transport_error(status, data)
        if (
            status == 413
            and isinstance(data, dict)
            and data.get("error") == "checkpoint_response_budget_too_small"
        ):
            data = {**data, "error_code": "response_budget_too_small"}
        request_headers = getattr(self, "headers", None)
        response_request_id = getattr(self, "_trace_request_id", "")
        if not response_request_id and hasattr(request_headers, "get"):
            response_request_id = request_headers.get("X-LocalAI-Request-ID", "")
        if (
            isinstance(data, dict)
            and "request_id" not in data
            and isinstance(response_request_id, str)
            and 1 <= len(response_request_id) <= 128
            and response_request_id.isascii()
            and all(0x21 <= ord(char) <= 0x7E for char in response_request_id)
        ):
            data = {**data, "request_id": response_request_id}
        request_id = getattr(self, "_journal_request_id", None)
        if request_id and isinstance(data, dict):
            data = dict(data)
            data.setdefault("request_id", request_id)
        if request_id and services_module.APP is not None and not getattr(self, "_journal_finished", False):
            try:
                success = services_module._journal_outcome_success(status, data)
                detail = "" if success else str(data.get("error", "request failed")) if isinstance(data, dict) else "request failed"
                services_module.APP.recovery.finish(request_id, success, detail, status_code=status, response=data)
                self._journal_finished = True
            except ValueError:
                # A durable outcome already exists or this handler never owned
                # the request. Do not send a contradictory success response.
                status = 409
                raw_body = None
                headers = None
                content_type = "application/json; charset=utf-8"
                data = {
                    "success": False, "error": "request completion conflicts with the recorded outcome",
                    "request_id": request_id, "status_code": 409, "outcome_unknown": True,
                    "terminal": True, "retryable": False,
                }
                self._journal_finished = True
            except Exception:
                pass
        serialization_started = services_module.time.perf_counter()
        exec_ms = (
            max(0.0, (serialization_started - execution_started) * 1000.0)
            if isinstance(execution_started, (int, float))
            else None
        )
        # Keep the canonical result for the journal, local trace and aggregate
        # telemetry. Only the wire projection drops internal observations.
        aggregate_report = response_path in {"/api/metrics", "/api/telemetry/report"}
        config = getattr(services_module.APP, "config", {})
        explicit_detail_request = response_path.startswith("/api/debug-traces") or aggregate_report
        projection_fields = ("request_id",) if response_path == "/api/recovery-journal" else None
        if response_path == "/api/git/diff":
            projection_fields = ("diff_sha256", "stats_complete", "paths_complete", "comparison", "rev1", "rev2", "resolved_rev1", "resolved_rev2")
        if response_path == "/api/review/diff":
            projection_fields = ("review_source_sha256",)
        if response_path == "/api/live/status":
            query = services_module.parse_qs(services_module.urlparse(str(getattr(self, "path", ""))).query)
            explicit_detail_request = explicit_detail_request or any(
                value.strip().lower() in {"0", "false", "no"}
                for value in query.get("light", []) if isinstance(value, str)
            )
        detail_enabled = (
            services_module.detailed_diagnostics_enabled(
                config, store=getattr(services_module.APP, "debug_traces", None),
            )
            if explicit_detail_request
            else (
                services_module.detailed_diagnostics_enabled(
                    config, store=getattr(services_module.APP, "debug_traces", None),
                )
                or services_module.agent_diagnostics_enabled(config, {})
            )
        )
        budget_enabled = services_module.agent_response_budget_enabled(
            {"response_profile": getattr(self, "_agent_response_profile", "")}, detail_enabled,
        )
        wire_data = (
            services_module.project_status_response(data, enabled=detail_enabled, include_response_budget=budget_enabled)
            if response_path in {"/api/status", "/api/live/status"}
            else services_module.project_pubsub_poll_response(data, enabled=detail_enabled, include_response_budget=budget_enabled) if response_path == "/api/coord/pubsub_poll"
            else services_module.project_wait_event_response(data, enabled=detail_enabled, include_response_budget=budget_enabled) if response_path == "/api/coord/wait_for_event"
            else services_module.project_aggregate_response(data, enabled=detail_enabled, include_response_budget=budget_enabled) if aggregate_report
            else services_module.project_agent_response(
                data, enabled=detail_enabled, extra_fields=projection_fields,
                include_response_budget=budget_enabled,
                authorized_opencode_goal_binding=getattr(self, "_authorized_opencode_goal_binding", None),
            )
        )
        if isinstance(wire_data, dict) and "returned_tokens" in (wire_data.get("response_budget") or {}):
            wire_data = services_module._reconcile_existing_budget(wire_data) or wire_data
        if not aggregate_report:
            # Budget reconciliation reattaches internal accounting after the
            # first projection, so apply the same agent-facing policy again.
            if response_path == "/api/coord/pubsub_poll":
                wire_data = services_module.project_pubsub_poll_response(
                    wire_data, enabled=detail_enabled, include_response_budget=budget_enabled,
                )
            elif response_path == "/api/coord/wait_for_event":
                wire_data = services_module.project_wait_event_response(
                    wire_data, enabled=detail_enabled, include_response_budget=budget_enabled,
                )
            elif response_path in {"/api/status", "/api/live/status"}:
                wire_data = services_module.project_status_response(
                    wire_data, enabled=detail_enabled, include_response_budget=budget_enabled,
                )
            else:
                wire_data = services_module.project_agent_response(
                    wire_data, enabled=detail_enabled, extra_fields=projection_fields,
                    include_response_budget=budget_enabled,
                    authorized_opencode_goal_binding=getattr(self, "_authorized_opencode_goal_binding", None),
                )
        if response_path == "/api/git/diff" and isinstance(wire_data, dict) and isinstance(data, dict):
            digest = data.get("diff_sha256")
            if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                wire_data["diff_sha256"] = digest
        if (response_path == "/api/repo/structural_search" and isinstance(wire_data, dict)
                and isinstance(data, dict) and data.get("success") is True):
            from .structural_page_contract import STRUCTURAL_PAGE_FIELDS

            # These are observed search coverage/cursor fields, including
            # zero and null counts, not optional diagnostic observations.
            wire_data.update({key: data[key] for key in STRUCTURAL_PAGE_FIELDS if key in data})
        if isinstance(wire_data, dict) and isinstance(data, dict) and isinstance(data.get("request_id"), str):
            # Request identity remains protocol metadata; phase timings stay toggle-gated.
            wire_data = {**wire_data, "request_id": data["request_id"]}
        if isinstance(wire_data, dict) and "returned_tokens" in (wire_data.get("response_budget") or {}):
            wire_data = services_module._reconcile_existing_budget(wire_data) or wire_data
        body = raw_body if isinstance(raw_body, bytes) else services_module._json_bytes(wire_data)
        if (
            response_path in {"/api/search", "/api/repo/code-index"}
            and int(status) < 400
            and len(body) > services_module.MAX_HTTP_PAGE_RESPONSE_BYTES
            and isinstance(data, dict)
        ):
            page_key = "results" if response_path == "/api/search" else "symbols"
            from .search_page_metadata import exact_search_metadata
            search_metadata = exact_search_metadata(data) if page_key == "results" else {}
            data = {
                "success": False,
                "status_code": 413,
                "terminal": True,
                "retryable": False,
                "error": "requested search page exceeds the 4 MiB HTTP response limit; reduce limit or snippet size",
                "root": data.get("root"),
                "offset": data.get("offset", 0),
                "limit": data.get("limit", 24),
                "total_matches": data.get("total_matches", 0),
                "has_more": data.get("has_more", False),
                **search_metadata,
                page_key: [],
            }
            status = 413
            body = services_module._json_bytes(data)
        if (response_path == "/api/repo/api_spec" and int(status) < 400
                and len(body) > services_module.MAX_HTTP_PAGE_RESPONSE_BYTES and isinstance(data, dict)):
            data = {"success": False, "status_code": 413, "terminal": True,
                    "retryable": False, "error": "API specification response exceeds the HTTP page limit; request a smaller limit",
                    "inventory_revision": data.get("inventory_revision")}
            status = 413
            body = services_module._json_bytes(data)
        serialization_ms = max(0.0, (services_module.time.perf_counter() - serialization_started) * 1000.0)
        defer_binary_export_trace = (
            response_path == "/api/bundle/export" and isinstance(raw_body, bytes)
        )
        if not defer_binary_export_trace:
            self._finish_debug_trace(status, data)
        def record_response_telemetry(data: Any) -> None:
            if services_module.APP is not None and not getattr(self, "_telemetry_finished", False):
                try:
                    path = str(getattr(self, "_request_path", services_module.urlparse(self.path).path))
                    is_desktop_monitor_read = is_desktop_monitor_get(
                        getattr(self, "command", "GET"), path, request_headers,
                    )
                    excluded = set(services_module.APP.config.get("observability", {}).get("exclude_http_paths", []))
                    if (not is_desktop_monitor_read and path not in services_module.MONITOR_PATHS
                            and not path.startswith("/api/debug-traces/") and path not in excluded):
                        elapsed_ms = max(0.0, (services_module.time.perf_counter() - float(getattr(self, "_request_started", services_module.time.perf_counter()))) * 1000)
                        telemetry_data = dict(data) if isinstance(data, dict) else data
                        reliability_success, outcome_error_type, record_operational_error = services_module._telemetry_http_outcome(status, telemetry_data, path)
                        err = str(data.get("error", "")) if isinstance(data, dict) else ""
                        explicit_terminal = (
                            data.get("terminal")
                            if isinstance(data, dict) and type(data.get("terminal")) is bool
                            else None
                        )
                        explicit_retryable = (
                            data.get("retryable")
                            if isinstance(data, dict) and type(data.get("retryable")) is bool
                            else None
                        )
                        evidence = data.get("evidence", []) if isinstance(data, dict) else []
                        canonical = data.get("canonical", {}) if isinstance(data, dict) and isinstance(data.get("canonical"), dict) else {}
                        canonical_route = canonical.get("route", {}) if isinstance(canonical.get("route"), dict) else {}
                        pipeline = data.get("pipeline", {}) if isinstance(data, dict) and isinstance(data.get("pipeline"), dict) else {}
                        repo_context = data.get("repo_context", {}) if isinstance(data, dict) and isinstance(data.get("repo_context"), dict) else {}
                        repo_evidence = repo_context.get("evidence", []) if isinstance(repo_context.get("evidence"), list) else []
                        stages = pipeline.get("stages", []) if isinstance(pipeline.get("stages"), list) else []
                        phase_latency = services_module._response_phase_latency(data)
                        req_root = getattr(self, "_request_root", "") or (data.get("root") if isinstance(data, dict) else "")
                        retrieval_execution = data.get("retrieval_execution") if isinstance(data, dict) else None
                        retrieval_retry = {}
                        if (path == "/api/rag/search" and isinstance(retrieval_execution, dict)
                                and retrieval_execution.get("scope") == "uncached_retrieval"
                                and retrieval_execution.get("retry_count_measured") is True
                                and type(retrieval_execution.get("retry_count")) is int
                                and retrieval_execution["retry_count"] >= 0):
                            retrieval_retry = {"retry_count": retrieval_execution["retry_count"]}
                        services_module.APP.telemetry.record_http(
                            **retrieval_retry,
                            agent=self._agent(),
                            request_id=str(getattr(self, "_trace_request_id", "")),
                            trace_id=str(getattr(self, "_trace_id", "")),
                            debug_trace_id=str(getattr(self, "_debug_trace_id", "")),
                            action=path,
                            stage=http_delivery_stage(
                                path, getattr(self, "command", "GET"), status, data,
                                journal_replay=getattr(self, "_journal_replay", False),
                            ),
                            duration_ms=elapsed_ms,
                            success=reliability_success,
                            status_code=status,
                            response_bytes=len(body),
                            model=str(data.get("model", "")) if isinstance(data, dict) else "",
                            **http_cache_observation(data),
                            preprocessed_hit=bool(data.get("preprocessed_hit", False)) if isinstance(data, dict) else False,
                            fallback_used=bool(data.get("fallback_used", False)) if isinstance(data, dict) else False,
                            degraded=bool(data.get("stale_fallback", False) or data.get("degraded", False)) if isinstance(data, dict) else False,
                            route=(">".join(str(x) for x in stages) if stages else str(data.get("strategy", data.get("route", ""))))[:120] if isinstance(data, dict) else "",
                            task_type=str(canonical_route.get("task_type", ""))[:80],
                            complexity=str(canonical_route.get("complexity", ""))[:40],
                            evidence_count=(len(repo_evidence) if repo_evidence else (len(evidence) if isinstance(evidence, list) else 0)),
                            error_type=outcome_error_type,
                            terminal=explicit_terminal,
                            retryable=explicit_retryable,
                            queue_wait_ms=phase_latency.get("queue_wait_ms"),
                            service_ms=phase_latency.get("service_ms"),
                            db_wait_ms=phase_latency.get("db_wait_ms"),
                            exec_ms=exec_ms,
                            serialization_ms=serialization_ms,
                            root=str(req_root or ""),
                        )
                        request_evaluation = getattr(self, "_request_evaluation", None)
                        if reliability_success and request_evaluation is not None:
                            services_module.APP.telemetry.record_request_evaluation(request_evaluation, duration_ms=elapsed_ms)
                        if 500 <= status < 600 and not err.strip():
                            err = f"HTTP {status}"
                        if record_operational_error and err:
                            error_code = "application_error" if outcome_error_type == "application_error" else "http_request_failed"
                            if (
                                outcome_error_type == "http_error"
                                and path == response_path == "/api/code/batch_replace"
                                and getattr(self, "command", "GET") == "POST"
                            ):
                                from .telemetry import _batch_replace_prewrite_error

                                classified = _batch_replace_prewrite_error(status, data)
                                if classified is not None:
                                    error_code, err = classified
                            error_retryable = (
                                explicit_retryable
                                if explicit_retryable is not None
                                else status in {429, 500, 502, 503, 504}
                            )
                            services_module.APP.telemetry.record_error("http", path, err, request_id=str(getattr(self, "_trace_request_id", "")), agent=self._agent(), error_type_override=outcome_error_type, error_code_override=error_code, retryable=error_retryable)
                        if services_module.APP is not None and getattr(services_module.APP, "endpoint_stats", None) is not None:
                            try:
                                services_module.APP.endpoint_stats.record_call(
                                    item_type="endpoint",
                                    item_name=path,
                                    duration_ms=elapsed_ms,
                                    success=reliability_success,
                                    root=str(req_root or ""),
                                )
                            except Exception:
                                pass
                    self._telemetry_finished = True
                except Exception:
                    pass

        if not defer_binary_export_trace:
            record_response_telemetry(data)
        server_write_status = "not_attempted"
        try:
            if status == 200 and str(getattr(self, "command", "GET")).upper() == "GET":
                etag = f'"{services_module.hashlib.md5(body).hexdigest()}"'
                req_headers = getattr(self, "headers", None)
                if_none_match = req_headers.get("If-None-Match") if hasattr(req_headers, "get") else None
                if if_none_match and if_none_match.strip() == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Connection", "close")
                    self._common_headers()
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(status)
                self.send_header("ETag", etag)
            else:
                self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Connection", "close")
            self._common_headers()
            for name, value in (headers or {}).items():
                self.send_header(str(name), str(value))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            written = self.wfile.write(body)
            if defer_binary_export_trace:
                server_write_status = (
                    "completed"
                    if isinstance(written, int) and not isinstance(written, bool) and written == len(body)
                    else "partial"
                    if isinstance(written, int) and not isinstance(written, bool)
                    else "unknown"
                )
        except OSError as exc:
            if defer_binary_export_trace:
                server_write_status = (
                    "interrupted"
                    if services_module._is_client_disconnect(exc)
                    else "failed"
                )
            if not services_module._is_client_disconnect(exc):
                raise
        except Exception:
            if defer_binary_export_trace:
                server_write_status = "failed"
            raise
        finally:
            self.close_connection = True
            if defer_binary_export_trace:
                trace_data = dict(data) if isinstance(data, dict) else {}
                trace_data["server_write_status"] = server_write_status
                record_response_telemetry(trace_data)
                self._finish_debug_trace(status, trace_data)
            if not getattr(self, "_debug_trace_finished", False):
                self._finish_debug_trace(status, data)
            self._close_trace_context()

    def _send_journal_replay(self, status: int, response: Any) -> None:
        # A hold receipt is a live capability. A historical acknowledgement
        # cannot establish that its admission hold still belongs to the caller.
        if (str(getattr(self, "path", "")).partition("?")[0] == "/api/preprocess"
                and isinstance(response, dict) and response.get("held") is True and "hold_id" in response):
            pre = getattr(services_module.APP, "preprocessor", None)
            hold = getattr(pre, "background_admission_hold", None)
            check = getattr(hold, "owned_status", None)
            if not callable(check):
                self._send(503, {"success": False, "error_code": "background_hold_status_unavailable",
                                 "terminal": True, "retryable": False})
                return
            owned = check(response["hold_id"])
            if owned is None:
                self._send(409, {"success": False, "error_code": "background_hold_no_longer_owned",
                                 "terminal": True, "retryable": False})
                return
            response = {**response, **owned}
        # Other responses remain the stored transport acknowledgement.
        self._journal_replay = True
        try:
            self._send(status, response)
        finally:
            self._journal_replay = False

    def _claim_recovery(self, path: str, payload: Any) -> bool:
        if path == "/api/recovery-journal":
            return True
        if services_module.APP is None:
            return True
        recovery = getattr(services_module.APP, "recovery", None)
        if recovery is None or not callable(getattr(recovery, "begin", None)):
            return True
        request_id = str(getattr(self, "_trace_request_id", ""))
        self._journal_request_id = request_id
        self._journal_finished = False
        try:
            claim = recovery.begin(
                request_id,
                action=path,
                payload=payload,
            )
        except Exception as exc:
            self._journal_finished = True
            self._send(503, services_module._recovery_claim_failure_response(recovery, exc))
            return False

        if not isinstance(claim, services_module.Mapping):
            self._journal_finished = True
            self._send(503, services_module._recovery_claim_failure_response(recovery, invalid_claim=True))
            return False
        if claim.get("claimed"):
            return True

        self._journal_finished = True
        state = str(claim.get("state", ""))
        if state == "conflict":
            self._send(409, {"success": False, "error": claim.get("error", "request id conflict"), "terminal": True})
            return False
        if state in {"done", "failed"} and claim.get("response") is not None:
            status = int(claim.get("status_code") or (200 if state == "done" else 500))
            self._send_journal_replay(status, claim["response"])
            return False
        if state == "running":
            app_cfg = getattr(services_module.APP, "config", None) if services_module.APP is not None else None
            singleflight_timeout = (
                app_cfg.get("resilience", {}).get("singleflight_wait_timeout_seconds", 1.0)
                if isinstance(app_cfg, dict) else 1.0
            )
            wait_seconds = min(
                2.0,
                max(0.05, float(singleflight_timeout)),
            )
            try:
                replay = services_module.APP.recovery.wait_for(
                    request_id,
                    action=path,
                    timeout_seconds=wait_seconds,
                    payload_fingerprint=services_module.APP.recovery.fingerprint_payload(payload),
                )
            except Exception:
                self._send(409, {
                    "success": False,
                    "error": "request outcome is unknown; mutation was not replayed",
                    "status_code": 409,
                    "terminal": True,
                    "retryable": False,
                    "outcome_unknown": True,
                    "request_id": request_id,
                })
                return False
            if replay and replay.get("state") in {"done", "failed"} and replay.get("response") is not None:
                status = int(replay.get("status_code") or (200 if replay.get("state") == "done" else 500))
                self._send_journal_replay(status, replay["response"])
                return False
            if replay and replay.get("outcome_unknown"):
                self._send(409, {
                    "success": False,
                    "error": "request outcome is unknown; mutation was not replayed",
                    "terminal": True,
                    "retryable": False,
                    "outcome_unknown": True,
                })
                return False
            self._send(409, {
                "success": False,
                "error": "request with this id is already running",
                "retryable": False,
                "in_progress": True,
                "waited_seconds": wait_seconds,
            })
            return False
        if claim.get("outcome_unknown") or state == "abandoned":
            self._send(409, {
                "success": False,
                "error": "request outcome is unknown; mutation was not replayed",
                "terminal": True,
                "retryable": False,
                "outcome_unknown": True,
            })
            return False
        self._send(409, {"success": False, "error": "request journal returned an invalid state", "terminal": True})
        return False

    def _handle_post_artifact_get(self, payload: dict[str, Any]) -> None:
        def send_result(result: dict[str, Any]) -> None:
            error = result.get("error")
            if (result.get("success") is False and isinstance(error, str)
                    and error.split(";", 1)[0] == "artifact not found or expired"):
                self._send(404, {**result, "terminal": True, "retryable": False})
            else:
                self._send(200, result)

        allowed_fields = {"artifact_id", "offset", "max_chars", "section", "binary", "metadata_only", "slices"}
        if not isinstance(payload, dict) or set(payload) - allowed_fields:
            self._send(400, {"success": False, "error": "artifact request contains unsupported fields", "terminal": True, "retryable": False})
            return
        artifact_id = payload.get("artifact_id", "")
        offset = payload.get("offset", 0)
        max_chars = payload.get("max_chars", 6000)
        section = payload.get("section", "")
        binary = payload.get("binary", False)
        metadata_only = payload.get("metadata_only", False)
        if not isinstance(artifact_id, str) or not artifact_id:
            self._send(400, {"success": False, "error": "artifact_id must be a non-empty string", "terminal": True, "retryable": False})
            return
        if not services_module.detailed_diagnostics_enabled(getattr(services_module.APP, "config", {}), store=getattr(services_module.APP, "debug_traces", None)):
            kind_reader = getattr(services_module.APP.artifacts, "kind", None)
            kind = kind_reader(artifact_id) if callable(kind_reader) else None
            diagnostic_result = getattr(getattr(services_module.APP, "async_jobs", None), "diagnostic_result", None)
            retained_async_detail = kind == "async-job" and (
                not callable(diagnostic_result) or diagnostic_result(artifact_id=artifact_id) is not False
            )
            if kind == "diagnostic-async-job" or retained_async_detail:
                self._send(409, services_module.diagnostics_disabled_response())
                return
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            self._send(400, {"success": False, "error": "offset must be a non-negative integer", "terminal": True, "retryable": False})
            return
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 1 <= max_chars <= 50_000:
            self._send(400, {"success": False, "error": "max_chars must be between 1 and 50000", "terminal": True, "retryable": False})
            return
        if not isinstance(section, str) or len(section) > 512:
            self._send(400, {"success": False, "error": "section must be a string of at most 512 characters", "terminal": True, "retryable": False})
            return
        if not isinstance(binary, bool):
            self._send(400, {"success": False, "error": "binary must be a boolean", "terminal": True, "retryable": False})
            return
        if not isinstance(metadata_only, bool) or (metadata_only and not binary):
            self._send(400, {"success": False, "error": "metadata_only requires binary=true", "terminal": True, "retryable": False})
            return
        if "slices" in payload and not isinstance(payload["slices"], list):
            self._send(400, {"success": False, "error": "slices must be an array", "terminal": True, "retryable": False})
            return
        slices = payload.get("slices")
        if slices is not None:
            if binary or set(payload) - {"artifact_id", "slices", "binary"}:
                self._send(400, {"success": False, "error": "multi-slice retrieval accepts only artifact_id, slices, and binary=false", "terminal": True, "retryable": False})
                return
            if not 1 <= len(slices) <= 16:
                self._send(400, {"success": False, "error": "slices must contain 1 to 16 ranges", "terminal": True, "retryable": False})
                return
            requested = 0
            for item in slices:
                if not isinstance(item, dict) or set(item) != {"offset", "max_chars"}:
                    self._send(400, {"success": False, "error": "each slice must contain only offset and max_chars", "terminal": True, "retryable": False})
                    return
                item_offset, item_max = item["offset"], item["max_chars"]
                if isinstance(item_offset, bool) or not isinstance(item_offset, int) or item_offset < 0:
                    self._send(400, {"success": False, "error": "slice offset must be a non-negative integer", "terminal": True, "retryable": False})
                    return
                if isinstance(item_max, bool) or not isinstance(item_max, int) or not 1 <= item_max <= 50_000:
                    self._send(400, {"success": False, "error": "slice max_chars must be between 1 and 50000", "terminal": True, "retryable": False})
                    return
                requested += item_max
                if requested > 50_000:
                    self._send(400, {"success": False, "error": "combined slice max_chars cannot exceed 50000", "terminal": True, "retryable": False})
                    return
            send_result(services_module.APP.artifacts.get_slices(artifact_id, slices=slices))
            return
        if binary:
            if section:
                self._send(400, {"success": False, "error": "section is not valid for binary retrieval", "terminal": True, "retryable": False})
                return
            if metadata_only:
                send_result(services_module.APP.artifacts.get_binary_metadata(artifact_id))
                return
            send_result(services_module.APP.artifacts.get_binary(artifact_id))
            return
        send_result(services_module.APP.artifacts.get(
            artifact_id,
            offset=offset,
            max_chars=max_chars,
            section=section,
        ))

    def _handle_post_artifact_list(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            self._send(400, {"success": False, "error": "artifact list accepts only limit", "terminal": True, "retryable": False})
            return
        if "kind" not in payload:
            if set(payload) - {"limit"}:
                self._send(400, {"success": False, "error": "artifact list accepts only limit", "terminal": True, "retryable": False})
                return
            limit = payload.get("limit", 20)
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                self._send(400, {"success": False, "error": "limit must be a positive integer", "terminal": True, "retryable": False})
                return
            self._send(200, {"success": True, "artifacts": services_module.APP.artifacts.list(limit=limit)})
            return
        if set(payload) - {"kind", "limit", "cursor"} or payload.get("kind") != "frontend-review-bundle":
            self._send(400, {"success": False, "error": "targeted artifact list supports only frontend-review-bundle", "terminal": True, "retryable": False})
            return
        limit = payload.get("limit", 20)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            self._send(400, {"success": False, "error": "targeted artifact list limit must be an integer from 1 to 100", "terminal": True, "retryable": False})
            return
        try:
            result = services_module.APP.artifacts.list_review_bundles(limit=limit, cursor=payload.get("cursor"))
        except (TypeError, ValueError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False})
            return
        self._send(200, {"success": True, **result})

    def _handle_post_lease_claim(self, payload: dict[str, Any]) -> None:
        allowed_fields = {"owner", "root", "paths", "ttl_seconds", "purpose", "coordination_id"}
        if not isinstance(payload, dict) or set(payload) - allowed_fields:
            self._send(400, {"success": False, "error": "lease claim contains unsupported fields", "terminal": True, "retryable": False})
            return
        root = payload.get("root")
        owner = payload.get("owner")
        paths = payload.get("paths", [])
        ttl_seconds = payload.get("ttl_seconds", 900)
        purpose = payload.get("purpose", "agent edit")
        if not isinstance(root, str) or not root.strip() or "\x00" in root:
            self._send(400, {"success": False, "error": "root must be a non-empty string", "terminal": True, "retryable": False})
            return
        if not isinstance(paths, list) or any(not isinstance(path, str) or not path.strip() or "\x00" in path for path in paths):
            self._send(400, {"success": False, "error": "paths must be an array of non-empty strings", "terminal": True, "retryable": False})
            return
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 1:
            self._send(400, {"success": False, "error": "ttl_seconds must be a positive integer", "terminal": True, "retryable": False})
            return
        if not isinstance(purpose, str) or "\x00" in purpose:
            self._send(400, {"success": False, "error": "purpose must be a string", "terminal": True, "retryable": False})
            return
        if not isinstance(owner, str) or not owner or owner != owner.strip() or "\x00" in owner:
            self._send(400, {"success": False, "error": "owner must identify the actual writer", "terminal": True, "retryable": False})
            return
        root = self._bind_root(root)
        if root is None:
            return
        coordination_id = services_module._lease_coordination_id(root)
        if "coordination_id" in payload and payload["coordination_id"] != coordination_id:
            self._send(400, {"success": False, "error": "coordination_id conflicts with repository", "terminal": True, "retryable": False})
            return
        result = services_module.APP.leases.claim_batch(
            owner=owner, root=root, paths=paths, ttl_seconds=ttl_seconds, purpose=purpose, coordination_id=coordination_id,
        )
        status = 200
        if not isinstance(result, dict) or result.get("success") is not True:
            status = 409 if isinstance(result, dict) and (
                result.get("deadlock") is True or bool(result.get("conflicts"))
            ) else 400
            if isinstance(result, dict):
                result.setdefault("status_code", status)
        self._send(status, result)

    def _handle_post_lease_release(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or set(payload) != {"owner", "lease_id"}:
            self._send(400, {"success": False, "error": "lease release requires owner and lease_id", "terminal": True, "retryable": False})
            return
        lease_id = payload["lease_id"]
        if not isinstance(lease_id, str) or not lease_id.strip() or "\x00" in lease_id:
            self._send(400, {"success": False, "error": "lease_id must be a non-empty string", "terminal": True, "retryable": False})
            return
        owner = payload["owner"]
        if not isinstance(owner, str) or not owner or owner != owner.strip() or "\x00" in owner:
            self._send(400, {"success": False, "error": "owner must identify the actual writer", "terminal": True, "retryable": False})
            return
        self._send(200, services_module.APP.leases.release(owner=owner, lease_id=lease_id))

    def _handle_post_lease_renew(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or "owner" not in payload or set(payload) - {"owner", "lease_id", "ttl_seconds"}:
            self._send(400, {"success": False, "error": "lease renewal contains unsupported fields", "terminal": True, "retryable": False})
            return
        lease_id = payload.get("lease_id")
        ttl_seconds = payload.get("ttl_seconds", 900)
        if not isinstance(lease_id, str) or not lease_id.strip() or "\x00" in lease_id:
            self._send(400, {"success": False, "error": "lease_id must be a non-empty string", "terminal": True, "retryable": False})
            return
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 1:
            self._send(400, {"success": False, "error": "ttl_seconds must be a positive integer", "terminal": True, "retryable": False})
            return
        owner = payload["owner"]
        if not isinstance(owner, str) or not owner or owner != owner.strip() or "\x00" in owner:
            self._send(400, {"success": False, "error": "owner must identify the actual writer", "terminal": True, "retryable": False})
            return
        self._send(200, services_module.APP.leases.renew(owner=owner, lease_id=lease_id, ttl_seconds=ttl_seconds))

    @staticmethod
    def _context_retrieval_mode(payload: Mapping[str, Any]) -> str | None:
        raw_mode = payload.get("mode", "adaptive")
        return raw_mode if isinstance(raw_mode, str) and raw_mode in {"adaptive", "fast"} else None

    def _send_service_result(self, result: Any) -> None:
        status = result.get("status_code", 200) if isinstance(result, dict) else 200
        # Preserve every valid failure status, including root/path denial (403).
        # Never let bool, string or out-of-range payload values set an HTTP code.
        http_status = status if type(status) is int and 400 <= status <= 599 else 200
        self._send(http_status, result)

