"""Revision-fenced project plans, leases and coordination operations."""
from __future__ import annotations

import re
import uuid
from typing import Any

from local_ai_hub.search_pagination import MAX_PAGE_WINDOW
from local_ai_hub.registered_project_snapshot import MAX_REGISTRY_OFFSET


def _offline_registry(control: Any):
    """Open only the existing registry, with the Hub's configured root policy."""
    import sqlite3
    import time
    from local_ai_hub.config import load_config
    from local_ai_hub.sqlite_support import connect_sqlite
    from local_ai_hub.state_paths import configured_state_dir

    config = load_config(control.config, probe_hardware=False, include_capability_evidence=False)
    if not config.get("server", {}).get("state_dir"):
        raise RuntimeError("Local project registry is unavailable.")
    path = configured_state_dir(config, create=False) / "preprocess.sqlite3"
    if not path.is_file():
        raise RuntimeError("Local project registry is unavailable.")

    class RegistryReader:
        def _read_connection(self, *, deadline: float):
            if time.monotonic() >= deadline:
                raise sqlite3.OperationalError("Registry read deadline exceeded")
            con = connect_sqlite(path, timeout_seconds=min(0.1, deadline - time.monotonic()),
                                 read_only=True, wal=False)
            try:
                con.execute("PRAGMA query_only=ON")
                con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
                con.execute("BEGIN")
                return con
            except Exception:
                con.close()
                raise

    return config, RegistryReader(), path.parent


def _offline_plan_catalog(control: Any, args: dict[str, Any]) -> dict[str, Any]:
    from local_ai_hub.registered_plan_catalog import build_plan_catalog

    config, registry, _ = _offline_registry(control)
    status, result = build_plan_catalog(config, registry, **args)
    if status != 200 or result.get("success") is not True:
        raise RuntimeError(str(result.get("error") or "Local plan catalog is unavailable."))
    return {**result, "desktop_read_source": "local_registry_hub_unavailable"}


def _offline_operations(control: Any, args: dict[str, Any]) -> dict[str, Any]:
    from types import SimpleNamespace
    from local_ai_hub.registered_operation_inventory import read_registered_operation_inventory

    config, registry, state = _offline_registry(control)
    files = {"async_jobs": "async_jobs.sqlite3", "work_orders": "work_orders.sqlite3", "swarms": "agent_state.sqlite"}
    store = state / files[args["kind"]]
    if not store.is_file():
        raise RuntimeError("Local operation registry is unavailable.")
    app = SimpleNamespace(config=config, preprocessor=registry,
                          async_jobs=SimpleNamespace(path=store),
                          work_orchestrator=SimpleNamespace(path=store),
                          swarm=SimpleNamespace(db_path=store))
    result = read_registered_operation_inventory(app, {key: [str(value)] for key, value in args.items()})
    return {**result, "desktop_read_source": "local_registry_hub_unavailable"}


def _rag_route_project(bridge: Any, control: Any, root: str) -> dict[str, Any]:
    """Only one exact registered project; a legacy server is not a ready route."""
    unavailable = {"root": root, "available": False}
    try:
        status = bridge.scoped_read(control, "/api/preprocess/status", root)
        projects = status.get("projects")
        if (not isinstance(projects, list) or len(projects) != 1 or not isinstance(projects[0], dict)
                or projects[0].get("root") != root):
            return unavailable
        row = projects[0]
        route = row.get("rag_route_request")
        profile, epoch = row.get("rag_active_profile"), row.get("rag_route_epoch")
        if (not isinstance(route, dict) or profile not in {"legacy", "structural_e5"}
                or type(epoch) is not int or epoch < 0 or route.get("active_profile") != profile
                or route.get("route_epoch") != epoch or route.get("recorded_status") not in {"not_requested", "pending", "ready", "error"}):
            return unavailable
        if route["recorded_status"] != "not_requested":
            identity = route.get("route_request_id")
            if (not isinstance(identity, str) or re.fullmatch(r"[a-f0-9]{32}", identity) is None
                    or route.get("readiness") not in {"pending", "recorded_ready", "stale", "error", "active"}
                    or type(route.get("source_revision_current")) is not bool):
                return unavailable
        eligible = (row.get("root_available") is True and row.get("paused") is False
                    and row.get("content_state") in {"indexed", "pending"})
        return {"root": root, "available": True, "eligible": eligible,
                "coverage_state": row.get("rag_coverage_state"),
                "route": {key: route[key] for key in ("requested_profile", "route_request_id", "active_profile", "route_epoch",
                    "recorded_status", "readiness", "source_revision_current", "backend", "device", "target_files", "error_code") if key in route}}
    except (OSError, RuntimeError, TypeError, ValueError, AttributeError):
        return unavailable


def _rag_route_devices(control: Any) -> list[str] | None:
    """Current Hub runtime inventory, not desktop guesses or model qualification."""
    try:
        status = control.read("Runtime health")
        if status["dependency_status"]["accelerators"]["degraded"] is not False:
            return None
        ov = status["accelerators"]["openvino"]
        if ov.get("available") is not True:
            return [] if ov.get("available") is False else None
        devices = ov.get("devices")
        if not isinstance(devices, list) or len(devices) > 32:
            return None
        return list(dict.fromkeys(device.upper() for device in devices if isinstance(device, str)
                                  and re.fullmatch(r"CPU|(?:NPU|GPU)(?:\.[0-9]{1,3})?", device, re.IGNORECASE)))
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, AttributeError):
        return None


def _rag_can_stage(project: dict[str, Any]) -> bool:
    route = project.get("route", {})
    return (project.get("eligible") is True and route.get("active_profile") == "legacy"
            and (route.get("recorded_status") == "not_requested" or route.get("readiness") in {"stale", "error"}))


def _rag_route_action(bridge: Any, control: Any, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("confirmed") is not True:
        raise ValueError("Explicit confirmation required")
    root = bridge.explicit_root(args.get("root"))
    action = args.get("action")
    fields = {"root", "action", "confirmed", "device"} if action == "rag_route_stage" else {"root", "action", "confirmed", "route_request_id"}
    if type(action) is not str or action not in {"rag_route_stage", "rag_route_activate", "rag_route_rollback"} or set(args) != fields:
        raise ValueError("Invalid project search route action")
    observed = _rag_route_project(bridge, control, root)
    if observed.get("eligible") is not True:
        raise ValueError("Selected registered project route unavailable; refresh first")
    route = observed["route"]
    payload = {"root": root, "action": action}
    devices = None
    if action == "rag_route_stage":
        if not _rag_can_stage(observed):
            raise ValueError("A stage is already recorded; refresh its state")
        devices = _rag_route_devices(control)
        device = args.get("device")
        if not isinstance(device, str) or devices is None or device not in devices:
            raise ValueError("Selected OpenVINO device is not reported by the Hub")
        payload.update(backend="openvino", device=device)
    else:
        identity = args.get("route_request_id")
        expected = ("legacy", "recorded_ready") if action == "rag_route_activate" else ("structural_e5", "active")
        if (identity != route.get("route_request_id") or not isinstance(identity, str)
                or re.fullmatch(r"[a-f0-9]{32}", identity) is None
                or (route["active_profile"], route.get("readiness")) != expected
                or route.get("source_revision_current") is not True):
            raise ValueError("Selected project route changed or source revision is stale; refresh before retrying")
        payload["route_request_id"] = identity
    # No automatic repeat if the mutation's response is lost.
    result = bridge.checked_post(control, "/api/preprocess", payload)
    identity = result.get("route_request_id")
    expected_profile = "structural_e5" if action == "rag_route_activate" else "legacy"
    if (result.get("success") is not True or not isinstance(identity, str)
            or re.fullmatch(r"[a-f0-9]{32}", identity) is None or result.get("active_profile") != expected_profile
            or (action != "rag_route_stage" and (identity != payload["route_request_id"]
                or type(result.get("route_epoch")) is not int or result["route_epoch"] <= route["route_epoch"]))):
        raise bridge.DesktopOutcomeUnknownError("Project route operation receipt incomplete; refresh exact project")
    readback = _rag_route_project(bridge, control, root)
    current = readback.get("route", {})
    if (current.get("route_request_id") != identity or current.get("active_profile") != expected_profile
            or (action != "rag_route_stage" and current.get("route_epoch") != result["route_epoch"])):
        readback = {"root": root, "available": False}
    if action != "rag_route_stage" and _rag_can_stage(readback):
        devices = _rag_route_devices(control)
    return {"success": True, "root": root, "rag_route_receipt": result,
            "rag_route_project": readback, "rag_route_devices": devices}


def dispatch_coordination(bridge: Any, control: Any, op: str, args: dict[str, Any]) -> Any:
    if op == "rag_route_action":
        return _rag_route_action(bridge, control, args)

    if op == "session_briefing":
        root = bridge.explicit_root(args.get("root"))
        include = args.get("include", ["board", "plans", "active_tasks"])
        if (not isinstance(include, list) or not include
                or any(type(item) is not str or item not in {"board", "plans", "active_tasks"} for item in include)
                or len(include) != len(set(include))):
            raise ValueError("Invalid session briefing sections")
        result = bridge.checked_post(control, "/api/coord/session_briefing", {"root": root, "include": include})
        if include == ["active_tasks"]:
            receipt = result.get("active_tasks_preview")
            rows = result.get("active_tasks")
            if (result.get("success") is not True or result.get("root") != root
                    or not isinstance(receipt, dict) or receipt.get("scope") != "recorded_checkout_tasks"
                    or receipt.get("limit") != 5 or not isinstance(rows, list) or len(rows) > 5
                    or receipt.get("returned_count") != len(rows)
                    or set(result) & {"plans", "board", "board_summary", "plan_board"}):
                raise ValueError("Active-task briefing metadata scope or shape mismatch")
        return result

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
                payload["worktree_id"] = bridge.text_field(args, "worktree_id", 200)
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

    if op == "plan_catalog":
        from tools.desktop_dispatch_observability import checked_get
        from urllib.parse import urlencode

        if ("root_offset" not in args or set(args) - {"root_offset", "registry_revision", "plan_offset", "plan_revision"}):
            raise ValueError("Invalid plan catalog request; no root or arbitrary fields allowed")
        offset = args["root_offset"]
        if type(offset) is not int or not 0 <= offset <= MAX_REGISTRY_OFFSET:
            raise ValueError("Invalid plan catalog project offset")
        revision = args.get("registry_revision")
        plan_offset = args.get("plan_offset", 0)
        plan_revision = args.get("plan_revision")
        if (type(plan_offset) is not int or not 0 <= plan_offset <= MAX_REGISTRY_OFFSET
                or bool(plan_offset) != bool(plan_revision)
                or (plan_revision is not None and (not isinstance(plan_revision, str)
                    or re.fullmatch(r"[a-f0-9]{64}", plan_revision) is None))):
            raise ValueError("Invalid plan catalog continuation")
        if offset == 0 and not plan_offset:
            if "registry_revision" in args:
                raise ValueError("Start a fresh plan catalog without a previous inventory revision")
        elif not isinstance(revision, str) or re.fullmatch(r"[a-f0-9]{64}", revision) is None:
            raise ValueError("A later plan catalog page requires the observed registry revision")
        return checked_get(control, "/api/coord/plan-catalog?" + urlencode(args),
                           offline_fallback=lambda: _offline_plan_catalog(control, args))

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
            limit, offset = 100, 0
            columns: dict[str, list[Any]] = {}
            plan_revisions: dict[str, str] = {}
            first: dict[str, Any] | None = None
            total_items: int | None = None
            counts: dict[str, int] | None = None

            def incomplete(reason: str, next_offset: int | None = None) -> dict[str, Any]:
                result = dict(first or {})
                result.update({
                    "success": False,
                    "error": reason,
                    "counts": counts or {},
                    "total_items": total_items,
                    "returned_count": sum(map(len, columns.values())),
                    "has_more": True,
                    "next_offset": next_offset,
                    "partial": True,
                    "complete": False,
                })
                result.pop("columns", None)
                return result

            while True:
                page_offset = offset
                if page_offset > MAX_PAGE_WINDOW:
                    return incomplete("Plan board exceeds the supported page window", page_offset)
                page_limit = min(limit, MAX_PAGE_WINDOW + 1 - page_offset)
                try:
                    page = bridge.checked_post(control, "/api/coord/plan_board_view", {
                        **payload, "limit": page_limit, "offset": page_offset,
                    })
                except Exception:
                    if first is None:
                        return incomplete("Could not load the plan board page", page_offset)
                    return incomplete("Could not load the complete plan board", page_offset)

                if not isinstance(page, dict) or page.get("success") is not True:
                    return incomplete("Plan board page was unsuccessful", page_offset)
                page_columns, page_counts = page.get("columns"), page.get("counts")
                page_total, returned = page.get("total_items"), page.get("returned_count")
                has_more, page_next = page.get("has_more"), page.get("next_offset")
                if (not isinstance(page_columns, dict) or not page_columns
                        or any(not isinstance(items, list) for items in page_columns.values())
                        or page.get("project_root") != root
                        or page.get("plan_filter") != payload.get("plan_id", "")
                        or not isinstance(page_counts, dict) or set(page_counts) != set(page_columns)
                        or any(type(count) is not int or count < 0 for count in page_counts.values())
                        or type(page_total) is not int or page_total < 0
                        or sum(page_counts.values()) != page_total
                        or type(returned) is not int or returned != sum(map(len, page_columns.values()))
                        or type(page.get("offset")) is not int or page["offset"] != page_offset
                        or type(page.get("limit")) is not int or page["limit"] != page_limit
                        or type(has_more) is not bool
                        or has_more != (page_offset + returned < page_total)
                        or page.get("partial") is not has_more
                        or page.get("complete") is not (not has_more)
                        or (has_more and (returned != page_limit or type(page_next) is not int
                                          or page_next != page_offset + returned))
                        or (not has_more and page_next is not None)):
                    return incomplete("Plan board page metadata was inconsistent", page_offset)
                if (total_items is not None and (page_total != total_items or page_counts != counts)):
                    return incomplete("Plan board changed while pages were loading", page_offset)
                if total_items is None:
                    total_items, counts = page_total, dict(page_counts)
                    columns = {name: [] for name in page_columns}
                elif set(page_columns) != set(columns):
                    return incomplete("Plan board columns changed while pages were loading", page_offset)

                for name, cards in page_columns.items():
                    for card in cards:
                        if not isinstance(card, dict):
                            return incomplete("Plan board card shape was invalid", page_offset)
                        card_plan, revision = card.get("plan_id"), card.get("plan_file_revision")
                        if not isinstance(card_plan, str) or not card_plan or not isinstance(revision, str) or not revision:
                            return incomplete("Plan board card revision was missing", page_offset)
                        previous = plan_revisions.setdefault(card_plan, revision)
                        if previous != revision:
                            return incomplete("A plan changed while its cards were loading", page_offset)
                    columns[name].extend(cards)

                first = page if first is None else first
                if not has_more:
                    if sum(map(len, columns.values())) != total_items:
                        return incomplete("Plan board page sequence did not cover all cards", page_offset)
                    result = dict(first)
                    result.update({
                        "columns": columns,
                        "counts": counts,
                        "total_items": total_items,
                        "offset": 0,
                        "limit": limit,
                        "returned_count": sum(map(len, columns.values())),
                        "has_more": False,
                        "next_offset": None,
                        "partial": False,
                        "complete": True,
                    })
                    return result
                offset = page_next
                if offset > MAX_PAGE_WINDOW:
                    return incomplete("Plan board exceeds the supported page window", offset)
        if op in {"plan_detail", "plan_validate"}:
            return bridge.checked_post(control, "/api/coord/" + ("plan_get" if op == "plan_detail" else "plan_validate"),
                                {"root": root, "plan_id": bridge.text_field(args, "id", 85)})
        if op == "project_config":
            if "metadata_preview" in args:
                from tools.desktop_dispatch_observability import checked_get
                from urllib.parse import urlencode

                if args.get("metadata_preview") is not True or set(args) != {"root", "metadata_preview"}:
                    raise ValueError("Invalid project configuration metadata request")
                result = checked_get(control, "/api/project/config?" + urlencode(
                    {"root": root, "metadata_preview": "true"}))
                states = {"present", "missing", "unknown", "nonregular", "over_limit"}
                if (result.get("success") is not True or result.get("scope") != "checkout_config_metadata"
                        or result.get("root") != root or result.get("effective_settings_checked") is not False
                        or not isinstance(result.get("project_layer"), str) or result["project_layer"] not in states
                        or not isinstance(result.get("worktree_layer"), str) or result["worktree_layer"] not in states
                        or set(result) != {"success", "scope", "root", "project_layer",
                                           "worktree_layer", "effective_settings_checked"}):
                    raise ValueError("Project configuration metadata scope or shape mismatch")
                return result
            result = bridge.scoped_read(control, "/api/project/config", root)
            if result.get("root") != root:
                raise ValueError("Project configuration root mismatch")
            route_project = _rag_route_project(bridge, control, root)
            return {**result, "rag_route_project": route_project,
                    "rag_route_devices": _rag_route_devices(control) if _rag_can_stage(route_project) else None}
        return bridge.scoped_read(control, "/api/coord/worktrees", root)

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
