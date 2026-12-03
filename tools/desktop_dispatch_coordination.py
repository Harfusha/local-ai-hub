"""Revision-fenced project plans, leases and coordination operations."""
from __future__ import annotations

import re
import uuid
from typing import Any

from local_ai_hub.search_pagination import MAX_PAGE_WINDOW


def dispatch_coordination(bridge: Any, control: Any, op: str, args: dict[str, Any]) -> Any:
    if op == "session_briefing":
        root = bridge.explicit_root(args.get("root"))
        include = args.get("include", ["board", "plans", "active_tasks"])
        if (not isinstance(include, list) or not include
                or any(type(item) is not str or item not in {"board", "plans", "active_tasks"} for item in include)
                or len(include) != len(set(include))):
            raise ValueError("Invalid session briefing sections")
        return bridge.checked_post(control, "/api/coord/session_briefing", {"root": root, "include": include})

    if op == "plan_bind_task":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = bridge.explicit_root(args.get("root"))
        task_id = bridge.text_field(args, "execution_id", 200)
        plan_id = bridge.text_field(args, "id", 85)
        plan_task_id = bridge.text_field(args, "task_id", 85)
        revision = bridge.text_field(args, "revision", 200)
        observed = bridge.checked_post(control, "/api/agent-state/tasks", {"root": root, "action": "get", "task_id": task_id})
        task = observed.get("task")
        context = task.get("context") if isinstance(task, dict) else None
        session = context.get("session_id") if isinstance(context, dict) else None
        if (observed.get("success") is not True or not isinstance(task, dict) or task.get("task_id") != task_id
                or not isinstance(session, str) or not session or len(session) > 200):
            raise ValueError("Execution task has no confirmed persisted session; load or create a session-bound task first")
        result = bridge.checked_post(control, "/api/coord/plan_bind_task", {"root": root, "task_id": task_id,
            "plan_id": plan_id, "plan_task_id": plan_task_id, "expected_revision": revision, "session_id": session})
        if (result.get("success") is not True or result.get("task_id") != task_id
                or result.get("plan_id") != plan_id or result.get("plan_task_id") != plan_task_id
                or result.get("session_id") != session or not result.get("file_revision")):
            raise RuntimeError("Binding receipt incomplete; reload exact task and plan before retrying")
        return result

    if op in {"plan_update", "plan_archive", "plan_task_create", "plan_task_edit", "plan_task_move", "plan_task_delete", "lease_release",
              "semaphore_acquire", "semaphore_release", "worktree_prune", "worktree_release"}:
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        if op == "lease_release":
            root = bridge.explicit_root(args.get("root"))
            lease_id, owner = bridge.text_field(args, "id", 200), bridge.text_field(args, "owner", 200)
            observed = bridge.scoped_read(control, "/api/leases", root)
            rows = observed.get("leases")
            if not isinstance(rows, list) or not any(
                isinstance(row, dict) and row.get("lease_id") == lease_id and row.get("owner") == owner
                for row in rows
            ):
                raise ValueError("Lease and owner not present in selected repository; reload inventory")
            result = bridge.checked_post(control, "/api/leases/release", {"lease_id": lease_id, "owner": owner})
            if (result.get("success") is not True or type(result.get("released_rows")) is not int
                    or result["released_rows"] < 1):
                raise RuntimeError("Lease release not confirmed; lease may already be gone")
            return result
        if op.startswith("semaphore_"):
            payload = {"name": bridge.text_field(args, "name", 200)}
            request_timeout = 120.0
            if op == "semaphore_release":
                payload["lease_id"] = bridge.text_field(args, "id", 200)
                payload["owner"] = bridge.text_field(args, "owner", 200)
            else:
                capacity = args.get("capacity", 1)
                if type(capacity) is not int or not 1 <= capacity <= 100:
                    raise ValueError("Capacity must be 1–100")
                ttl_seconds = args.get("ttl_seconds", 300)
                if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
                    raise ValueError("TTL must be 1–3600 seconds")
                timeout = args.get("timeout", 0)
                if type(timeout) is not int or not 0 <= timeout <= 600:
                    raise ValueError("Wait timeout must be 0–600 seconds")
                payload.update({"owner": bridge.text_field(args, "id", 200), "capacity": capacity,
                                "ttl_seconds": ttl_seconds, "timeout": timeout})
                # Leave room for the acquisition receipt after the selected
                # wait. Expiring HTTP at 120 seconds while the Hub is still
                # waiting can hide a lease granted later to this owner.
                request_timeout = max(request_timeout, timeout + 30.0)
            result = bridge.checked_post(control, "/api/coord/" + op, payload, timeout=request_timeout)
            if op == "semaphore_release" and result.get("released") is not True:
                raise RuntimeError("Semaphore lease was not released; check exact owner and lease")
            return result
        root = bridge.explicit_root(args.get("root"))
        if op.startswith("worktree_"):
            payload = {"root": root}
            if op == "worktree_release":
                payload["worktree_path"] = bridge.explicit_root(args.get("id"))
            return bridge.checked_post(control, "/api/coord/" + op, payload)
        payload = {"root": root, "plan_id": bridge.text_field(args, "id", 85),
                   "expected_revision": bridge.text_field(args, "revision", 200),
                   "owner": "desktop", "idempotency_key": "desktop-" + uuid.uuid4().hex}
        if op == "plan_archive":
            return bridge.checked_post(control, "/api/coord/plan_archive", payload)
        if op == "plan_update":
            payload.update(bridge.plan_text_patch(args, task=False))
        else:
            payload["task_id"] = bridge.text_field(args, "task_id", 200)
            if op == "plan_task_move":
                status = bridge.text_field(args, "status", 30)
                if status not in {"planned", "ready", "in_progress", "blocked"}:
                    raise ValueError("Only ordinary work states may be changed here; completion requires evidence")
            else:
                status = ""
            # plan_task_edit is an upsert. Fence both creation and mutations
            # using the exact observed document and revision, so edit/move
            # cannot accidentally create a new card with a mistyped ID.
            current = bridge.checked_post(control, "/api/coord/plan_get",
                                   {"root": root, "plan_id": payload["plan_id"]})
            plan = current.get("plan")
            if (current.get("success") is not True
                    or current.get("file_revision") != payload["expected_revision"]
                    or not isinstance(plan, dict) or plan.get("id") != payload["plan_id"]
                    or not isinstance(plan.get("tasks"), dict)):
                raise ValueError("Plan changed or unavailable; reload exact plan revision")
            exists = payload["task_id"] in plan["tasks"]
            if op == "plan_task_create" and exists:
                raise ValueError("Task ID already exists; load it for editing instead")
            if op != "plan_task_create" and not exists:
                raise ValueError("Task ID not found in reviewed plan revision")
            if op in {"plan_task_create", "plan_task_edit"}:
                data = bridge.plan_text_patch(
                    args, task=True, create=op == "plan_task_create",
                    current_task=plan["tasks"].get(payload["task_id"]),
                )
                if op == "plan_task_create":
                    for key, default in (("kind", "code"), ("work_status", "planned"), ("depends_on", []), ("clarifications", [])):
                        data.setdefault(key, default)
                    op = "plan_task_edit"
                payload["task_data"] = data
            if op == "plan_task_move":
                payload["task_data"] = {"work_status": status}
                op = "plan_task_edit"
        return bridge.checked_post(control, "/api/coord/" + op, payload)

    if op in {"plans", "plan_board", "plan_detail", "plan_validate", "worktrees", "project_config"}:
        root = bridge.explicit_root(args.get("root"))
        if op in {"plans", "plan_board"}:
            query = args.get("query", "")
            if not isinstance(query, str) or len(query) > 1000:
                raise ValueError("Invalid plan search")
            payload = {"root": root, "query": query}
            if op == "plans":
                limit = args.get("limit", 100)
                if type(limit) is not int or limit not in (25, 100, 250):
                    raise ValueError("Invalid plan list limit")
                offset = args.get("offset", 0)
                if (type(offset) is not int or offset < 0 or offset >= MAX_PAGE_WINDOW
                        or offset + limit > MAX_PAGE_WINDOW + 1):
                    raise ValueError("Invalid plan list offset")
                lifecycle = args.get("lifecycle", "")
                if lifecycle not in ("", "draft", "active", "paused", "completed", "archived", "cancelled"):
                    raise ValueError("Invalid plan lifecycle")
                payload["limit"] = limit
                payload["offset"] = offset
                if lifecycle:
                    payload["lifecycle"] = lifecycle
                result = bridge.checked_post(control, "/api/coord/plan_list", payload)
                result["desktop_list_limit"] = limit
                return result
            plan_id = args.get("id", "")
            if not isinstance(plan_id, str) or len(plan_id) > 85:
                raise ValueError("Invalid plan ID")
            if plan_id.strip():
                payload["plan_id"] = plan_id.strip()
            return bridge.checked_post(control, "/api/coord/plan_board_view", payload)
        if op in {"plan_detail", "plan_validate"}:
            return bridge.checked_post(control, "/api/coord/" + ("plan_get" if op == "plan_detail" else "plan_validate"),
                                {"root": root, "plan_id": bridge.text_field(args, "id", 85)})
        return bridge.scoped_read(control, "/api/coord/worktrees" if op == "worktrees"
                           else "/api/project/config", root)

    if op == "project_config_update":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = bridge.explicit_root(args.get("root"))
        revision = bridge.text_field(args, "expected_revision", 64)
        if revision != "missing" and not re.fullmatch(r"[0-9a-f]{64}", revision):
            raise ValueError("Invalid project config revision")
        patch = args.get("patch")
        editable = {
            "exclude_paths", "force_include_paths", "path_overrides", "preprocess",
            "custom_extensions", "file_limits", "skip_phases", "affected_tests_mapping",
            "verification_rules", "pinned_context", "entry_points", "shared_path_hints",
            "retrieval_weights", "project_type", "solution_path", "language_overrides",
            "model_profile", "system_prompt_prefix", "shared_namespace", "workspace",
        }
        if not isinstance(patch, dict) or not patch or set(patch) - editable:
            raise ValueError("Invalid project config patch")
        return bridge.checked_post(control, "/api/project/config", {
            "root": root,
            "expected_revision": revision,
            "patch": patch,
            "confirmed": True,
        })

    if op == "semaphores":
        return bridge.checked_post(control, "/api/coord/semaphore_status", {})
