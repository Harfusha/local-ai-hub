"""Scoped project, Agent OS task, memory and knowledge operations."""
from __future__ import annotations

import json
import math
import re
import uuid
from pathlib import Path
from typing import Any


def task_creation_payload(bridge: Any, args: dict[str, Any], root: str) -> dict[str, Any]:
    """Accept the native canonical contract and the typed-line command form."""
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_task_models import GoalContract
    from local_ai_hub.verified_execution import EVIDENCE_TYPES, EXECUTION_KEY

    context = args.get("context", {"session_id": args.get("session_id", "")})
    if not isinstance(context, dict) or set(context) - {"session_id"}:
        raise ValueError("Invalid task session context")
    session = context.get("session_id", "")
    if (not isinstance(session, str) or len(session) > 200 or session.strip() != session
            or any(ord(char) < 32 or ord(char) == 127 for char in session)):
        raise ValueError("Invalid task session ID")
    if "contract" in args:
        supplied = args["contract"]
        if not isinstance(supplied, dict):
            raise ValueError("Task creation requires the canonical contract")
        contract = dict(supplied)
    else:
        contract = {"goal": bridge.text_field(args, "goal", 12000),
                    "scope": args.get("scope", "task"), "risk_profile": args.get("risk", "normal")}
        for source, field in (("criteria", "acceptance_criteria"), ("non_goals", "non_goals"),
                              ("constraints", "constraints")):
            value = args.get(source, "")
            if not isinstance(value, str) or len(value) > 12000 or "\x00" in value:
                raise ValueError(f"Invalid task {field}")
            contract[field] = [line.strip() for line in value.splitlines() if line.strip()]
        description = args.get("description", "")
        slo = args.get("slo", "")
        if not isinstance(description, str) or len(description) > 12000 or "\x00" in description:
            raise ValueError("Invalid task description")
        if not isinstance(slo, str) or len(slo) > 12000:
            raise ValueError("Invalid task SLO profile")
        contract.update({"description": description, "slo_profile": json.loads(slo) if slo.strip() else {}})
    scope, risk = contract.get("scope", "task"), contract.get("risk_profile", "normal")
    if (type(scope) is not str or scope not in {item.value for item in AgentScope}
            or type(risk) is not str or risk not in {"low", "normal", "high", "critical"}):
        raise ValueError("Invalid task scope or risk")
    if scope == "session" and not session:
        raise ValueError("A session-scoped task requires a session ID")
    profile = contract.get("slo_profile", {})
    if not isinstance(profile, dict):
        raise ValueError("Task SLO profile must be a JSON object")
    profile = dict(profile)
    if EXECUTION_KEY not in profile:
        criteria = contract.get("acceptance_criteria", [])
        if not isinstance(criteria, list):
            raise ValueError("Task acceptance criteria must be an array")
        units = {}
        for item in criteria:
            if not isinstance(item, str):
                raise ValueError("Task criteria must be strings")
            evidence_type, separator, criterion = item.partition(":")
            evidence_type, criterion = evidence_type.strip(), criterion.strip()
            if (not separator or evidence_type not in EVIDENCE_TYPES
                    or not criterion or criterion in units):
                raise ValueError("Task criteria require unique names and explicit source_review, test, or benchmark evidence types")
            units[criterion] = {"evidence_type": evidence_type}
        if not units:
            raise ValueError("At least one typed acceptance criterion is required")
        contract["acceptance_criteria"] = list(units)
        profile[EXECUTION_KEY] = {"version": 1, "units": units}
    contract["slo_profile"] = profile
    # Use the same validation as the server, including advanced execution
    # metadata. Preserve the reviewed contract rather than inventing evidence.
    GoalContract.from_dict(contract)
    payload = {"root": root, "action": "create", "contract": contract}
    if session:
        payload["context"] = {"session_id": session}
    return payload


def dispatch_state(bridge: Any, control: Any, op: str, args: dict[str, Any]) -> Any:
    if op == "desktop_autostart":
        from tools.desktop_autostart import set_autostart

        enabled = args.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("Startup preference must be a boolean")
        executable = bridge.text_field(args, "executable", 4096)
        return set_autostart(enabled, executable)

    if op == "project":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        action = bridge.text_field(args, "action", 30)
        if action not in {"register", "refresh", "unregister", "pause", "resume", "cancel"}:
            raise ValueError("Unsupported project action")
        purge = args.get("purge_data", False)
        if type(purge) is not bool or (purge and action != "unregister"):
            raise ValueError("Invalid project purge option")
        return bridge.checked_post(control, "/api/preprocess",
                            {"root": bridge.explicit_root(args.get("root")), "action": action,
                             **({"purge_data": purge} if action == "unregister" else {})})

    if op == "memory_find":
        from local_ai_hub.agent_identity import MemoryStatus
        payload = bridge.memory_scope_fields(args)
        query = args.get("query", "")
        key = args.get("key", "")
        status = args.get("status", "")
        limit = args.get("limit", 100)
        if not isinstance(query, str) or len(query) > 2000 or "\x00" in query:
            raise ValueError("Invalid memory search")
        if not isinstance(key, str) or len(key) > 200 or "\x00" in key:
            raise ValueError("Invalid memory key filter")
        if type(status) is not str or (status and status not in {item.value for item in MemoryStatus}):
            raise ValueError("Invalid memory status filter")
        if type(limit) is not int or limit not in (25, 50, 100):
            raise ValueError("Invalid memory result limit")
        payload.update({"action": "find", "query": query, "limit": limit})
        if key:
            payload["key"] = key
        if status:
            payload["status"] = status
        return bridge.checked_post(control, "/api/agent-state/memory", payload)

    if op in {"memory_get", "memory_quarantine"}:
        payload = bridge.memory_scope_fields(args)
        record_id = bridge.text_field(args, "record_id", 200)
        payload.update({"record_id": record_id, "action": "get"})
        if op == "memory_quarantine":
            if args.get("confirmed") is not True:
                raise ValueError("Explicit confirmation required")
            if payload["scope"] == "worktree":
                raise ValueError("Worktree mutation requires independently verified scope")
            payload.update({"action": "quarantine", "reason": bridge.text_field(args, "reason", 4096)})
        result = bridge.checked_post(control, "/api/agent-state/memory", payload)
        record = result.get("record")
        if (result.get("success") is not True or not isinstance(record, dict)
                or record.get("record_id") != record_id or record.get("scope") != payload["scope"]
                or (op == "memory_quarantine" and record.get("status") != "quarantined")):
            raise RuntimeError("Memory operation not confirmed for exact scoped record")
        return result

    if op == "task_gate":
        return bridge.checked_post(control, "/api/agent-state/verification", {
            "root": bridge.explicit_root(args.get("root")), "action": "completion",
            "task_id": bridge.text_field(args, "id", 200),
        })

    if op == "endpoint_reset":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = args.get("root", "")
        if not isinstance(root, str):
            raise ValueError("Invalid repository root")
        if not root.strip() and args.get("global") is not True:
            raise ValueError("Global reset requires explicit global scope")
        result = bridge.checked_post(control, "/api/telemetry/endpoint-stats/reset",
                              {"root": bridge.explicit_root(root) if root.strip() else ""})
        if result.get("reset") is not True:
            raise RuntimeError("Statistics store did not confirm reset")
        return result

    if op == "task":
        action = bridge.text_field(args, "action", 20)
        if action not in {"get", "revise", "complete", "fail", "transition"}:
            raise ValueError("Unsupported task action")
        if action != "get" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        payload = {"root": bridge.explicit_root(args.get("root")), "action": action,
                   "task_id": bridge.text_field(args, "id", 200)}
        if action != "get":
            payload["reason"] = bridge.text_field(args, "reason")
        if action == "revise":
            contract = args.get("contract")
            contract_fields = {
                "goal", "description", "acceptance_criteria", "scope", "non_goals",
                "constraints", "risk_profile", "slo_profile",
            }
            if type(contract) is not dict or set(contract) != contract_fields:
                raise ValueError("Task revision requires the canonical contract")
            context = args.get("context")
            if (not isinstance(context, dict) or set(context) != {"session_id"}
                    or not isinstance(context["session_id"], str)):
                raise ValueError("Task revision requires an explicit session scope")
            revision = args.get("expected_revision")
            if type(revision) is not int or revision < 1:
                raise ValueError("Task revision requires the inspected positive contract revision")
            result = bridge.checked_post(control, "/api/agent-state/tasks", {
                **payload, "contract": contract, "context": context,
                "expected_revision": revision,
            })
            task = result.get("task")
            next_revision = task.get("checkpoint", {}).get("state_data", {}).get("contract_revision") if isinstance(task, dict) else None
            if (result.get("success") is not True or not isinstance(task, dict)
                    or task.get("task_id") != payload["task_id"] or next_revision != revision + 1):
                raise RuntimeError("Task contract revision not confirmed for exact task and revision")
            return result
        if action == "transition":
            target = args.get("status")
            if target not in {"active", "verifying", "blocked", "planned", "waiting", "cancelled", "abandoned"}:
                raise ValueError("Unsupported task transition")
            payload["status"] = target
        result = bridge.checked_post(control, "/api/agent-state/tasks", payload)
        task = result.get("task")
        if (result.get("success") is not True or not isinstance(task, dict)
                or task.get("task_id") != payload["task_id"]):
            raise RuntimeError("Task operation not confirmed for exact task")
        expected = {"complete": "completed", "fail": "failed", "transition": payload.get("status")}.get(action)
        if expected is not None and task.get("status") != expected:
            raise RuntimeError("Task operation returned an unexpected status")
        return result

    if op in {"task_create", "memory_record", "memory_delete", "plan_create",
              "global_preprocess", "feature"}:
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        if op == "global_preprocess":
            if set(args) - {"action", "confirmed"}:
                raise ValueError("Global preprocessing does not accept a project scope")
            action = bridge.text_field(args, "action", 30)
            if action not in {"pause", "resume", "cleanup_deleted", "recheck_all"}:
                raise ValueError("Unsupported preprocessing action")
            return bridge.checked_post(control, "/api/preprocess", {"action": action})
        if op == "feature":
            feature = bridge.text_field(args, "feature", 100)
            if feature not in {"status", "repo", "tasks", "rag", "commands", "coord",
                               "artifacts", "subagents", "agent_os"} or type(args.get("enabled")) is not bool:
                raise ValueError("Unsupported feature or invalid boolean")
            return bridge.checked_post(control, "/api/config/update",
                                {"action": "update", "settings": {f"features.{feature}": args["enabled"]}})
        root = bridge.explicit_root(args.get("root"))
        if op == "task_create":
            payload = task_creation_payload(bridge, args, root)
            session = payload.get("context", {}).get("session_id", "")
            result = bridge.checked_post(control, "/api/agent-state/tasks", payload)
            task = result.get("task")
            if (result.get("success") is not True or not isinstance(task, dict)
                    or not isinstance(task.get("task_id"), str) or not task["task_id"]
                    or task.get("status") != "planned"
                    or (session and (not isinstance(task.get("context"), dict)
                                     or task["context"].get("session_id") != session))):
                raise RuntimeError("Task creation not confirmed")
            return result
        if op in {"memory_record", "memory_delete"}:
            from local_ai_hub.agent_identity import MemoryKind
            payload = bridge.memory_scope_fields(args)
            if op == "memory_record" and payload["scope"] == "repository":
                raise ValueError("Repository memory requires the versioned Knowledge preview and save flow")
            payload["action"] = "record" if op == "memory_record" else "delete"
            if op == "memory_record":
                payload["key"] = bridge.text_field(args, "key", 200)
                raw = bridge.text_field(args, "value", 12000)
                try:
                    value = json.loads(raw)
                except ValueError:
                    value = raw
                payload.update({"value": value, "kind": MemoryKind(args.get("kind", "fact")).value, "confidence": 1.0})
            else:
                if payload["scope"] == "worktree":
                    raise ValueError("Worktree deletion requires a verified scope; use the authorized Hub route")
                payload["record_id"] = bridge.text_field(args, "record_id", 200)
            return bridge.checked_post(control, "/api/agent-state/memory", payload)
        patch = bridge.plan_text_patch(args, task=False, create=True)
        patch.setdefault("lifecycle", "active")
        return bridge.checked_post(control, "/api/coord/plan_create", {"root": root,
            "plan_id": bridge.text_field(args, "id", 85), **patch, "owner": "desktop",
            "idempotency_key": "desktop-" + uuid.uuid4().hex})

    if op in {"incident_record_preview", "incident_record_save"}:
        saving = op == "incident_record_save"
        allowed_args = {"root", "incident"}
        if saving:
            allowed_args |= {"expected_revision", "preview_digest", "operation_id", "confirmed"}
            if args.get("confirmed") is not True:
                raise ValueError("Explicit confirmation required")
        if set(args) - allowed_args:
            raise ValueError("Unsupported incident fields")
        root = bridge.explicit_root(args.get("root"))
        incident = args.get("incident")
        if not isinstance(incident, dict) or set(incident) - {
            "operation_class", "error_class", "redacted_message", "root_cause",
            "verified_fix", "resolved", "confidence", "affected_paths",
        }:
            raise ValueError("Invalid incident fields")
        operation_class = bridge.text_field(incident, "operation_class", 32)
        if operation_class not in {"agent", "command", "tool", "mcp", "verification"}:
            raise ValueError("Invalid incident operation class")
        incident_payload: dict[str, Any] = {
            "operation_class": operation_class,
            "error_class": bridge.text_field(incident, "error_class", 128),
            "redacted_message": bridge.text_field(incident, "redacted_message", 1500),
            "resolved": incident.get("resolved"),
        }
        if type(incident_payload["resolved"]) is not bool:
            raise ValueError("Incident resolved state must be a boolean")
        for field in ("root_cause", "verified_fix"):
            if field in incident:
                if not isinstance(incident[field], str) or len(incident[field]) > 1500:
                    raise ValueError(f"Invalid incident {field}")
                incident_payload[field] = incident[field]
        if "confidence" in incident:
            confidence = incident["confidence"]
            if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
                raise ValueError("Incident confidence must be between 0 and 1")
            incident_payload["confidence"] = confidence
        if "affected_paths" in incident:
            affected_paths = incident["affected_paths"]
            if (not isinstance(affected_paths, list) or len(affected_paths) > 64
                    or any(not isinstance(path, str) for path in affected_paths)):
                raise ValueError("Invalid incident affected paths")
            incident_payload["affected_paths"] = affected_paths
        if incident_payload["resolved"] and not incident_payload.get("verified_fix", "").strip():
            raise ValueError("Resolved incidents require a verified fix")
        payload: dict[str, Any] = {
            "action": "save_incident" if saving else "preview_incident",
            "root": root,
            "incident": incident_payload,
        }
        if saving:
            revision = args.get("expected_revision")
            digest = bridge.text_field(args, "preview_digest", 64)
            operation_id = bridge.text_field(args, "operation_id", 100)
            if not isinstance(revision, str) or (revision and not re.fullmatch(r"[0-9a-f]{64}", revision)):
                raise ValueError("Invalid incident revision")
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", operation_id):
                raise ValueError("Invalid incident operation ID")
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Invalid incident preview digest")
            payload.update({
                "expected_revision": revision,
                "preview_digest": digest,
                "operation_id": operation_id,
                "apply": True,
            })
        return bridge.checked_desktop_post(control, "/api/repo/knowledge/manage", payload)

    if op == "incident_list":
        root = bridge.explicit_root(args.get("root"))
        if "preview" in args:
            from urllib.parse import urlencode
            from local_ai_hub.repo_project_incidents import INCIDENT_PREVIEW_LIMIT

            if (set(args) != {"root", "preview", "limit"} or args["preview"] is not True
                    or type(args["limit"]) is not int or args["limit"] != INCIDENT_PREVIEW_LIMIT):
                raise ValueError("Invalid bounded incident preview request")
            client = control._client()
            try:
                if not client._online(timeout=2.0):
                    raise RuntimeError("Hub is not reachable.")
                result = client.get("/api/agent-state/incidents?" + urlencode({
                    "root": root, "preview": "true", "limit": INCIDENT_PREVIEW_LIMIT,
                }), timeout=15.0, requires_heavy_work=False)
                if (result.get("success") is not True or result.get("scope") != "repository"
                        or result.get("root") != root or result.get("limit") != INCIDENT_PREVIEW_LIMIT
                        or not isinstance(result.get("incidents"), list)
                        or len(result["incidents"]) > INCIDENT_PREVIEW_LIMIT):
                    raise RuntimeError("Incident preview scope not confirmed")
                return result
            finally:
                client.close()
        status = args.get("status", "")
        limit = args.get("limit", 100)
        if type(status) is not str or status not in {"", "ignored", "resolved", "unresolved"}:
            raise ValueError("Invalid incident status")
        if type(limit) is not int or limit not in (25, 50, 100):
            raise ValueError("Invalid incident result limit")
        result = bridge.checked_post(control, "/api/agent-state/incidents", {
            "root": root, "action": "inventory", "limit": limit,
        })
        incidents = result.get("incidents")
        if result.get("success") is not True or not isinstance(incidents, list) or len(incidents) > limit:
            raise RuntimeError("Incident inventory unavailable")
        if status == "resolved":
            incidents = [row for row in incidents if row.get("resolved") is True]
        elif status == "unresolved":
            incidents = [row for row in incidents if row.get("resolved") is False]
        elif status == "ignored":
            incidents = [row for row in incidents if row.get("ignored") is True]
        return {**result, "incidents": incidents}

    if op == "incident_find":
        query = bridge.text_field(args, "query", 2000)
        limit = args.get("limit", 100)
        if type(limit) is not int or limit not in (25, 50, 100):
            raise ValueError("Invalid incident result limit")
        result = bridge.checked_post(control, "/api/agent-state/incidents", {
            "root": bridge.explicit_root(args.get("root")), "action": "find",
            "query": query, "limit": limit,
        })
        if (result.get("success") is not True or not isinstance(result.get("incidents"), list)
                or len(result["incidents"]) > limit):
            raise RuntimeError("Invalid negative knowledge response")
        return result

    if op == "telemetry":
        if args.get("confirmed") is not True or args.get("mode") not in {"off", "minimal", "full"}:
            raise ValueError("Explicit confirmation and valid mode required")
        revision = bridge.text_field(args, "expected_revision", 64)
        if len(revision) != 64 or any(char not in "0123456789abcdef" for char in revision):
            raise ValueError("Reload settings before changing telemetry")
        return bridge.checked_post(control, "/api/config/update",
                            {"settings": {"telemetry.mode": args["mode"]}, "expected_revision": revision})

    if op == "config_reset":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        revision = bridge.text_field(args, "expected_revision", 64)
        if len(revision) != 64 or any(char not in "0123456789abcdef" for char in revision):
            raise ValueError("Reload settings before resetting overrides")
        return bridge.checked_post(control, "/api/config/update", {"action": "reset", "expected_revision": revision})

    if op == "instruction_manifest":
        from local_ai_hub.caveman_instructions import reviewed_instruction_manifest
        from local_ai_hub.config import load_config

        action = args.get("action", "inspect")
        if action not in ("inspect", "apply", "restore"):
            raise ValueError("Unsupported instruction manifest action")
        if action != "inspect" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = bridge.explicit_root(args.get("root"))
        manifest = Path(bridge.text_field(args, "manifest", 4096)).expanduser()
        digest = args.get("manifest_sha256", "")
        if not isinstance(digest, str):
            raise ValueError("Invalid manifest digest")
        config = load_config(control.config)
        staging_dir = args.get("staging_dir")
        if staging_dir:
            from tools.update_transaction import _has_link_component

            stage_root = Path(bridge.text_field(args, "staging_dir", 4096)).expanduser()
            if _has_link_component(stage_root):
                raise ValueError("Staging directory cannot contain links")
            try:
                stage_root = stage_root.resolve(strict=True)
            except OSError as exc:
                raise ValueError("Choose an existing staging directory") from exc
            if not stage_root.is_dir():
                raise ValueError("Choose an existing staging directory")
        else:
            stage_root = Path(config["server"]["state_dir"]) / "caveman-staging"
        return reviewed_instruction_manifest(
            manifest, repository_root=Path(root), stage_root=stage_root,
            action=action, expected_digest=digest,
        )
