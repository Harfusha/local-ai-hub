from __future__ import annotations

from typing import Any

from .agent_blackboard import scoped_board_id
from .repo_plan.schema_validation import RepoPlanValidationError


def _canonical_project_incidents(
    root: str, query: str = "", limit: int = 100, *, resolved: bool | None = None,
) -> list[dict[str, Any]]:
    from .repo_knowledge import RepoKnowledgeStore
    from .repo_project_incidents import list_project_incidents

    incidents = list_project_incidents(root)
    if not incidents:
        return []
    store = RepoKnowledgeStore(root, read_only=True)
    manifest, _ = store.manifest()
    normalized_query = query.casefold().strip()
    results: list[dict[str, Any]] = []
    for record in incidents:
        if record.get("project_id") != manifest.get("project_id"):
            continue
        payload = record.get("payload", {})
        if resolved is not None and payload.get("resolved") is not resolved:
            continue
        searchable = " ".join(str(payload.get(field, "")) for field in (
            "error_class", "redacted_message", "root_cause", "verified_fix",
        ))
        if normalized_query and normalized_query not in searchable.casefold():
            continue
        results.append({
            "incident_id": record.get("id"), "project_id": record.get("project_id"),
            **payload, "provenance": record.get("provenance", {}),
            "freshness": store.get("incident", str(record.get("id", "")), verify_sources=False).get("freshness", "unknown"),
        })
        if len(results) >= max(1, min(100, limit)):
            break
    return results


def _completion_obligation_page(payload: dict[str, Any]) -> tuple[int, int]:
    from .verified_execution import MAX_PREVIEW

    offset = payload.get("obligation_offset", 0)
    limit = payload.get("obligation_limit", MAX_PREVIEW)
    if (type(offset) is not int or not 0 <= offset <= (1 << 31) - 1
            or type(limit) is not int or not 1 <= limit <= MAX_PREVIEW):
        raise ValueError("obligation page bounds are invalid")
    return offset, limit


def build_execution_critic_review(
    services: Any, task: Any, *, root: str, repository_revision: str,
    completion: Any = None, now: float | None = None,
) -> dict[str, Any]:
    import re
    import time
    import uuid
    from .agent_consistency import ConsistencyRequest

    state = task.checkpoint.state_data
    criteria = tuple(task.contract.acceptance_criteria)
    checkpoint = task.checkpoint
    execution = getattr(completion, "execution", {})
    execution = execution if isinstance(execution, dict) else {}
    coverage = execution.get("coverage", {})
    coverage = coverage if isinstance(coverage, dict) else {}
    problem_counts = execution.get("problems", {})
    problem_counts = problem_counts if isinstance(problem_counts, dict) else {}
    review_context = (
        f"goal={getattr(task.contract, 'goal', '')}; "
        f"criteria={' | '.join(criteria)}; "
        f"untrusted_agent_checkpoint={getattr(checkpoint, 'phase', '')}/"
        f"{getattr(checkpoint, 'next_action', '')}; "
        f"checkpoint_blockers={' | '.join(getattr(checkpoint, 'blockers', ()))}; "
        f"server_completion={getattr(completion, 'complete', 'unavailable')}; "
        f"coverage={coverage.get('verified', 0)}/{coverage.get('total', 0)}; "
        f"unsatisfied={' | '.join(getattr(completion, 'unsatisfied_criteria', ()))}; "
        f"stale={' | '.join(getattr(completion, 'stale_criteria', ()))}; "
        f"open_blocking_problems={problem_counts.get('blocking_open', 0)}"
    )
    pages = [criteria[index:index + 16] for index in range(0, len(criteria), 16)] or [()]
    page_results = []
    for page_index, page in enumerate(pages, start=1):
        request = ConsistencyRequest(
            root=root, task_id=task.task_id, session_id=task.context.session_id,
            phase="review",
            query=("Independent review; checkpoint claims are untrusted; "
                   f"criteria page {page_index}/{len(pages)}; "
                   + review_context[:500]),
            focus=page, token_budget=2400,
            changed_paths=tuple(checkpoint.affected_paths),
        )
        try:
            pack = services.adaptive_context_pack(request, mode="adaptive")
        except Exception as exc:
            pack = {"success": False, "retrieval": {}, "model_warnings": [],
                    "stop_code": f"critic_request_{type(exc).__name__}"}
        retrieval = pack.get("retrieval") if isinstance(pack, dict) else None
        backends = retrieval.get("backend_states") if isinstance(retrieval, dict) else None
        critic_state = backends.get("semantic_critic") if isinstance(backends, dict) else None
        critic_identity = retrieval.get("semantic_critic_identity") if isinstance(retrieval, dict) else None
        candidate_identity = critic_identity.get("reviewer_identity") if isinstance(critic_identity, dict) else ""
        verified_identity = candidate_identity if (
            isinstance(candidate_identity, str)
            and re.fullmatch(r"ollama:.+:sha256:[0-9a-f]{64}", candidate_identity) is not None
            and critic_identity.get("identity_verified") is True
        ) else ""
        usable = critic_state == "used" and isinstance(pack, dict) and pack.get("success") is True
        page_results.append((usable, critic_state, verified_identity, pack))
        if not usable:
            break

    all_usable = len(page_results) == len(pages) and all(item[0] for item in page_results)
    identities = {item[2] for item in page_results}
    reviewer_identity = next(iter(identities)) if len(identities) == 1 else ""
    if all_usable:
        status = "complete" if reviewer_identity and task.context.session_id else "identity_unverified"
        reason = "" if status == "complete" else (
            "critic reviewer identity changed between criterion pages"
            if len(identities) != 1 else
            "critic output lacks a server-verified reviewer identity digest"
            if not reviewer_identity else "critic task has no server-bound session"
        )
    else:
        failed_page = next(item for item in page_results if not item[0])
        status = "unavailable" if failed_page[1] == "skipped" else "degraded"
        pack = failed_page[3]
        reason = str((pack.get("stop_code") if isinstance(pack, dict) else "")
                     or f"semantic critic backend state: {failed_page[1] or 'unknown'}")[:800]

    findings = []
    finding_overflow = False
    if all_usable:
        for _usable, _critic_state, _identity, pack in page_results:
            if not isinstance(pack.get("model_warnings"), list):
                continue
            for warning in pack["model_warnings"]:
                if not isinstance(warning, dict) or warning.get("code") != "semantic_critic_finding":
                    continue
                claim = warning.get("text")
                evidence_ids = warning.get("evidence_ids")
                paths = warning.get("paths")
                if (not isinstance(claim, str) or not isinstance(evidence_ids, (list, tuple))
                        or not isinstance(paths, (list, tuple)) or not evidence_ids or not paths):
                    continue
                if len(findings) >= 12:
                    finding_overflow = True
                    break
                findings.append({
                    "claim": claim[:400],
                    "criterion": warning.get("criterion", "") if warning.get("criterion", "") in criteria else "",
                    "evidence_ids": list(evidence_ids)[:8],
                    "paths": list(paths)[:8],
                })
            if finding_overflow:
                break

    if finding_overflow:
        status = "degraded"
        reason = "critic findings exceed the global review limit"
        findings = []
        reviewer_identity = ""
    elif not all_usable:
        reviewer_identity = ""
    return {
        "version": 1, "review_id": str(uuid.uuid4()), "task_id": task.task_id,
        "session_id": task.context.session_id, "status": status,
        "reviewer_identity": str(reviewer_identity)[:240], "identity_verified": status == "complete",
        "repository_revision": repository_revision,
        "mutation_generation": state.get("mutation_generation", 0),
        "contract_revision": state.get("contract_revision", 1),
        "observed_at": float(time.time() if now is None else now),
        "reason": reason, "findings": findings,
    }


def handle_agent_state_incidents(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    if not getattr(services_module.APP, "agent_incidents", None) or not services_module.APP.agent_incidents.state_store.enabled:
        self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
    action = payload.get("action", "")
    if action not in {"decision", "record", "find", "inventory"}:
        self._send(403, {"success": False, "error": "incident action requires a scoped mutation contract", "terminal": True, "retryable": False}); return
    if action == "decision":
        fp = services_module.IncidentFingerprint.from_dict(payload["fingerprint"])
        rev = payload.get("state_revision", "")
        decision = services_module.APP.agent_incidents.retry_decision(
            fp,
            rev,
            root=str(payload.get("root", "")),
        )
        self._send(200, {"success": True, "decision": decision.to_dict()}); return
    if action == "record":
        allowed = {
            "action", "root", "operation_class", "message", "root_cause", "verified_fix",
            "state_revision", "evidence_ids", "affected_paths", "exit_code",
        }
        if set(payload) - allowed:
            self._send(400, {"success": False, "error": "incident record contains unsupported fields", "terminal": True, "retryable": False}); return
        try:
            root = services_module.authorized_repository_root(
                services_module.APP.config, payload.get("root"),
            )
            from .repo_knowledge import RepoKnowledgeStore

            manifest, _ = RepoKnowledgeStore(root, read_only=True).manifest()
            if manifest.get("mode") != "shared":
                self._send(403, {"success": False, "error": "incident recording requires shared project storage", "terminal": True, "retryable": False}); return
        except (OSError, ValueError, RepoPlanValidationError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return

        operation_class = payload.get("operation_class", "agent")
        message = payload.get("message", "recorded incident")
        root_cause = payload.get("root_cause", "")
        verified_fix = payload.get("verified_fix", "")
        state_revision = payload.get("state_revision", "")
        evidence_ids = payload.get("evidence_ids", ())
        affected_paths = payload.get("affected_paths", ())
        exit_code = payload.get("exit_code", 1)
        if (
            not isinstance(operation_class, str) or not operation_class.strip() or len(operation_class) > 128
            or not isinstance(message, str) or len(message) > 4000
            or not isinstance(root_cause, str) or len(root_cause) > 1500
            or not isinstance(verified_fix, str) or len(verified_fix) > 1500
            or not isinstance(state_revision, str) or len(state_revision) > 256
            or not isinstance(evidence_ids, (list, tuple)) or len(evidence_ids) > 64
            or not all(isinstance(item, str) and 0 < len(item) <= 256 for item in evidence_ids)
            or not isinstance(affected_paths, (list, tuple)) or len(affected_paths) > 64
            or not all(isinstance(item, str) and 0 < len(item) <= 512 for item in affected_paths)
            or type(exit_code) is not int or not -(1 << 31) <= exit_code <= (1 << 31) - 1
        ):
            self._send(400, {"success": False, "error": "incident record fields are invalid", "terminal": True, "retryable": False}); return
        if verified_fix.strip().casefold() == "resolved":
            self._send(400, {"success": False, "error": "verified_fix must describe a verified fix", "terminal": True, "retryable": False}); return
        try:
            outcome = services_module.ToolOutcome(
                tool_name=operation_class, error=message or "recorded incident", exit_code=exit_code,
                state_revision=state_revision, evidence_ids=tuple(evidence_ids),
                metadata={"root_cause": root_cause, "verified_fix": verified_fix},
                affected_paths=tuple(affected_paths), repository_root=root,
            )
            inc = services_module.APP.agent_incidents.capture(outcome)
            if inc is not None and verified_fix.strip():
                inc = services_module.APP.agent_incidents.resolve(
                    inc.incident_id, verified_fix=verified_fix,
                    root_cause=root_cause or None, root=root,
                )
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        self._send(200, {"success": True, "incident": inc.to_dict() if inc else None}); return
    if action in {"find", "inventory"}:
        root = str(payload.get("root", "")).strip()
        if not root:
            self._send(400, {"success": False, "error": "canonical incident lookup requires root", "terminal": True, "retryable": False}); return
        query = str(payload.get("query", "")) if action == "find" else ""
        try:
            scoped = _canonical_project_incidents(
                root, query, int(payload.get("limit", 100)),
            )
        except (OSError, ValueError, RepoPlanValidationError) as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        self._send(200, {"success": True, "negative_knowledge": scoped, "incidents": scoped}); return

def handle_agent_state_verification(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    action = payload.get("action", "")
    if action not in {"project_command", "receipt", "native_receipt"}:
        return _handle_agent_state_verification_impl(self, payload)

    task_id = str(payload.get("task_id", "") or "").strip()
    if action == "receipt" and isinstance(payload.get("receipt"), dict):
        task_id = str(payload["receipt"].get("task_id", "") or task_id).strip()
    root = str(payload.get("root", ""))
    task = self._request_task(task_id, root) if task_id else None
    if task is None:
        return
    bound_session = str(getattr(getattr(task, "context", None), "session_id", "") or "")
    session_id = payload.get("session_id")
    if action == "project_command" and (not bound_session or session_id != bound_session):
        self._send(409, {
            "success": False, "error_code": "task_session_binding_mismatch",
            "error": "project command requires the task's bound session",
            "terminal": True, "retryable": False, "mutation_applied": False,
        }); return
    if bound_session:
        if session_id is not None and session_id != bound_session:
            self._send(409, {
                "success": False, "error_code": "task_session_binding_mismatch",
                "error": "task is not bound to the supplied session",
                "terminal": True, "retryable": False, "mutation_applied": False,
            }); return
        from .http_post_tasks import _run_fenced_task_operation

        if action == "project_command":
            alias = payload.get("alias")
            criteria = getattr(getattr(task, "contract", None), "acceptance_criteria", ())
            if not isinstance(alias, str) or alias not in criteria:
                self._send(403, {
                    "success": False, "error_code": "project_command_not_in_task_contract",
                    "error": "project command alias must be an acceptance criterion for this task",
                    "terminal": True, "retryable": False, "mutation_applied": False,
                }); return
            ok, result = _run_fenced_task_operation(
                self, payload, task_id=task_id, session_id=bound_session,
                operation=lambda: services_module.APP.commands.run_project_command(
                    alias, root, task_id=task_id, criterion=alias, timeout=55, bypass_cache=True,
                ),
            )
            if ok:
                self._send(200, result)
            return

        _run_fenced_task_operation(
            self, payload, task_id=task_id, session_id=bound_session,
            operation=lambda: _handle_agent_state_verification_impl(self, payload),
        )
        return

    return _handle_agent_state_verification_impl(self, payload)


def _handle_agent_state_verification_impl(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    if not getattr(services_module.APP, "agent_verification", None) or not services_module.APP.agent_verification.state_store.enabled:
        self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
    action = payload.get("action", "")
    if action == "critic_review":
        task_id = str(payload.get("task_id", "")).strip()
        if not self._require_scoped_task(task_id):
            return
        root = str(payload.get("root", "")).strip()
        verifier = services_module.APP.agent_verification
        task_store = getattr(verifier, "task_store", None)
        task = task_store.get(task_id) if task_store is not None else None
        from .verified_execution import EXECUTION_KEY
        if task is None or EXECUTION_KEY not in task.contract.slo_profile:
            self._send(404, {"success": False, "error": "verified execution task not found",
                             "terminal": True, "retryable": False}); return
        current_revision, revision_stop = services_module._completion_revision_or_stop(
            root, getattr(services_module.APP, "repo_tools", None),
            getattr(services_module.APP, "repo_state", None),
        )
        if revision_stop:
            self._send(409, revision_stop); return
        try:
            completion = verifier.completion(task_id, current_revision=current_revision)
        except Exception as exc:
            self._send(503, {"success": False, "error": "critic completion context is unavailable",
                             "stop_code": f"critic_completion_{type(exc).__name__}",
                             "terminal": True, "retryable": False}); return
        review = build_execution_critic_review(
            services_module.APP.services, task, root=root, repository_revision=current_revision,
            completion=completion,
        )
        latest_revision, revision_stop = services_module._completion_revision_or_stop(
            root, getattr(services_module.APP, "repo_tools", None),
            getattr(services_module.APP, "repo_state", None),
        )
        if revision_stop or latest_revision != current_revision:
            self._send(409, revision_stop or {
                "success": False, "terminal": True, "retryable": False,
                "stop_code": "critic_repository_revision_changed",
                "error": "repository changed during critic review",
            }); return
        try:
            stored = task_store.record_execution_critic_review(
                task_id, review, actor=task.owner,
                current_repository_revision=current_revision,
            )
        except (TypeError, ValueError) as exc:
            self._send(409, {"success": False, "error": str(exc),
                             "terminal": True, "retryable": False}); return
        self._send(200, {"success": True,
                         "critic_review": stored.checkpoint.state_data["_verified_execution_critic_review"]}); return
    if action == "receipt":
        rcpt_data = payload.get("receipt")
        if not isinstance(rcpt_data, dict):
            self._send(400, {"success": False, "error": "receipt must be an object", "terminal": True, "retryable": False}); return
        receipt_task_id = str(rcpt_data.get("task_id", "") or "").strip()
        request_task_id = str(payload.get("task_id", "") or "").strip()
        if request_task_id and receipt_task_id and request_task_id != receipt_task_id:
            self._send(404, {"success": False, "error": "task not found", "terminal": True, "retryable": False}); return
        if not self._require_scoped_task(receipt_task_id or request_task_id):
            return
        if type(rcpt_data.get("passed")) is not bool:
            self._send(400, {"success": False, "error": "receipt.passed must be boolean", "terminal": True, "retryable": False}); return
        try:
            if "receipt_id" in rcpt_data:
                rcpt = services_module.VerificationReceipt.from_dict(rcpt_data)
            else:
                if type(rcpt_data.get("evidence_type")) is not str:
                    raise ValueError("receipt.evidence_type must be explicit")
                rcpt = services_module.VerificationReceipt.create(
                    task_id=str(rcpt_data.get("task_id", "")),
                    criterion=str(rcpt_data.get("criterion", "")),
                    passed=rcpt_data["passed"],
                    change_intent_id=str(rcpt_data.get("change_intent_id", "")),
                    evidence_id=str(rcpt_data.get("evidence_id", "")),
                    command_id=str(rcpt_data.get("command_id", "")),
                    repository_revision=str(rcpt_data.get("repository_revision", "")),
                    owner=self._agent() or "agent",
                    expires_at=rcpt_data.get("expires_at"),
                    details=rcpt_data.get("details"),
                    evidence_type=rcpt_data["evidence_type"],
                )
            saved = services_module.APP.agent_verification.record(rcpt)
            collector = getattr(services_module.APP, "training_collector", None)
            if collector and getattr(collector, "enabled", False):
                try:
                    import json
                    collector.record_dpo_pair(
                        category="verification_receipt",
                        prompt=f"Task {saved.task_id} criterion: {saved.criterion}",
                        chosen=json.dumps(saved.to_dict(), separators=(",", ":")),
                        rejected="",
                        verification_passed=bool(saved.passed),
                        metadata={"receipt_id": str(saved.receipt_id), "evidence_id": str(saved.evidence_id)},
                        root=getattr(self, "_authorization_root", None),
                    )
                except Exception:
                    pass
            self._send(200, {"success": True, "receipt": saved.to_dict()}); return
        except Exception as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "native_receipt":
        try:
            task_id = str(payload.get("task_id", "")).strip()
            criterion = str(payload.get("criterion", "")).strip()
            command_id = payload.get("command_id")
            root = str(payload.get("root", "")).strip()
            if not task_id or not criterion or not command_id or not root:
                raise ValueError("task_id, criterion, command_id and explicit root are required")
            from .repo_plan.agent_bridge import record_authentic_native_receipt

            imported = record_authentic_native_receipt(
                services_module.APP.agent_tasks, services_module.APP.agent_verification, services_module.APP.artifacts,
                task_id, criterion, None, root, command_id=command_id,
            )
            collector = getattr(services_module.APP, "training_collector", None)
            if collector and getattr(collector, "enabled", False):
                try:
                    import json
                    rcpt_obj = imported["receipt"]
                    collector.record_dpo_pair(
                        category="verification_receipt",
                        prompt=f"Task {rcpt_obj.task_id} criterion: {rcpt_obj.criterion}",
                        chosen=json.dumps(rcpt_obj.to_dict(), separators=(",", ":")),
                        rejected="",
                        verification_passed=bool(rcpt_obj.passed),
                        metadata={"receipt_id": str(imported.get("receipt_id")), "evidence_id": str(imported.get("evidence_id"))},
                        root=getattr(self, "_authorization_root", None),
                    )
                except Exception:
                    pass
            self._send(200, {"success": True, "receipt": imported["receipt"].to_dict(),
                             "receipt_id": imported["receipt_id"],
                             "evidence_id": imported["evidence_id"]}); return
        except Exception as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    if action == "completion":
        try:
            obligation_offset, obligation_limit = _completion_obligation_page(payload)
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        task_id = str(payload.get("task_id", "")).strip()
        if not self._require_scoped_task(task_id):
            return
        current_revision = ""
        root = str(payload.get("root", "")).strip()
        requested_revision = payload.get("repository_revision", "")
        has_requested_revision = bool(requested_revision)
        repo_tools = getattr(services_module.APP, "repo_tools", None)
        if root or requested_revision:
            current_revision, revision_stop = services_module._completion_revision_or_stop(
                root, repo_tools, getattr(services_module.APP, "repo_state", None)
            )
            if revision_stop:
                self._send(409, revision_stop); return
        if has_requested_revision and requested_revision != current_revision:
            self._send(409, {
                "success": False,
                "terminal": True,
                "retryable": False,
                "stop_code": "completion_repository_revision_mismatch",
                "error": "requested repository revision does not match the current repository revision",
            }); return
        verifier = services_module.APP.agent_verification
        from .verified_execution import EXECUTION_KEY
        from .verification_rules import evaluate_project_completion

        task_store = getattr(verifier, "task_store", None)
        task = task_store.get(task_id) if task_store is not None else None
        profile = getattr(getattr(task, "contract", None), "slo_profile", {})
        if isinstance(profile, dict) and EXECUTION_KEY in profile and current_revision:
            res = evaluate_project_completion(
                verifier, task_id, root=root, current_revision=current_revision,
                state_dir=verifier.state_store.db_path.parent,
                obligation_offset=obligation_offset, obligation_limit=obligation_limit,
            )
        else:
            res = verifier.completion(
                task_id, current_revision=current_revision,
                obligation_offset=obligation_offset, obligation_limit=obligation_limit,
            )
        if not current_revision and any(
            str(getattr(receipt, "repository_revision", "") or "").strip()
            for receipt in res.receipts
        ):
            _, revision_stop = services_module._completion_revision_or_stop(
                root, repo_tools, getattr(services_module.APP, "repo_state", None)
            )
            self._send(409, revision_stop or {
                "success": False,
                "terminal": True,
                "retryable": False,
                "stop_code": "completion_repository_revision_unavailable",
                "error": "completion requires a repository snapshot with a non-empty revision",
            }); return
        self._send(200, {"success": True, "completion": res.to_dict()}); return
    if action == "export":
        task_id = str(payload.get("task_id", "")).strip()
        if not self._require_scoped_task(task_id):
            return
        format_val = str(payload.get("format", "markdown")).strip().lower()
        res = services_module.APP.agent_verification.export_receipts(task_id, format=format_val)
        self._send(200, res); return
    if action == "history":
        task_id = str(payload.get("task_id", "")).strip()
        if not self._require_scoped_task(task_id):
            return
        offset = payload.get("offset")
        limit = payload.get("limit")
        try:
            res = services_module.APP.agent_verification.receipt_history_page(
                task_id, offset=offset, limit=limit,
            )
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
        self._send(200, res); return
    self._send(400, {"success": False, "error": f"unknown verification action '{action}'", "terminal": True, "retryable": False}); return

def handle_agent_state_context(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    if not getattr(services_module.APP, "agent_context", None) or not services_module.APP.agent_context.state_store.enabled:
        self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
    action = payload.get("action", "")
    if action == "compile":
        requested_mode = self._context_retrieval_mode(payload)
        if requested_mode is None:
            self._send(400, {
                "success": False,
                "error": "context mode must be adaptive or fast",
                "terminal": True,
                "retryable": False,
            }); return
        req = services_module.build_context_request(payload, project_context=services_module._trusted_project_context(str(payload.get("root") or "")))
        if not req.task_id:
            self._send(400, {
                "success": False,
                "error": "task_id is required for context compilation",
                "terminal": True,
                "retryable": False,
            }); return
        compiled = services_module.APP.agent_context.compile(req)
        since_hash = str(payload.get("since_hash") or "").strip()
        compact_mode = bool(payload.get("compact", False))
        root = req.root.strip()
        if root:
            from .agent_consistency import ConsistencyRequest

            repository_query = str(payload.get("query", "")).strip()
            if not repository_query:
                repository_query = " ".join(req.focus[:8])
            repository_mode = requested_mode

            repository_request = ConsistencyRequest(root=root, task_id=req.task_id, session_id=req.session_id, query=repository_query, phase=req.phase, focus=req.focus, workspace=str(payload.get("workspace", "")), preload_profile=req.preload_profile, token_budget=req.token_budget, changed_paths=req.changed_paths, base=str(payload.get("base", "HEAD")), staged=bool(payload.get("staged", False)), override_reason=str(payload.get("override_reason", "")), approval=payload.get("approval", ""))
            try:
                repository = services_module.APP.services.adaptive_context_pack(
                    repository_request,
                    mode=repository_mode,
                    since_hash=str(payload.get("repo_since_hash", "")),
                )
            except Exception as exc:
                repository = {
                    "success": False,
                    "terminal": False,
                    "retryable": True,
                    "error": f"repository context unavailable: {exc}",
                }
            task_context = services_module.compose_task_context(
                task_id=req.task_id,
                compiled=compiled,
                repository=repository if isinstance(repository, dict) else {
                    "success": False,
                    "terminal": True,
                    "retryable": True,
                    "error": "repository context response must be an object",
                },
                token_budget=req.token_budget,
                repository_required=True,
            )
            if since_hash and since_hash == task_context["etag"]:
                self._send(200, {
                    "success": True,
                    "unchanged": True,
                    "etag": task_context["etag"],
                    "context_id": task_context["context_id"],
                    "estimated_tokens": 10,
                }); return
            response = {
                "success": bool(task_context["success"]),
                "complete": bool(task_context["complete"]),
                "partial": bool(task_context["partial"]),
                "context_id": task_context["context_id"],
                "etag": task_context["etag"],
                "context": compiled.to_dict(compact=compact_mode),
                "task_context": task_context,
                "text": task_context["text"],
                "evidence_ids": task_context["evidence_ids"],
                "repo_revision": task_context["repo_revision"],
                "source_layers": task_context["source_layers"],
                "stale": task_context["stale"],
                "truncated": task_context["truncated"],
                "omitted_sections": task_context["omitted_sections"],
                "next_action": task_context["next_action"],
                "estimated_tokens": task_context["estimated_tokens"],
                "warnings": task_context["warnings"],
            }
            from .context_delivery import attach_compiled_context_artifact
            response = attach_compiled_context_artifact(
                response, services_module.APP.artifacts, root=req.root,
                coordination_id=req.coordination_id, session_id=req.session_id,
            )
            self._send(200, response); return
        task_context = services_module.compose_task_context(
            task_id=req.task_id,
            compiled=compiled,
            repository={},
            token_budget=req.token_budget,
            repository_required=False,
        )
        etag = task_context["etag"]
        if since_hash and since_hash == etag:
            self._send(200, {
                "success": True,
                "complete": True,
                "unchanged": True,
                "etag": etag,
                "context_id": task_context["context_id"],
                "estimated_tokens": 10,
            }); return
        response = {
            "success": bool(task_context["success"]),
            "complete": bool(task_context["complete"]),
            "partial": bool(task_context["partial"]),
            "context_id": task_context["context_id"],
            "etag": etag,
            "context": compiled.to_dict(compact=compact_mode),
            "task_context": task_context,
            "text": task_context["text"],
            "evidence_ids": task_context["evidence_ids"],
            "source_layers": task_context["source_layers"],
            "stale": task_context["stale"],
            "truncated": task_context["truncated"],
            "omitted_sections": task_context["omitted_sections"],
            "next_action": task_context["next_action"],
            "estimated_tokens": task_context["estimated_tokens"],
            "warnings": task_context["warnings"],
        }
        from .context_delivery import attach_compiled_context_artifact
        response = attach_compiled_context_artifact(
            response, services_module.APP.artifacts, root=req.root,
            coordination_id=req.coordination_id, session_id=req.session_id,
        )
        self._send(200, response); return
    self._send(400, {"success": False, "error": f"unknown context action '{action}'", "terminal": True, "retryable": False}); return

def handle_agent_state_learning(self: Any, payload: dict[str, Any]) -> None:
    import math

    from . import http_server as services_module
    from .agent_learning import CandidateStatus, ConcurrentCandidateUpdateError

    if not getattr(services_module.APP, "agent_learning", None) or not services_module.APP.agent_learning.state_store.enabled:
        self._send(403, {"success": False, "error": "agent_state is disabled", "terminal": True, "retryable": False}); return
    action = payload.get("action", "")

    def candidate_id() -> str:
        value = payload.get("candidate_id")
        if type(value) is not str or not value or value != value.strip() or "\x00" in value:
            raise ValueError("candidate_id must be a nonempty canonical string")
        return value

    try:
        if action == "create_candidate":
            cand_data = payload.get("candidate")
            if not isinstance(cand_data, dict):
                raise ValueError("candidate must be an object")
            if cand_data.get("status", "candidate") != "candidate" or cand_data.get("approver", "") != "":
                raise ValueError("new learning candidates must have candidate status and no approver")
            for field in ("slo_thresholds", "metrics"):
                values = cand_data.get(field, {})
                if not isinstance(values, dict):
                    raise ValueError(f"candidate.{field} must be an object of finite numbers")
                for key, value in values.items():
                    if type(key) is not str or not key or key != key.strip() or "\x00" in key:
                        raise ValueError(f"candidate.{field} keys must be canonical strings")
                    if type(value) not in (int, float) or not math.isfinite(value):
                        raise ValueError(f"candidate.{field}.{key} must be a finite number")
            if "candidate_id" in cand_data:
                cand = services_module.ImprovementCandidate.from_dict(cand_data)
            else:
                cand = services_module.ImprovementCandidate.create(
                    name=cand_data.get("name", ""),
                    baseline_version=cand_data.get("baseline_version", "baseline"),
                    candidate_version=cand_data.get("candidate_version", "candidate"),
                    slo_thresholds=cand_data.get("slo_thresholds"),
                    metrics=cand_data.get("metrics"),
                )
            saved = services_module.APP.agent_learning.create_candidate(cand)
            self._send(200, {"success": True, "candidate": saved.to_dict()}); return
        if action == "advance":
            status = payload.get("status")
            if type(status) is not str:
                raise ValueError("status must be a canonical candidate lifecycle state")
            updated = services_module.APP.agent_learning.advance(candidate_id(), CandidateStatus(status))
            self._send(200, {"success": True, "candidate": updated.to_dict()}); return
        if action == "promote":
            approval_receipt = payload.get("approval_receipt")
            receipt = approval_receipt if isinstance(approval_receipt, services_module.Mapping) else None
            approver = payload.get("approver")
            if approver is not None and (type(approver) is not str or not approver or approver != approver.strip()):
                raise ValueError("approver must be a nonempty canonical string when supplied")
            dec = services_module.APP.agent_learning.promote(
                candidate_id(),
                approval_receipt=receipt,
                approver=approver,
            )
            self._send(200, {"success": True, "decision": dec.to_dict()}); return
        if action == "observe":
            obs_data = payload.get("observation", {})
            if not isinstance(obs_data, dict):
                raise ValueError("observation must be an object")
            for field in ("latency_ms", "cost"):
                value = obs_data.get(field, 0.0)
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError(f"observation.{field} must be a finite nonnegative number")
            if type(obs_data.get("success", True)) is not bool:
                raise ValueError("observation.success must be a boolean")
            errors = obs_data.get("error_count", 0)
            if type(errors) is not int or errors < 0:
                raise ValueError("observation.error_count must be a nonnegative integer")
            obs = services_module.SLOObservation(
                latency_ms=obs_data.get("latency_ms", 0.0),
                success=obs_data.get("success", True),
                cost=obs_data.get("cost", 0.0),
                error_count=errors,
            )
            trigger = services_module.APP.agent_learning.observe(candidate_id(), obs)
            self._send(200, {"success": True, "rollback_trigger": trigger.to_dict() if trigger else None}); return
        if action == "list":
            limit_val = int(payload.get("limit", 100))
            candidates = services_module.APP.agent_learning.list_candidates(limit=limit_val)
            self._send(200, {"success": True, "candidates": [c.to_dict() for c in candidates]}); return
    except ConcurrentCandidateUpdateError as exc:
        self._send(409, {"success": False, "error": str(exc), "error_code": "candidate_changed", "terminal": True, "retryable": False}); return
    except services_module.ApprovalRequiredError as exc:
        self._send(403, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    except (TypeError, ValueError, OverflowError) as exc:
        self._send(400, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    except KeyError as exc:
        self._send(404, {"success": False, "error": str(exc), "terminal": True, "retryable": False}); return
    self._send(400, {"success": False, "error": f"unknown learning action '{action}'", "terminal": True, "retryable": False}); return

def handle_agent_state_blackboard(self: Any, payload: dict[str, Any]) -> None:
    from . import http_server as services_module
    if not getattr(services_module.APP, "agent_blackboard", None):
        self._send(503, {"success": False, "error": "blackboard unavailable"}); return
    action = payload.get("action", "get")
    if action not in ("update", "get", "merge", "delete"):
        self._send(400, {"success": False, "error": f"unknown blackboard action '{action}'"}); return
    board_id = scoped_board_id("task", payload["root"], payload["board_id"])
    store = services_module.APP.agent_blackboard
    if action == "update":
        section = str(payload.get("section", "main"))
        content = payload.get("content")
        author = str(payload.get("author", "agent"))
        clock = payload.get("clock")
        exp_v = payload.get("expected_version")
        exp_v_int = int(exp_v) if exp_v is not None else None
        res = store.update(board_id, section, content, author, clock=clock, expected_version=exp_v_int)
    elif action == "get":
        section = payload.get("section")
        res = store.get(board_id, section=str(section) if section else None)
    elif action == "merge":
        res = store.merge(board_id, payload.get("remote_sections"))
    else:
        section = payload.get("section")
        res = store.delete(board_id, section=str(section) if section else None)
    if "board_id" in res:
        res["board_id"] = payload["board_id"]
    if res.get("success") is False and (res.get("version_conflict") or res.get("idempotency_conflict")):
        self._send(409, {**res, "terminal": True, "retryable": False})
    else:
        self._send(400 if action == "merge" and not res.get("success") else 200, res)
