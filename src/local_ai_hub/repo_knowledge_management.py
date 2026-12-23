"""Scoped operator management of the existing Git-native knowledge store.

Preview is read-only. Save requires an explicit local operator authorization,
an exact reviewed candidate digest and current file revision. Git content
never grants a permission or creates current verification.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from typing import Any

from .repo_knowledge import RepoKnowledgeStore, _digest_value, _encode, _path_for, build_finding_review, validate_knowledge_file
from .repo_knowledge_quality import build_remediation_contract, knowledge_impact, quality_report
from .repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError
from .repository_scope import RepositoryScopeError, authorized_repository_root

_FIELDS = {
    "inspect_test_receipt": {"action", "root", "kind", "record_id", "task_id", "command_id"},
    "chat_list": {"action", "root"},
    "chat_get": {"action", "root", "chat_id", "offset"},
    "save_chat_ask": {"action", "root", "chat_id", "expected_revision", "operation_id", "apply", "question", "follow_up"},
    "save_chat_delete": {"action", "root", "chat_id", "expected_revision", "operation_id", "apply"},
    "bootstrap": {"action", "root", "project_id", "mode", "operation_id", "apply"},
    "preview_portability": {"action", "root"},
    "save_portability": {"action", "root", "expected_revision", "preview_digest", "operation_id", "apply"},
    "audit": {"action", "root"},
    "sync_status": {"action", "root"},
    "diff": {"action", "root", "base", "head"},
    "handoff_list": {"action", "root", "limit"},
    "preview_handoff_resume": {"action", "root", "handoff_id", "expected_revision"},
    "impact": {"action", "root", "changed_paths"},
    "preview_batch": {"action", "root", "records"},
    "save_batch": {"action", "root", "records", "preview_digest", "operation_id", "apply"},
    "save_batch_recovery": {"action", "root", "records", "preview_digest", "operation_id", "apply"},
    "preview_execution_problem": {"action", "root", "task_id", "problem_id", "expected_revision"},
    "save_execution_problem": {"action", "root", "task_id", "problem_id", "expected_revision", "preview_digest", "operation_id", "apply"},
    "preview_edit": {"action", "root", "record", "expected_revision"},
    "save_edit": {"action", "root", "record", "expected_revision", "preview_digest", "operation_id", "apply"},
    "preview_incident": {"action", "root", "incident"},
    "save_incident": {"action", "root", "incident", "expected_revision", "preview_digest", "operation_id", "apply"},
    "preview_review": {"action", "root", "finding_id", "subject_digest", "decision", "note"},
    "save_review": {"action", "root", "finding_id", "subject_digest", "decision", "note", "expected_revision", "preview_digest", "operation_id", "apply"},
    "preview_remediation": {"action", "root", "finding_id", "subject_digest"},
    "rebuild_projection": {"action", "root"},
}


def _error(status: int, message: str) -> dict[str, Any]:
    return {"success": False, "status_code": status, "error": message,
            "terminal": True, "retryable": False}


def _revision(value: Any) -> bool:
    return isinstance(value, str) and (value == "" or re.fullmatch(r"[0-9a-f]{64}", value) is not None)


def manage_repository_knowledge(
    config: Mapping[str, Any], payload: Mapping[str, Any], *,
    authorize_operator_write: Callable[[], bool],
    task_store: Any | None = None,
    preprocessor: Any | None = None,
    command_broker: Any | None = None,
) -> dict[str, Any]:
    action = payload.get("action")
    if not isinstance(action, str) or action not in _FIELDS or set(payload) != _FIELDS[action]:
        return _error(400, "Invalid knowledge management action or fields")
    writing = action.startswith("save_") or action == "bootstrap"
    if writing and (
        payload["apply"] is not True or authorize_operator_write() is not True
        or not isinstance(payload["operation_id"], str)
        or re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", payload["operation_id"]) is None
    ):
        return _error(403, "Knowledge save requires explicit authorized operator apply")
    if action in {"chat_list", "chat_get", "inspect_test_receipt"} and authorize_operator_write() is not True:
        return _error(403, "Private conversations require the local desktop operator")
    try:
        root = authorized_repository_root(config, payload["root"])
        store = RepoKnowledgeStore(root)
        if action == "inspect_test_receipt":
            from .pytest_observation import resolve_pytest_observation

            if (payload["kind"] not in {"business_rule", "requirement"} or command_broker is None
                    or not isinstance(payload["task_id"], str) or not 1 <= len(payload["task_id"]) <= 100
                    or not isinstance(payload["command_id"], str)
                    or re.fullmatch(r"[0-9a-f]{32}", payload["command_id"]) is None):
                return _error(400, "A business rule or requirement and command broker are required")
            item = store.get(payload["kind"], payload["record_id"], verify_sources=False)
            targets = item["record"]["payload"].get("verification_targets")
            if not targets:
                return {"success": True, "record_id": payload["record_id"], "kind": payload["kind"],
                        "task_id": payload["task_id"], "command_id": payload["command_id"],
                        "receipt": {"status": "no_targets", "targets": []}}
            receipt = resolve_pytest_observation(command_broker, root, payload["task_id"],
                                                 payload["command_id"], targets)
            return {"success": True, "record_id": payload["record_id"], "kind": payload["kind"],
                    "task_id": payload["task_id"], "command_id": payload["command_id"], "receipt": receipt}
        if action in {"chat_list", "chat_get", "save_chat_ask", "save_chat_delete"}:
            from pathlib import Path
            from .knowledge_private_chat import PrivateChatConflict, PrivateKnowledgeChat, chat_page

            chat = PrivateKnowledgeChat(Path(config["server"]["state_dir"]), root)
            if action == "chat_list":
                return {"success": True, "chats": chat.list()}
            if action == "chat_get":
                current = chat_page(chat.get(payload["chat_id"]), payload["offset"])
                return {"success": True, "chat": current}
            try:
                generated_search = getattr(preprocessor, "search_project_business_logic", None)
                result = chat.change(config, "ask" if action == "save_chat_ask" else "delete",
                                     payload["chat_id"], payload["expected_revision"], payload["operation_id"],
                                     payload.get("question", ""), payload.get("follow_up", False),
                                     generated_search=generated_search if callable(generated_search) else None)
            except PrivateChatConflict:
                return _error(409, "Private conversation changed or is unavailable; reload before continuing")
            return {"success": True, **result,
                    "chat": chat_page(chat.get(payload["chat_id"])) if action == "save_chat_ask" else None}
        if action in {"preview_portability", "save_portability"}:
            from .repo_knowledge_portability import preview_portability, save_portability
            if action == "preview_portability":
                return preview_portability(store)
            if not _revision(payload["expected_revision"]):
                return _error(400, "Invalid project attributes revision")
            return save_portability(
                store, expected=payload["expected_revision"], preview_digest=payload["preview_digest"],
                operation_id=payload["operation_id"], authorize_write=authorize_operator_write,
            )
        if action == "bootstrap":
            try:
                existing, revision = store.manifest()
            except FileNotFoundError:
                existing = None
                revision = ""
            if existing is not None:
                if existing["project_id"] == payload["project_id"] and existing["mode"] == payload["mode"]:
                    return {"success": True, "status": "already_initialized",
                            "project_id": existing["project_id"], "revision": revision}
                return _error(409, "Knowledge project identity already exists and cannot be replaced")
            return store.bootstrap(
                payload["project_id"], mode=payload["mode"], owner="local-operator",
                idempotency_key=payload["operation_id"], authorize_write=authorize_operator_write,
            )
        if action in {"preview_execution_problem", "save_execution_problem"}:
            from pathlib import Path
            from .agent_task_models import _task_scope_root
            from .execution_problems import PROBLEM_STATE_KEY, _validated_records
            from .execution_portable import build_publication_candidate, publication_approval_reference

            if task_store is None or not all(
                isinstance(payload[key], str) and 0 < len(payload[key]) <= 200
                for key in ("task_id", "problem_id")
            ):
                return _error(400, "Execution problem publication requires an available task and problem")
            task = task_store.get(payload["task_id"])
            if task is None or not _task_scope_root(task) or not Path(_task_scope_root(task)).samefile(root):
                return _error(404, "Execution task unavailable in this checkout")
            registry = _validated_records(task.checkpoint.state_data.get(PROBLEM_STATE_KEY, {}))
            entry = registry.get(payload["problem_id"])
            if entry is None or entry["report"].get("share_repository") is not True:
                return _error(404, "Execution problem unavailable for publication")
            review_ref = publication_approval_reference(entry)
            if not review_ref:
                return _error(403, "Execution problem publication requires an independent signed reviewer approval")
            record = build_publication_candidate(
                entry["report"], store.manifest()[0]["project_id"], review_ref=review_ref,
            )
            # Reuse the exact existing preview digest, file CAS, privacy and
            # operator authorization protocol; no second write mechanism.
            action = "save_edit" if writing else "preview_edit"
            payload = {"action": action, "root": root, "record": record,
                       "expected_revision": payload["expected_revision"],
                       **({key: payload[key] for key in ("preview_digest", "operation_id", "apply")}
                          if writing else {})}
        if action == "sync_status":
            from .repo_knowledge_sync import checkout_sync_status

            return {"success": True, **checkout_sync_status(store.root)}
        if action == "diff":
            from .repo_knowledge_sync import compare_knowledge_revisions

            return {"success": True, **compare_knowledge_revisions(store.root, payload["base"], payload["head"])}
        if action == "handoff_list":
            from .repo_task_handoff import list_task_handoffs

            return {"success": True, **list_task_handoffs(store, limit=payload["limit"])}
        if action == "rebuild_projection":
            from .repo_agent_state import rebuild_agent_state_projection

            return rebuild_agent_state_projection(store.root, config["server"]["state_dir"])
        if action in {"preview_batch", "save_batch", "save_batch_recovery"}:
            from .repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch

            if action == "preview_batch":
                return preview_knowledge_batch(store, payload["records"])
            return apply_knowledge_batch(
                store, payload["records"], preview_digest=payload["preview_digest"],
                operation_id=payload["operation_id"], authorize_write=authorize_operator_write,
                recover=action == "save_batch_recovery",
            )
        manifest, manifest_revision = store.manifest()
        if action == "preview_handoff_resume":
            from .repo_task_handoff import preview_handoff_resume

            preview = preview_handoff_resume(store, payload["handoff_id"])
            if not _revision(payload["expected_revision"]) or preview["revision"] != payload["expected_revision"]:
                return _error(409, "Handoff revision changed; refresh before resuming")
            return {"success": True, **preview}
        if action == "audit":
            from .repo_project_tasks import list_project_tasks
            from .project_identity import repository_snapshot_id

            catalog = store.catalog()
            tasks = list_project_tasks(root)
            repository_revision = repository_snapshot_id(root)
            if store.manifest()[1] != manifest_revision:
                return _error(409, "Project changed during quality audit; refresh before reviewing")
            report = quality_report(
                catalog, project_tasks=tasks, repository_revision=repository_revision,
            )
            if (
                list_project_tasks(root) != tasks
                or repository_snapshot_id(root) != repository_revision
                or store.manifest()[1] != manifest_revision
            ):
                return _error(409, "Project changed during quality audit; refresh before reviewing")
            return {"success": True, **report}
        if action == "impact":
            return {"success": True, **knowledge_impact(store.catalog(), payload["changed_paths"])}
        if action == "preview_remediation":
            return {"success": True, "preview": True,
                    "contract": build_remediation_contract(store.catalog(), payload["finding_id"], payload["subject_digest"])}
        if action.endswith("_review"):
            record = build_finding_review(store.catalog(), payload["finding_id"], payload["subject_digest"],
                                          payload["decision"], payload["note"])
        elif action.endswith("_incident"):
            incident = payload["incident"]
            allowed = {
                "operation_class", "error_class", "redacted_message", "root_cause",
                "verified_fix", "resolved", "confidence", "affected_paths",
            }
            if (
                not isinstance(incident, dict) or set(incident) - allowed
                or not {"operation_class", "error_class", "redacted_message", "resolved"} <= set(incident)
                or not all(isinstance(incident.get(key), str) for key in (
                    "operation_class", "error_class", "redacted_message",
                ))
                or type(incident.get("resolved")) is not bool
                or any(key in incident and not isinstance(incident[key], str) for key in ("root_cause", "verified_fix"))
                or "affected_paths" in incident and (
                    not isinstance(incident["affected_paths"], list)
                    or any(not isinstance(path, str) for path in incident["affected_paths"])
                )
                or "confidence" in incident and (
                    type(incident["confidence"]) not in (int, float)
                    or not math.isfinite(incident["confidence"])
                    or not 0.0 <= incident["confidence"] <= 1.0
                )
            ):
                return _error(400, "Invalid structured incident fields")
            from .agent_incidents import _normalize_signature
            from .repo_project_incidents import build_project_incident_record

            if not incident["redacted_message"].strip():
                return _error(400, "A redacted failure description is required")
            record = build_project_incident_record(store, {
                **incident, "signature_hash": _normalize_signature(incident["redacted_message"]),
            }, provenance={"origin_kind": "manual"})
        else:
            record = payload["record"]
            if not isinstance(record, dict) or record.get("kind") in {"handoff", "review"}:
                return _error(400, "Edit requires a normal knowledge declaration")
        kind, record_id = record.get("kind"), record.get("id")
        clean = validate_knowledge_file(_path_for(kind, record_id), _encode(record))
        if clean["project_id"] != manifest["project_id"]:
            return _error(409, "Knowledge project identity changed")
        try:
            previous = store.get(kind, record_id, verify_sources=False)
        except FileNotFoundError:
            previous = None
        current_revision = previous["revision"] if previous is not None else ""
        expected = payload.get("expected_revision", current_revision)
        if not _revision(expected) or current_revision != expected:
            return _error(409, "Knowledge revision changed; refresh before editing")
        before = previous["record"] if previous is not None else None
        # Bind exact reviewed contents, project manifest and prior revision.
        digest = _digest_value([manifest_revision, current_revision, clean])
        if not writing:
            return {
                "success": True, "preview": True, "before": before, "after": clean,
                "expected_revision": current_revision, "preview_digest": digest,
                "writable_mode": manifest["mode"] != "read_only",
            }
        if payload["preview_digest"] != digest:
            return _error(409, "Reviewed candidate changed; preview again")
        if manifest["mode"] == "read_only":
            return _error(403, "Knowledge project is read-only")

        def fence() -> bool:
            try:
                return authorize_operator_write() is True and store.manifest()[1] == manifest_revision
            except (OSError, RepoPlanValidationError):
                return False

        return store.save(clean, expected_revision=current_revision, owner="local-operator",
                          idempotency_key=payload["operation_id"], authorize_write=fence)
    except RepositoryScopeError as exc:
        return _error(exc.status_code, str(exc))
    except RepoPlanConflictError:
        return _error(409, "Knowledge write conflict; refresh before retry")
    except FileNotFoundError:
        return _error(404, "Knowledge project is uninitialized or unavailable")
    except (RepoPlanValidationError, ValueError, TypeError):
        return _error(400, "Invalid knowledge record or finding")
    except (OSError, RuntimeError):
        return _error(409, "Knowledge storage unavailable; inspect before retry")
