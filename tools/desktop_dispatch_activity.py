"""Bounded native activity, history and trace read operations."""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode


def dispatch_activity(bridge: Any, control: Any, op: str, args: dict[str, Any], progress=None) -> Any:
    if op == "activity_page":
        after = args.get("after", 0)
        before = args.get("before")
        if type(after) is not int or not 0 <= after < (1 << 63):
            raise ValueError("Invalid activity cursor")
        if before is not None and (type(before) is not int or not 1 <= before < (1 << 63) or after != 0):
            raise ValueError("Invalid activity cursor")
        return control.activity_page(after=after, before=before)

    if op == "timeline_page":
        before = args.get("before", 0)
        limit = args.get("limit", 100)
        event_type = args.get("event_type")
        search = args.get("search")
        if type(before) is not int or not 0 <= before <= (1 << 63) - 1:
            raise ValueError("Invalid telemetry cursor")
        if type(limit) is not int or limit not in (50, 100, 250):
            raise ValueError("Invalid telemetry page size")
        if event_type not in (None, "http"):
            raise ValueError("Invalid telemetry event type")
        if search is not None and (not isinstance(search, str) or len(search) > 200):
            raise ValueError("Invalid telemetry search")
        search = search.strip() if isinstance(search, str) else ""
        query = {
            "limit": limit,
            **({"before_id": before} if before else {}),
            **({"event_type": event_type} if event_type else {}),
            **({"search": search} if search else {}),
        }
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            result = client.get("/api/telemetry/timeline?" + urlencode(query),
                                timeout=15.0, requires_heavy_work=False)
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Telemetry history unavailable"))
            rows = result.get("timeline")
            more = result.get("has_more")
            cursor = result.get("next_cursor")
            if not isinstance(rows, list) or len(rows) > limit or type(more) is not bool:
                raise RuntimeError("Malformed telemetry page")
            ids = [row.get("id") if isinstance(row, dict) else None for row in rows]
            if (any(type(item) is not int or item <= 0 or (before and item >= before) for item in ids)
                    or ids != sorted(set(ids))
                    or (more and (not ids or type(cursor) is not int or cursor != ids[0]))
                    or (not more and cursor is not None)):
                raise RuntimeError("Malformed telemetry cursor sequence")
            return result
        finally:
            client.close()

    if op == "log_tail":
        from tools.desktop_dispatch_observability import checked_get, log_cursor, log_source, validate_recording_metadata

        lines = args.get("lines", 250)
        if type(lines) is not int or lines not in {100, 250, 500}:
            raise ValueError("Log tail requires 100, 250 or 500 lines")
        params = {"lines": lines}
        if "source" in args:
            params["source"] = log_source(args["source"])
        if "before" in args:
            params["before"] = log_cursor(args["before"])
        result = checked_get(control, "/api/logs/tail?" + urlencode(params))
        entries = result.get("lines")
        if (not isinstance(entries, list) or len(entries) > lines
                or any(not isinstance(line, str) for line in entries)):
            raise RuntimeError("Invalid log tail response")
        validate_recording_metadata(result.get("source"), result)
        if "source" in args or "before" in args:
            more, cursor = result.get("has_more"), result.get("next_cursor")
            if (result.get("source") != args.get("source", "hub")
                    or "before" not in result or result["before"] != args.get("before")
                    or type(result.get("available")) is not bool or type(more) is not bool
                    or (not more and cursor is not None)
                    or (result.get("available") is False and (entries or more))):
                raise RuntimeError("Invalid log page identity or continuation")
            if more:
                try:
                    log_cursor(cursor)
                except ValueError as exc:
                    raise RuntimeError("Invalid log page cursor") from exc
                if cursor == args.get("before"):
                    raise RuntimeError("Log page cursor did not advance")
        return result

    if op == "trace_page":
        offset = args.get("offset", 0)
        minimum = args.get("min_duration_ms", 0)
        query = args.get("query", "")
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("Invalid trace offset")
        if type(minimum) is not int or not 0 <= minimum <= 86400000:
            raise ValueError("Invalid trace duration")
        if not isinstance(query, str) or len(query) > 160 or "\x00" in query:
            raise ValueError("Invalid trace query")
        params: dict[str, Any] = {"limit": 100, "offset": offset, "min_duration_ms": minimum}
        if query.strip():
            params["query"] = query.strip()
        for key in ("kind", "state", "agent", "model", "action", "request_id"):
            value = args.get(key, "")
            max_length = 64 if key == "action" else 160 if key == "request_id" else 200
            if not isinstance(value, str) or len(value) > max_length:
                raise ValueError("Invalid trace filter: " + key)
            if value:
                params[key] = value
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            result = client.get("/api/debug-traces?" + urlencode(params), timeout=15.0, requires_heavy_work=False)
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Trace page unavailable"))
            return result
        finally:
            client.close()

    if op == "task_page":
        root = bridge.explicit_root(args.get("root"))
        if "managed_process_metadata_preview" in args:
            from tools.desktop_dispatch_observability import checked_get

            if args.get("managed_process_metadata_preview") is not True or set(args) != {"root", "managed_process_metadata_preview"}:
                raise ValueError("Invalid recorded process metadata request")
            result = checked_get(control, "/api/agent-state/tasks?" + urlencode({
                "root": root, "managed_process_metadata_preview": "true",
            }))
            if (result.get("success") is not True or result.get("root") != root
                    or result.get("scope") != "recorded_checkout_process_metadata"
                    or result.get("live_status_checked") is not False
                    or result.get("task_limit") != 5 or result.get("process_limit") != 3
                    or result.get("registry_scan_limit") != 128 or not isinstance(result.get("tasks"), list)
                    or len(result["tasks"]) > 5):
                raise ValueError("Recorded process metadata scope or shape mismatch")
            return result
        if "event_metadata_preview" in args:
            from tools.desktop_dispatch_observability import checked_get

            if args.get("event_metadata_preview") is not True or set(args) != {"root", "event_metadata_preview"}:
                raise ValueError("Invalid task event metadata request")
            result = checked_get(control, "/api/agent-state/tasks?" + urlencode({
                "root": root, "event_metadata_preview": "true",
            }))
            if (result.get("success") is not True or result.get("root") != root
                    or result.get("scope") != "recorded_checkout_event_metadata"
                    or result.get("task_limit") != 5 or result.get("event_scan_limit") != 10
                    or result.get("event_limit") != 3 or not isinstance(result.get("tasks"), list)
                    or len(result["tasks"]) > 5):
                raise ValueError("Task event metadata scope or shape mismatch")
            return result
        if "board_metadata_preview" in args:
            from tools.desktop_dispatch_observability import checked_get

            if args.get("board_metadata_preview") is not True or set(args) != {"root", "board_metadata_preview"}:
                raise ValueError("Invalid task board metadata request")
            result = checked_get(control, "/api/agent-state/tasks?" + urlencode({
                "root": root, "board_metadata_preview": "true",
            }))
            if (result.get("success") is not True or result.get("root") != root
                    or result.get("scope") != "recorded_checkout_board_metadata"
                    or result.get("task_limit") != 5 or result.get("section_limit") != 3
                    or not isinstance(result.get("tasks"), list) or len(result["tasks"]) > 5):
                raise ValueError("Task board metadata scope or shape mismatch")
            return result
        offset = args.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("Invalid task offset")
        query = args.get("query", "")
        if not isinstance(query, str) or len(query) > 4096:
            raise ValueError("Invalid task query")
        status = args.get("status", "")
        if type(status) is not str:
            raise ValueError("Invalid task status filter")
        if status:
            from local_ai_hub.agent_task_models import TaskStatus

            if status not in {item.value for item in TaskStatus}:
                raise ValueError("Invalid task status filter")
        limit = args.get("limit", 100)
        if type(limit) is not int or limit not in (25, 50, 100, 250):
            raise ValueError("Invalid task page size")
        include_counts = args.get("include_counts", True)
        if type(include_counts) is not bool:
            raise ValueError("Invalid task count option")
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            result = client.get("/api/agent-state/tasks?" + urlencode({
                "root": root, "limit": limit, "offset": offset,
                "include_stale": "true", "query": query,
                "include_counts": str(include_counts).lower(),
                **({"status": status} if status else {}),
                **({"history": "true"} if args.get("history") is True else {}),
            }), timeout=15.0, requires_heavy_work=False)
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Task page unavailable"))
            rows, more, next_offset = result.get("tasks"), result.get("has_more"), result.get("next_offset")
            if (not isinstance(rows, list) or len(rows) > limit or type(more) is not bool
                    or type(next_offset) is not int or not offset <= next_offset <= (1 << 31) - 1
                    or result.get("offset") != offset or result.get("limit") != limit):
                raise RuntimeError("Malformed task page")
            # Incomplete bounded scans can report has_more but make no progress.
            # Preserve that evidence without looping or guessing an offset.
            return result
        finally:
            client.close()

    if op == "event_page" or op == "event_stream":
        root = bridge.explicit_root(args.get("root"))
        stream = bridge.text_field(args, "stream", 200)
        cursor = args.get("after", 0)
        if type(cursor) is not int or not 0 <= cursor <= (1 << 63) - 1:
            raise ValueError("Invalid event cursor")
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            if op == "event_page":
                result = client.get("/api/agent-state/events?" + urlencode({
                    "root": root, "stream_id": stream, "after_seq": cursor, "limit": 100,
                    **({"history": "true"} if args.get("history") is True else {}),
                }), timeout=15.0, requires_heavy_work=False)
                if result.get("success") is not True:
                    raise RuntimeError(str(result.get("error") or "Event history unavailable"))
                return result
            events: list[dict[str, Any]] = []
            controls: list[dict[str, Any]] = []
            next_seq = cursor
            size = 0
            with closing(client.stream_events(stream_id=stream, after_seq=cursor,
                                              timeout=5.0, root=root)) as stream_events:
                for kind, event in stream_events:
                    if kind in {"error", "replay_error"}:
                        raise RuntimeError(str(event.get("error") or "Event stream disconnected; retry from prior cursor"))
                    if kind in {"stream_timeout", "replay_page", "replay_limit", "replay_cursor_reset",
                                "cursor_reset", "retention_gap", "stream.gap"}:
                        # Keep compact control metadata; replay_page includes the replayed events again.
                        controls.append({"kind": kind, **{k: event[k] for k in (
                            "next_seq", "last_seq", "first_retained_seq", "gap_ranges",
                            "cursor_reset", "requested_after_seq", "has_more") if k in event}})
                        checkpoint = event.get("next_seq", event.get("last_seq"))
                        if type(checkpoint) is int and checkpoint >= 0:
                            if kind in {"replay_cursor_reset", "cursor_reset"}:
                                next_seq = checkpoint
                                events.clear()
                                size = 0
                            elif kind != "replay_limit":
                                next_seq = max(next_seq, checkpoint)
                        continue
                    seq = event.get("seq")
                    if type(seq) is not int or seq <= next_seq:
                        continue
                    size += len(json.dumps(event, ensure_ascii=True))
                    if size > 4_000_000:
                        if not events:
                            raise RuntimeError("Single event exceeds desktop response limit")
                        break
                    events.append(event)
                    next_seq = seq
                    if len(events) >= 100:
                        break
            return {"success": True, "events": events, "controls": controls, "next_seq": next_seq}
        finally:
            client.close()

    if op in {"trace_detail", "trace_content", "trace_metrics", "trace_export"}:
        trace_id = bridge.text_field(args, "id", 200)
        if not all(c.isascii() and (c.isalnum() or c in "_-") for c in trace_id):
            raise ValueError("Invalid trace identifier")
        after, before, offset = (args.get(k, 0) for k in ("after", "before", "offset"))
        if any(type(v) is not int or not 0 <= v <= (1 << 63) - 1 for v in (after, before, offset)):
            raise ValueError("Invalid trace cursor")
        if before and after:
            raise ValueError("Choose either the before or after cursor")
        query = {"since_seq": after, "before_seq": before, "limit": 100, "max_bytes": 4_000_000, "full": 1}
        suffix = ""
        if op == "trace_content":
            if args.get("confirmed") is not True:
                raise ValueError("Explicit confirmation required")
            field = bridge.text_field(args, "field", 32)
            if field not in {"request", "effective_payload", "output", "response"}:
                if not (field.startswith("event:") and field[6:].isascii() and field[6:].isdigit()):
                    raise ValueError("Invalid trace content field")
            query = {"full": 1, "content_field": field, "content_offset": offset, "limit": 1}
        elif op == "trace_metrics":
            suffix, query = "/metrics", {}
        elif op == "trace_export":
            if args.get("confirmed") is not True:
                raise ValueError("Explicit confirmation required")
            file = Path(bridge.text_field(args, "file", 4096)).expanduser()
            if file.exists() or file.is_symlink():
                raise ValueError("Destination exists; choose a new filename")
            suffix = "/export"
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            route = "/api/debug-traces/" + quote(trace_id, safe="") + suffix
            result = client.get(route + "?" + urlencode(query), timeout=30.0, requires_heavy_work=False)
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Trace unavailable"))
            if (
                op == "trace_detail"
                and isinstance(result.get("session"), dict)
                and result["session"].get("trace_id") == trace_id
            ):
                metrics_result = {}
                try:
                    metrics_route = "/api/debug-traces/" + quote(trace_id, safe="") + "/metrics"
                    metrics_result = client.get(
                        metrics_route,
                        timeout=3.0,
                        requires_heavy_work=False,
                    )
                except Exception:
                    pass
                metrics = metrics_result.get("metrics")
                result["metrics"] = (
                    metrics
                    if metrics_result.get("success") is True
                    and metrics_result.get("trace_id") == trace_id
                    and isinstance(metrics, dict)
                    else {"available": False}
                )
            if op == "trace_export":
                if result.get("redacted_export") is not True:
                    raise RuntimeError("Server did not certify redacted export")
                raw = json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")
                created = False
                try:
                    with file.open("xb") as stream:
                        created = True
                        stream.write(raw)
                except Exception:
                    if created:
                        file.unlink(missing_ok=True)
                    raise
                return {"success": True, "file": str(file.resolve()), "bytes": len(raw),
                        "has_more": result.get("has_more"), "next_seq": result.get("next_seq")}
            return result
        finally:
            client.close()
