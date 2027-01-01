"""Named operation dispatch for the native desktop bridge."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import math
import os
import stat
import uuid
from pathlib import Path
from typing import Any


def _cached_business_progress(value: Any) -> dict[str, Any] | None:
    """Admit only the tiny typed cached receipt, never arbitrary project-card content."""
    if value is None:
        return None
    invalid = "Invalid cached business progress receipt."
    states = {"recorded", "partial", "no_project_card", "invalid_card", "card_too_large", "not_reported", "unavailable"}
    if (not isinstance(value, dict) or value.get("scope") != "selected_project_cached_card_metadata"
            or value.get("source_freshness_checked") is not False
            or not isinstance(value.get("state"), str) or value["state"] not in states):
        raise RuntimeError(invalid)
    timestamp = value.get("card_updated_at")
    if timestamp is not None and not (
        (type(timestamp) is int and 0 < timestamp < (1 << 63))
        or (type(timestamp) is float and math.isfinite(timestamp) and timestamp > 0)
    ):
        raise RuntimeError(invalid)
    pending = value.get("synthesis_pending")
    if pending is not None and type(pending) is not bool:
        raise RuntimeError(invalid)
    receipt = {key: value.get(key) for key in ("scope", "state", "card_updated_at",
                                               "source_freshness_checked", "synthesis_pending")}
    for section, counts, flags, enums in (
        ("source_scan", ("scanned_files", "skipped_files", "limited_files", "current_file_observations_processed"), (),
         {"status": {"pending", "complete", "partial", "authorization_unavailable", "publication_unavailable", "unknown"},
          "last_failure_code": {"not_authorized", "not_shared", "uninitialized", "changed",
                                "source_unavailable", "source_changed", "source_read_error", "writer_unavailable",
                                "analysis_limited", "unexpected_publication_outcome"}}),
        ("page_scan", ("processed_files", "generated_pages", "failed_pages", "truncated_files", "uncited_evidence"), (),
         {"status": {"pending", "complete", "partial", "disabled"}}),
        ("coverage", ("source_files", "files_with_current_cards", "files_with_business_evidence"),
         ("truncated", "complete", "source_check_limit_reached"), {}),
    ):
        source = value.get(section)
        if source is None:
            receipt[section] = None
            continue
        if not isinstance(source, dict):
            raise RuntimeError(invalid)
        selected = {}
        for key in (*counts, *flags, *enums):
            if key not in source:
                continue
            field = source[key]
            if key in counts:
                valid = type(field) is int and 0 <= field < (1 << 63)
            elif key in flags:
                valid = type(field) is bool
            else:
                valid = isinstance(field, str) and field in enums[key]
            if not valid:
                raise RuntimeError(invalid)
            selected[key] = field
        receipt[section] = selected or None
    coverage = receipt["coverage"] or {}
    if "source_files" in coverage and any(
        coverage.get(key, 0) > coverage["source_files"]
        for key in ("files_with_current_cards", "files_with_business_evidence")
    ):
        raise RuntimeError(invalid)
    if value["state"] not in {"recorded", "partial"} and any(
        receipt[key] is not None for key in ("source_scan", "page_scan", "coverage", "synthesis_pending")
    ):
        raise RuntimeError(invalid)
    return receipt


def dispatch(bridge: Any, control: Any, request: dict[str, Any], progress=None) -> Any:
    """No caller-supplied route, executable, shell, or arbitrary action payload."""
    op = request.get("op")
    args = request.get("args", {})
    if not isinstance(args, dict):
        raise ValueError("args must be an object")

    if op == "training_job_control":
        import re

        if (set(args) != {"job_id", "revision", "operation", "confirmed"}
                or args["confirmed"] is not True
                or type(args["job_id"]) is not str
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", args["job_id"]) is None
                or type(args["revision"]) is not int or args["revision"] < 1
                or args["operation"] not in ("pause", "resume", "cancel")):
            raise ValueError("Confirm a valid training job and revision.")
        return bridge.checked_post(control, "/api/model-training/control", {
            "job_id": args["job_id"], "expected_revision": args["revision"],
            "operation": args["operation"],
        })

    if op == "training_teacher_control":
        import re

        if (set(args) != {"queue_id", "revision", "operation", "confirmed"}
                or args["confirmed"] is not True
                or type(args["queue_id"]) is not str
                or re.fullmatch(r"[0-9a-f]{32}", args["queue_id"]) is None
                or type(args["revision"]) is not int or args["revision"] < 1
                or args["operation"] not in ("pause", "resume", "cancel", "requeue")):
            raise ValueError("Confirm a valid teacher queue item and revision.")
        return bridge.checked_post(control, "/api/model-training/teacher/queue", {
            "action": "control", "queue_id": args["queue_id"], "expected_revision": args["revision"],
            "operation": args["operation"], "confirm": args["operation"],
        })

    if op == "training_teacher_schedule":
        if (set(args) != {"confirmed", "task"} or args["confirmed"] is not True
                or args["task"] not in ("decision", "embedding", "preprocessing")):
            raise ValueError("Confirm one supported teacher task.")
        return bridge.checked_post(control, "/api/model-training/teacher/run", {
            "action": "schedule_next", "limit": 1, "offset": 0, "task": args["task"],
        })

    if op == "preprocess_business_progress":
        from tools.desktop_dispatch_observability import checked_get
        from urllib.parse import urlencode

        if set(args) != {"root"} or not isinstance(args["root"], str) or not Path(args["root"]).is_absolute():
            raise ValueError("Select one explicit project root.")
        root = bridge.explicit_root(args["root"])
        result = checked_get(control, "/api/preprocess/status?" + urlencode({"root": root}))
        rows = result.get("projects")
        if (result.get("snapshot_stale") is True or not isinstance(rows, list) or len(rows) != 1
                or not isinstance(rows[0], dict) or rows[0].get("root") != root):
            raise RuntimeError("Preprocessing response does not match the requested project scope.")
        progress = _cached_business_progress(rows[0].get("business_logic_progress"))
        # Do not forward the general project-status row or mistake an older
        # runtime's missing field for an empty or completed business scan.
        return {"success": True, "root": root, "business_logic_progress": progress}

    if op == "preprocess_vector_coverage":
        if set(args) != {"root"}:
            raise ValueError("Select one explicit project root.")
        root = bridge.explicit_root(args.get("root"))
        return bridge.checked_post(control, "/api/preprocess", {
            "action": "status", "root": root, "include_vector_coverage": True,
        })

    if op == "architecture_graph":
        from tools.desktop_dispatch_observability import checked_get
        from urllib.parse import urlencode

        raw_roots = args.get("roots")
        if set(args) != {"roots"} or not isinstance(raw_roots, list) or not 2 <= len(raw_roots) <= 12:
            raise ValueError("Select two to twelve explicit repository roots.")
        roots = [bridge.explicit_root(root) for root in raw_roots]
        if len(set(map(os.path.normcase, roots))) != len(roots):
            raise ValueError("Duplicate repository roots.")
        result = checked_get(control, "/api/cross_project_graph?" + urlencode({"roots": roots}, doseq=True))
        expected = set(roots)

        def check_roots(rows):
            return (isinstance(rows, list) and len(rows) == len(expected)
                    and all(isinstance(row, dict) and isinstance(row.get("root"), str) for row in rows)
                    and {row["root"] for row in rows} == expected)

        if not check_roots(result.get("nodes")):
            raise RuntimeError("Architecture response does not match the requested project scope.")
        coverage = result.get("coverage")
        if coverage is not None and (not isinstance(coverage, dict) or not check_roots(coverage.get("roots"))):
            raise RuntimeError("Architecture coverage does not match the requested project scope.")
        edges, evidence = result.get("edges"), result.get("evidence", [])
        if (not isinstance(edges, list) or not isinstance(evidence, list)
            or any(not isinstance(row, dict) or row.get("from") not in roots or row.get("to") not in roots
                   or row.get("from") == row.get("to") for row in edges)
            or any(not isinstance(row, dict) or row.get("root") not in roots for row in evidence)):
            raise RuntimeError("Architecture evidence contains an invalid project scope.")
        return result

    if op == "tray_snapshot":
        status = control.read("Overview", desktop_monitor=True)
        resources = control.read("Tray resources", desktop_monitor=True)
        try:
            gpu = control.read("GPU", desktop_monitor=True)
        except Exception:
            gpu = {"available": False}
        if not isinstance(gpu, dict):
            gpu = {"available": False}
        reservation = resources.get("gpu_reservation") if isinstance(resources, dict) else None
        if not (
            isinstance(resources, dict)
            and resources.get("success") is True
            and isinstance(reservation, dict)
            and reservation.get("success") is True
        ):
            reservation = {
                "success": False,
                "state": "unknown",
                "error": "GPU reservation status unavailable",
            }
        gpu["gpu_reservation"] = reservation
        return {
            "status": status,
            "resources": resources,
            "gpu": gpu,
        }

    if op == "retrieval_review":
        from tools.desktop_dispatch_retrieval_review import dispatch_review

        return dispatch_review(control, args)

    if op in {"model_manage", "compare", "benchmark_run", "eval_suite", "eval_drift",
              "prompt_eval", "evaluation_report", "evaluation_record"}:
        from tools.desktop_dispatch_models import dispatch_models

        return dispatch_models(bridge, control, op, args)

    if op in {"desktop_autostart", "project", "memory_find", "memory_get", "memory_quarantine", "task_gate",
              "endpoint_reset", "task", "task_create", "memory_record", "memory_delete",
              "plan_create", "global_preprocess", "feature", "incident_record_preview",
              "incident_record_save", "incident_list", "incident_find", "telemetry",
              "config_reset", "instruction_manifest"}:
        from tools.desktop_dispatch_state import dispatch_state

        return dispatch_state(bridge, control, op, args)

    if op in {"session_briefing", "plan_bind_task", "plan_update", "plan_archive",
              "plan_task_create", "plan_task_edit", "plan_task_move", "plan_task_delete",
              "lease_release", "semaphore_acquire", "semaphore_release", "worktree_prune",
              "worktree_release", "plans", "plan_catalog", "plan_board", "plan_detail", "plan_validate",
              "worktrees", "project_config", "project_config_update", "rag_route_action", "semaphores"}:
        from tools.desktop_dispatch_coordination import dispatch_coordination

        return dispatch_coordination(bridge, control, op, args)

    if op in {"log_sources", "repair_priorities", "swarm_page", "swarm_detail", "task_blackboard", "daemon_status", "registered_operations"}:
        from tools.desktop_dispatch_observability import dispatch_observability

        return dispatch_observability(bridge, control, op, args)

    if op in {"timeline_page", "activity_page", "log_tail", "trace_page", "task_page", "event_page", "event_stream",
              "trace_detail", "trace_content", "trace_metrics", "trace_export"}:
        from tools.desktop_dispatch_activity import dispatch_activity

        return dispatch_activity(bridge, control, op, args, progress)

    if op == "laya_curation":
        from tools.desktop_dispatch_laya import dispatch_laya

        return dispatch_laya(control, args)

    if op in {"operator_catalog", "operator_run"}:
        from tools.desktop_operator import build_argv, catalog
        if op == "operator_catalog":
            return catalog()
        argv, spec = build_argv(args)
        if args.get("name") == "Inspect business test receipt":
            fields = args["fields"]
            payload = {"action": "inspect_test_receipt", "root": str(Path(args["root"]).expanduser().resolve(strict=True)),
                       "kind": fields["kind"], "record_id": fields["record-id"],
                       "task_id": fields["task-id"], "command_id": fields["command-id"]}
            return bridge.checked_desktop_post(control, "/api/repo/knowledge/manage", payload, timeout=30)
        if args.get("name") in {"Private chat list", "Private chat get", "Private chat ask", "Private chat delete"}:
            name, fields = args["name"], args.get("fields", {})
            action = {"Private chat list": "chat_list", "Private chat get": "chat_get",
                      "Private chat ask": "save_chat_ask", "Private chat delete": "save_chat_delete"}[name]
            payload = {"action": action, "root": str(Path(args["root"]).expanduser().resolve(strict=True))}
            if name != "Private chat list":
                payload["chat_id"] = fields["chat-id"]
            if name == "Private chat get":
                payload["offset"] = int(fields["offset"])
            if name in {"Private chat ask", "Private chat delete"}:
                payload.update(expected_revision=int(fields["expected-revision"]),
                               operation_id=fields["operation-id"], apply=True)
            if name == "Private chat ask":
                payload.update(question=fields["question"], follow_up=fields.get("follow-up") is True)
            return bridge.checked_desktop_post(control, "/api/repo/knowledge/manage", payload, timeout=spec.timeout)
        if args.get("name") == "Refresh project business logic":
            return bridge.checked_post(control, "/api/preprocess", {
                "root": str(Path(args["root"]).expanduser().resolve(strict=True)),
                "action": "refresh_business_logic",
            }, timeout=spec.timeout)
        if args.get("name") == "Export project business logic":
            from local_ai_hub.business_logic_export import export_project_business_logic
            from local_ai_hub.config import load_config
            from local_ai_hub.repository_scope import authorized_repository_root
            from local_ai_hub.state_paths import configured_state_dir

            config = load_config(control.config, probe_hardware=False)
            root = authorized_repository_root(config, args["root"])
            output = Path(args["fields"]["output"])
            if not output.is_absolute() or output.suffix.lower() != ".md" or not output.parent.is_dir():
                raise ValueError("Choose a new absolute Markdown destination in an existing directory")
            if output.exists():
                raise ValueError("The destination already exists; choose a new file")
            index = configured_state_dir(config, create=False) / "preprocess.sqlite3"
            export_project_business_logic(Path(root), index, output)
            return {"success": True, "output": str(output), "message": "Business logic exported"}
        if args.get("name") == "Knowledge query":
            # The live query also projects current preprocessing drafts and
            # verifies source freshness. The offline CLI only reads declarations.
            fields = args["fields"]
            return bridge.checked_post(control, "/api/repo/knowledge/query", {
                "root": str(Path(args["root"]).expanduser().resolve(strict=True)),
                "query": fields["query"],
                "limit": int(fields.get("limit") or 4),
            }, timeout=spec.timeout)
        result = control._cli(argv, timeout=spec.timeout, structured=True)
        if (args.get("name") == "Knowledge sync status" and result.get("exit_code") == 1
                and isinstance(result.get("report"), dict)
                and result["report"].get("complete") is True
                and result["report"].get("state") == "local_changes"):
            result["success"] = True
        return result
    if op in {"bundle_import", "bundle_export", "diagnostics_export"}:
        return bridge.transfer(control, op, args, progress)
    if op == "doctor":
        result = bridge.checked_post(control, "/api/doctor", {}, timeout=120.0)
        if result.get("success") is not True or not isinstance(result.get("checks"), list):
            raise RuntimeError("Invalid diagnostics report")
        return result
    if op in {"update_status", "update_check", "update_install"}:
        # Native-only fixed local route, with a server-side loopback/non-browser guard.
        if op != "update_status" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        body = None
        if op == "update_check":
            body = {"action": "check"}
        if op == "update_install":
            body = {"action": "install", "version": bridge.text_field(args, "version", 50),
                    "revision": bridge.text_field(args, "revision", 40), "confirm_restart": True}
        client = control._client()
        connection = None
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            connection = http.client.HTTPConnection("127.0.0.1", client._http_port, timeout=30)
            headers = {"X-LocalAI-Client": "desktop", "Content-Type": "application/json",
                       "X-LocalAI-Agent": client.agent, "X-LocalAI-Request-ID": "req_" + uuid.uuid4().hex[:12]}
            connection.request("GET" if body is None else "POST", "/api/updates",
                               None if body is None else json.dumps(body).encode(), headers)
            response = connection.getresponse()
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise RuntimeError("Update response too large")
            result = json.loads(raw)
            if response.status not in {200, 202} or result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Update operation not confirmed"))
            return result
        finally:
            if connection is not None:
                connection.close()
            client.close()
    if op == "vision_artifact_list":
        payload = {"kind": "frontend-review-bundle", "limit": 20}
        if "cursor" in args:
            cursor = args["cursor"]
            if (not isinstance(cursor, dict) or set(cursor) != {"created_at", "artifact_id"}
                    or isinstance(cursor["created_at"], bool)
                    or not isinstance(cursor["created_at"], (int, float))
                    or not math.isfinite(cursor["created_at"])
                    or not isinstance(cursor["artifact_id"], str)
                    or len(cursor["artifact_id"]) != 28
                    or not cursor["artifact_id"].startswith("art_")
                    or any(char not in "0123456789abcdef" for char in cursor["artifact_id"][4:])):
                raise ValueError("Invalid vision artifact cursor")
            payload["cursor"] = cursor
        return bridge.checked_post(control, "/api/artifact/list", payload)
    if op == "vision_bundle_review":
        artifact_id = args.get("artifact_id")
        if (args.get("confirmed") is not True or args.get("review_ready") is not True
                or args.get("kind") != "frontend-review-bundle"
                or not isinstance(artifact_id, str) or len(artifact_id) != 28
                or not artifact_id.startswith("art_")
                or any(char not in "0123456789abcdef" for char in artifact_id[4:])):
            raise ValueError("Select a server-listed review-ready frontend bundle and confirm it")
        prompt = bridge.text_field(args, "prompt", 12000)
        return bridge.checked_post(control, "/api/task/vision", {
            "bundle_artifact_id": artifact_id, "prompt": prompt}, timeout=360.0)
    if op in {"vision_inspect", "vision_review"}:
        if op == "vision_review" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        selected = bridge.text_field(args, "file", 4096)
        file = Path(selected).expanduser()
        if not file.is_file():
            raise ValueError("Choose an existing PNG, JPEG or WebP of at most 8 MiB")
        # Check the opened descriptor, not only the path. Nonblocking open on
        # POSIX avoids hanging if a regular file is replaced by a FIFO.
        fd = os.open(file, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > bridge.MAX_VISION_IMAGE_BYTES:
                raise ValueError("Choose an existing PNG, JPEG or WebP of at most 8 MiB")
            raw = source.read(bridge.MAX_VISION_IMAGE_BYTES + 1)
        if len(raw) > bridge.MAX_VISION_IMAGE_BYTES:
            raise ValueError("Image exceeds 8 MiB")
        mime, width, height = bridge.validate_vision_image(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if op == "vision_inspect":
            receipt = {"success": True, "file": selected, "image_sha256": digest,
                       "mime": mime, "size_bytes": len(raw), "width": width, "height": height}
            if args.get("local_preview") is True:
                # The desktop removes this small, local-only raster before
                # recording the receipt. Never reopen the path for the preview.
                from io import BytesIO
                from PIL import Image, ImageOps

                with Image.open(BytesIO(raw)) as original:
                    preview = ImageOps.exif_transpose(original)
                    preview.thumbnail((256, 160))
                    receipt["local_preview"] = {
                        "width": preview.width, "height": preview.height,
                        "rgba": preview.convert("RGBA").tobytes().hex(),
                    }
            return receipt
        prompt = bridge.text_field(args, "prompt", 12000)
        if args.get("image_sha256") != digest:
            raise ValueError("Image changed or was not inspected; inspect the file again")
        image = "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")
        return bridge.checked_post(control, "/api/task/vision", {"prompt": prompt, "source": "upload",
                            "image": image}, timeout=360.0)
    if op in {"async_job", "work_order"}:
        action = bridge.text_field(args, "action", 20)
        if op == "work_order" and action == "inventory":
            status = args.get("status", "")
            limit = args.get("limit", 50)
            offset = args.get("offset", 0)
            sort = args.get("sort", "created_at")
            descending = args.get("descending", True)
            if (not isinstance(status, str) or len(status) > 32 or status != status.strip()
                    or "\x00" in status):
                raise ValueError("Invalid work-order status filter")
            if type(limit) is not int or limit not in (25, 50, 100):
                raise ValueError("Invalid work-order inventory limit")
            if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
                raise ValueError("Invalid work-order inventory offset")
            if not isinstance(sort, str) or sort not in {"created_at", "updated_at", "state"} or type(descending) is not bool:
                raise ValueError("Invalid work-order inventory sort")
            return bridge.checked_post(control, "/api/work-orders", {
                "action": "inventory", "root": bridge.explicit_root(args.get("root")),
                "status": status, "limit": limit, "offset": offset, "sort": sort, "descending": descending,
            })
        if op == "async_job" and action == "inventory":
            state = args.get("state", "")
            job_action = args.get("job_action", "")
            since_seconds = args.get("since_seconds", 0)
            limit = args.get("limit", 50)
            offset = args.get("offset", 0)
            sort = args.get("sort", "created_at")
            descending = args.get("descending", True)
            if (not isinstance(state, str) or len(state) > 32 or state != state.strip()
                    or "\x00" in state):
                raise ValueError("Invalid async-job state filter")
            if (not isinstance(job_action, str) or len(job_action) > 32 or job_action != job_action.strip()
                    or "\x00" in job_action):
                raise ValueError("Invalid async-job action filter")
            if type(since_seconds) is not int or since_seconds not in (0, 3600, 86400, 604800, 2592000):
                raise ValueError("Invalid async-job time filter")
            if type(limit) is not int or limit not in (25, 50, 100):
                raise ValueError("Invalid async-job inventory limit")
            if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
                raise ValueError("Invalid async-job inventory offset")
            if (not isinstance(sort, str) or sort not in {"created_at", "updated_at", "state", "action"}
                    or type(descending) is not bool):
                raise ValueError("Invalid async-job inventory sort")
            return bridge.checked_post(control, "/api/async-jobs", {
                "action": "inventory", "root": bridge.explicit_root(args.get("root")),
                "state": state, "job_action": job_action, "since_seconds": since_seconds,
                "limit": limit, "offset": offset, "sort": sort, "descending": descending,
            })
        if action not in ({"status", "result", "cancel", "retry"} if op == "async_job" else {"status", "get", "cancel", "continue"}):
            raise ValueError("Unsupported work action")
        if action in {"cancel", "continue", "retry"} and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        payload = {"action": action, "job_id" if op == "async_job" else "work_id": bridge.text_field(args, "id", 200)}
        if action == "continue":
            payload["answer"] = bridge.text_field(args, "answer", 12000)
        if action == "retry":
            payload.update(root=bridge.explicit_root(args.get("root")), confirmed=True)
        return bridge.checked_post(control, "/api/async-jobs" if op == "async_job" else "/api/work-orders", payload)
    if op == "recovery_journal_inventory":
        state = args.get("state", "")
        journal_action = args.get("journal_action", "")
        since_seconds = args.get("since_seconds", 0)
        limit = args.get("limit", 50)
        offset = args.get("offset", 0)
        sort = args.get("sort", "updated_at")
        descending = args.get("descending", True)
        if (not isinstance(state, str) or state not in {"", "running", "done", "failed", "abandoned"}
                or not isinstance(journal_action, str) or len(journal_action) > 128
                or journal_action != journal_action.strip() or "\x00" in journal_action):
            raise ValueError("Invalid recovery journal filter")
        if type(since_seconds) is not int or since_seconds not in (0, 3600, 86400, 604800, 2592000):
            raise ValueError("Invalid recovery journal time filter")
        if type(limit) is not int or limit not in (25, 50, 100):
            raise ValueError("Invalid recovery journal page size")
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("Invalid recovery journal offset")
        if not isinstance(sort, str) or sort not in {"created_at", "updated_at", "state", "action"} or type(descending) is not bool:
            raise ValueError("Invalid recovery journal sort")
        return bridge.checked_post(control, "/api/recovery-journal", {
            "action": "inventory", "state": state, "journal_action": journal_action,
            "since_seconds": since_seconds, "limit": limit, "offset": offset,
            "sort": sort, "descending": descending,
        })
    if op == "settings_batch":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        settings = args.get("settings")
        from local_ai_hub.operator_settings_contracts import operator_settings_patch
        if not isinstance(settings, dict) or not settings or len(settings) > 20:
            raise ValueError("Choose 1–20 settings")
        if "telemetry.mode" in settings:
            raise ValueError("Live telemetry mode uses its separate control")
        operator_settings_patch(settings)
        revision = bridge.text_field(args, "expected_revision", 64)
        if len(revision) != 64 or any(char not in "0123456789abcdef" for char in revision):
            raise ValueError("Reload settings before saving")
        return bridge.checked_post(control, "/api/config/update", {"action": "update", "settings": settings,
                            "expected_revision": revision})
    if op == "setting":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        key = bridge.text_field(args, "key", 100)
        value = args.get("value")
        from local_ai_hub.operator_settings_contracts import operator_settings_patch
        operator_settings_patch({key: value})
        revision = bridge.text_field(args, "expected_revision", 64)
        if len(revision) != 64 or any(char not in "0123456789abcdef" for char in revision):
            raise ValueError("Reload settings before saving")
        return bridge.checked_post(control, "/api/config/update", {"action": "update", "settings": {key: value},
                            "expected_revision": revision})
    if op == "probe":
        result = {"online": control.online()}
        if result["online"] and args.get("inventory_watch") is True:
            from local_ai_hub.config import load_config
            from local_ai_hub.state_paths import configured_state_dir

            try:
                result["inventory_state_dir"] = str(configured_state_dir(
                    load_config(control.config, probe_hardware=False), create=False,
                ).resolve())
            except (OSError, RuntimeError, TypeError, ValueError):
                pass  # The connection check is independent of the optional local watch.
        return result
    if op == "read":
        view = bridge.text_field(args, "view", 100)
        if view == "Knowledge" and "knowledge_metadata_preview" in args:
            from urllib.parse import urlencode
            from tools.desktop_dispatch_observability import checked_get

            root = bridge.explicit_root(args.get("root"))
            if args.get("knowledge_metadata_preview") is not True or set(args) != {"view", "root", "knowledge_metadata_preview"}:
                raise ValueError("Invalid declaration metadata request")
            result = checked_get(control, "/api/repo/knowledge/metadata-preview?" + urlencode({"root": root}))
            if (result.get("success") is not True or result.get("root") != root
                    or result.get("scope") != "declared_knowledge_metadata"
                    or result.get("record_limit") != 12 or result.get("kind_limit") != 2
                    or not isinstance(result.get("kinds"), list) or len(result["kinds"]) > 11):
                raise ValueError("Declaration metadata scope or shape mismatch")
            return result
        if view == "Changes & commits" and "cached_git_metadata" in args:
            from urllib.parse import urlencode
            from tools.desktop_dispatch_observability import checked_get

            root = bridge.explicit_root(args.get("root"))
            if args.get("cached_git_metadata") is not True or set(args) != {"view", "root", "cached_git_metadata"}:
                raise ValueError("Invalid cached Git metadata request")
            result = checked_get(control, "/api/repo/state?" + urlencode({
                "root": root, "cached_git_metadata": "true",
            }))
            if (result.get("success") is not True or result.get("root") != root
                    or result.get("scope") != "recorded_root_git_observation"
                    or result.get("current_state_checked") is not False):
                raise ValueError("Cached Git metadata scope or shape mismatch")
            return result
        if view == "File leases" and "preview" in args:
            from urllib.parse import urlencode
            from local_ai_hub.leases import LEASE_PREVIEW_LIMIT

            root = bridge.explicit_root(args.get("root"))
            if (set(args) != {"view", "root", "preview", "limit"} or args["preview"] is not True
                    or type(args["limit"]) is not int or args["limit"] != LEASE_PREVIEW_LIMIT):
                raise ValueError("Invalid physical lease preview request")
            client = control._client()
            try:
                if not client._online(timeout=2.0):
                    raise RuntimeError("Hub is not reachable.")
                result = client.get("/api/leases?" + urlencode({
                    "root": root, "preview": "true", "limit": LEASE_PREVIEW_LIMIT,
                }), timeout=15.0, requires_heavy_work=False)
                if (result.get("success") is not True or result.get("scope") != "physical_repository"
                        or result.get("root") != root or result.get("limit") != LEASE_PREVIEW_LIMIT
                        or result.get("waits_included") is not False
                        or not isinstance(result.get("leases"), list) or len(result["leases"]) > LEASE_PREVIEW_LIMIT):
                    raise RuntimeError("Physical lease preview scope not confirmed")
                return result
            finally:
                client.close()
        if view == "RAG search":
            root = bridge.explicit_root(args.get("root"))
            query = bridge.text_field(args, "query", 2000)
            from local_ai_hub.process_utils import canonical_workspace_id

            return bridge.checked_post(
                control,
                "/api/rag/search",
                {
                    "root": root,
                    "workspace": canonical_workspace_id(root),
                    "query": query,
                    "top_k": 8,
                },
                timeout=120.0,
                cancel_on_disconnect=True,
            )
        page_args = (
            {key: args[key] for key in ("limit", "offset", "query") if key in args}
            if view == "Search workspaces"
            else {key: args[key] for key in ("limit", "offset") if key in args}
            if view == "Active requests"
            else {"offset": args["offset"]} if view == "Trace index" and "offset" in args
            else {"before": args["before"]} if view == "Activity" and "before" in args
            else {}
        )
        return control.read(view, args.get("root", ""), args.get("period", "process"),
                            after=args.get("after", 0), **page_args)
    if op == "lifecycle":
        action = bridge.text_field(args, "action", 20)
        if action != "start" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        return control.lifecycle(action)
    if op == "mode":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        return control.mode(bridge.text_field(args, "mode", 20))
    if op == "maintenance":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        return control.maintenance(bridge.text_field(args, "action", 100))
    raise ValueError("Unsupported desktop operation")
