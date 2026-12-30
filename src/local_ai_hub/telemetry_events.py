from __future__ import annotations

from contextlib import closing
import json
import math
import os
from pathlib import Path
import queue
import re
import sqlite3
import time
from typing import Any

from .json_utils import dumps as json_dumps
from .telemetry_cache import cache_flag_measured, confirmed_no_dispatch
from .trace_context import current as current_trace_context
from .telemetry_contracts import normalize_laya_decision_metadata


_LIVE_MEASURED_VALUE_FIELDS = {
    "duration_ms": "duration_measured",
    "cache_hit": "cache_hit_measured",
    "coalesced": "coalesced_measured",
    "cache_read_tokens": "cache_read_tokens_measured",
    "load_duration_ms": "load_duration_measured",
    "retry_count": "retry_count_measured",
    "success": "success_measured",
}


# Import telemetry helpers inside methods: telemetry imports this mixin.
class TelemetryEventMixin:
    @staticmethod
    def _clean_event(event: dict[str, Any]) -> dict[str, Any]:
        from . import telemetry as _telemetry
        retired = _telemetry._retired_tenant_field(event)
        if retired:
            raise ValueError(retired)
        received_at = time.time()
        try:
            created = float(event.get("created_at", received_at))
        except (TypeError, ValueError, OverflowError):
            created = received_at
        if not math.isfinite(created) or not 0 <= created <= 253402300799:
            created = received_at
        queue_wait_ms, queue_wait_measured = _telemetry._phase_timing(event, "queue_wait_ms")
        if "queue_age_ms" in event:
            queue_age_ms, queue_age_measured = _telemetry._phase_timing(event, "queue_age_ms")
        else:
            queue_age_ms, queue_age_measured = queue_wait_ms, queue_wait_measured
        service_ms, service_measured = _telemetry._phase_timing(event, "service_ms")
        duration_ms, duration_measured = _telemetry._phase_timing(event, "duration_ms")
        load_duration_ms, load_duration_measured = _telemetry._phase_timing(event, "load_duration_ms")
        event_type = _telemetry._safe_metadata(event.get("event_type", "inference"), 40)
        db_wait_ms, db_wait_measured = _telemetry._phase_timing(event, "db_wait_ms")
        exec_ms, exec_measured = _telemetry._phase_timing(event, "exec_ms")
        serialization_ms, serialization_measured = _telemetry._phase_timing(event, "serialization_ms")
        # Route labels are safe only when exact-listed, regardless of event kind.
        # This keeps useful action labels in tool-result events without exposing IDs.
        preserve_route = True
        # Error categories are composed sanitized labels, not MCP selectors.
        # Continue redacting paths/secrets without treating component:operation
        # (for example inference:generate) as an unknown tool route.
        preserve_action_route = not (event_type == "error" and ":" in str(event.get("action", "")))
        safe_root = ""
        if event.get("root"):
            raw_root = str(event["root"]).replace("\\", "/").rstrip("/")
            safe_root = Path(raw_root).name if raw_root else ""
        raw_request_id = event.get("request_id", "")
        safe_request_id = _telemetry._safe_request_id(raw_request_id, 96)
        success_measured = int(type(event.get("success")) in (bool, int) and event.get("success") in (0, 1))
        retry_count = event.get("retry_count")
        retry_count_measured = int(type(retry_count) is int and 0 <= retry_count <= 2 ** 31 - 1)
        return {
            "created_at": created,
            "event_type": event_type,
            "agent": _telemetry._safe_metadata(event.get("agent", ""), 80),
            "request_id": safe_request_id,
            "request_id_exact": (
                isinstance(raw_request_id, str)
                and bool(_telemetry._SAFE_REQUEST_ID_RE.fullmatch(raw_request_id))
                and raw_request_id == safe_request_id
            ),
            "trace_id": _telemetry._safe_metadata(event.get("trace_id", ""), 96),
            "debug_trace_id": _telemetry._safe_debug_trace_id(event.get("debug_trace_id")) if event_type == "http" else "",
            "action": _telemetry._safe_metadata(event.get("action", "unknown"), preserve_route=preserve_action_route),
            "stage": _telemetry._safe_metadata(event.get("stage", ""), 80),
            "task_type": _telemetry._safe_metadata(event.get("task_type", ""), 80),
            "complexity": _telemetry._safe_metadata(event.get("complexity", ""), 40),
            "route": _telemetry._safe_metadata(event.get("route", ""), 120, preserve_route=preserve_route),
            "model": _telemetry._safe_metadata(event.get("model", "") or ""),
            "cache_hit_measured": cache_flag_measured(event.get("cache_hit")),
            "coalesced_measured": cache_flag_measured(event.get("coalesced")),
            "cache_hit": 1 if cache_flag_measured(event.get("cache_hit")) and event.get("cache_hit") else 0,
            "coalesced": 1 if cache_flag_measured(event.get("coalesced")) and event.get("coalesced") else 0,
            "cache_layer": _telemetry._safe_metadata(event.get("cache_layer", ""), 80),
            "input_tokens": _telemetry._telemetry_counter(event.get("input_tokens")),
            "cache_read_tokens": _telemetry._telemetry_counter(event.get("cache_read_tokens")),
            "cache_read_tokens_measured": int(type(event.get("cache_read_tokens")) is int
                                              and 0 <= event["cache_read_tokens"] <= 2 ** 31 - 1),
            "output_tokens": _telemetry._telemetry_counter(event.get("output_tokens")),
            "avoided_cloud_tokens": _telemetry._telemetry_counter(event.get("avoided_cloud_tokens")),
            "duration_ms": duration_ms,
            "duration_measured": duration_measured,
            "queue_wait_ms": queue_wait_ms,
            "queue_age_ms": queue_age_ms,
            "queue_age_measured": queue_age_measured,
            "wait_count": _telemetry._telemetry_counter(event.get("wait_count")),
            "wait_duration_ms": _telemetry._bounded_number(event.get("wait_duration_ms")),
            "service_ms": service_ms,
            "load_duration_ms": load_duration_ms,
            "load_duration_measured": load_duration_measured,
            "success_measured": success_measured,
            # Keep the NOT NULL storage bit neutral when the operation outcome
            # is unknown. Readers use success_measured to distinguish that from
            # an observed success.
            "success": int(bool(event.get("success"))) if success_measured else 1,
            "status_code": _telemetry._telemetry_counter(event.get("status_code")),
            "degraded": 1 if event.get("degraded") else 0,
            "retry_count": _telemetry._telemetry_counter(retry_count) if retry_count_measured else 0,
            "retry_count_measured": retry_count_measured,
            "fallback_used": 1 if event.get("fallback_used") else 0,
            "bypass_reason": _telemetry._safe_metadata(event.get("bypass_reason", ""), 80),
            "terminal": _telemetry._outcome_flag(event, "terminal"),
            "retryable": _telemetry._outcome_flag(event, "retryable"),
            "receipt_count": _telemetry._receipt_count(event),
            "error_type": _telemetry._safe_metadata(event.get("error_type", ""), 120),
            "error_fingerprint": _telemetry._safe_metadata(event.get("error_fingerprint", ""), 32),
            "tool_calls": _telemetry._telemetry_counter(event.get("tool_calls")),
            "evidence_count": _telemetry._telemetry_counter(event.get("evidence_count")),
            "response_bytes": _telemetry._telemetry_counter(event.get("response_bytes")),
            "gross_avoided_cloud_tokens": _telemetry._telemetry_counter(event.get("gross_avoided_cloud_tokens")),
            "gross_input_tokens_avoided": _telemetry._telemetry_counter(event.get("gross_input_tokens_avoided")),
            "gross_output_tokens_avoided": _telemetry._telemetry_counter(event.get("gross_output_tokens_avoided")),
            "agent_protocol_tokens": _telemetry._telemetry_counter(event.get("agent_protocol_tokens")),
            "tool_request_tokens": _telemetry._telemetry_counter(event.get("tool_request_tokens")),
            "tool_response_tokens": _telemetry._telemetry_counter(event.get("tool_response_tokens")),
            "tool_schema_tokens": _telemetry._telemetry_counter(event.get("tool_schema_tokens")),
            "local_compute_tokens_avoided": _telemetry._telemetry_counter(event.get("local_compute_tokens_avoided")),
            "net_cloud_token_delta": _telemetry._telemetry_counter(event.get("net_cloud_token_delta"), signed=True),
            "cloud_token_overhead": _telemetry._telemetry_counter(event.get("cloud_token_overhead")),
            "net_after_schema_token_delta": _telemetry._telemetry_counter(event.get("net_after_schema_token_delta"), signed=True),
            "schema_adjusted_overhead": _telemetry._telemetry_counter(event.get("schema_adjusted_overhead")),
            "savings_source": _telemetry._clean_savings_source(event.get("savings_source", "")),
            "input_savings_source": _telemetry._clean_savings_source(event.get("input_savings_source", "")),
            "output_savings_source": _telemetry._clean_savings_source(event.get("output_savings_source", "")),
            "savings_breakdown_json": _telemetry._clean_savings_breakdown(event.get("savings_breakdown_json", ""))[:2000],
            "preprocessed_hit": 1 if event.get("preprocessed_hit") else 0,
            "root": _telemetry._safe_metadata(safe_root, 64) if safe_root else "",
            "db_wait_ms": db_wait_ms,
            "exec_ms": exec_ms,
            "serialization_ms": serialization_ms,
            "db_wait_measured": db_wait_measured,
            "exec_measured": exec_measured,
            "serialization_measured": serialization_measured,
            "queue_wait_measured": queue_wait_measured,
            "service_measured": service_measured,
        }

    def _publish_live(self, kind: str, payload: dict[str, Any]) -> None:
        from . import telemetry as _telemetry
        retired = _telemetry._retired_tenant_field(payload)
        if retired:
            raise ValueError(retired)
        allowed = {
            "created_at", "event_type", "agent", "request_id", "request_id_exact", "trace_id",
            "action", "stage", "task_type", "complexity", "route", "model",
            "cache_hit", "coalesced", "cache_hit_measured", "coalesced_measured",
            "cache_read_tokens", "cache_read_tokens_measured", "success_measured", "cache_layer",
            "duration_ms", "duration_measured", "queue_wait_ms", "wait_count", "wait_duration_ms",
            "service_ms", "load_duration_ms", "load_duration_measured", "success", "status_code", "degraded",
            "retry_count", "retry_count_measured", "fallback_used", "bypass_reason", "queue_age_ms", "terminal", "retryable", "receipt_count",
            "error_type", "error_fingerprint",
            "tool_calls", "evidence_count", "response_bytes", "component", "operation",
            "fingerprint", "retryable", "recovered", "name", "metrics_json",
            "preprocessed_hit", "root",
            "db_wait_ms", "exec_ms", "serialization_ms",
            "db_wait_measured", "exec_measured", "serialization_measured",
        }
        event = {k: v for k, v in payload.items() if k in allowed}
        if event.get("success_measured") != 1:
            event["success"] = None
        event["kind"] = kind
        event.setdefault("created_at", time.time())
        with self._live_lock:
            self._live_seq += 1
            event["seq"] = self._live_seq
            request_id = str(event.get("request_id") or "")
            if request_id and event.get("event_type") == "request_start":
                self._active_requests[request_id] = event
            elif request_id and event.get("event_type") == "http":
                self._active_requests.pop(request_id, None)
            # Keep the retained-window count exact when the bounded deque evicts.
            if (len(self._live_events) == self._live_events.maxlen
                    and self._live_events[0].get("event_type") == "inference"):
                self._live_inference_count -= 1
            if event.get("event_type") == "inference":
                self._live_inference_count += 1
            self._live_events.append(event)

    def live(self, after: int = 0, limit: int = 200, compact: bool = True,
             before: int | None = None) -> dict[str, Any]:
        from . import telemetry as _telemetry
        limit = max(1, min(int(limit), 1000))
        if type(after) is not int or not 0 <= after < (1 << 63):
            raise ValueError("live event cursor must be non-negative")
        if before is not None and (type(before) is not int or not 1 <= before < (1 << 63) or after != 0):
            raise ValueError("live event before cursor is invalid")
        with self._live_lock:
            raw_events = [e for e in self._live_events if int(e.get("seq", 0)) < before] if before is not None else [
                e for e in self._live_events if int(e.get("seq", 0)) > after
            ]
            if len(raw_events) > limit:
                raw_events = raw_events[-limit:] if before is not None or after == 0 else raw_events[:limit]
            cursor = self._live_seq
            oldest = int(self._live_events[0].get("seq", 0)) if self._live_events else cursor
        if compact:
            def omit_empty(e: dict[str, Any], key: str, value: Any) -> bool:
                if key not in _telemetry._LIVE_OMIT_EMPTY or value not in ("", 0, 0.0, -1, None):
                    return False
                measured_field = _LIVE_MEASURED_VALUE_FIELDS.get(key)
                return measured_field is None or e.get(measured_field) != 1

            events = [
                {k: v for k, v in e.items() if not omit_empty(e, k, v)}
                for e in raw_events
            ]
        else:
            events = [dict(e) for e in raw_events]
        return {"success": True, "cursor": cursor, "oldest": oldest, "events": events}

    def _enqueue(self, kind: str, payload: dict[str, Any]) -> bool:
        if not self.enabled:
            return False
        # Reserve the queue sequence before publishing the item.  The writer
        # thread may consume a freshly queued item immediately; incrementing
        # afterwards lets flush() observe processed >= queued and return before
        # the item is actually visible in SQLite.
        with self._stats_lock:
            self._stats["attempted"] += 1
            self._stats["queued"] += 1
            self._stats["accepted"] += 1
            try:
                self._queue.put_nowait((kind, payload))
            except queue.Full:
                # Observability must never become a back-pressure source for foreground work.
                self._stats["queued"] -= 1
                self._stats["accepted"] -= 1
                self._stats["dropped"] += 1
                self._stats["rejected_overflow"] += 1
                return False
            # Keep accepted queue order aligned with the live feed. The writer can
            # dequeue now, but cannot publish completion stats until this lock releases.
            self._publish_live(kind, payload)
            return True

    def record_live(self, kind: str = "live", **event: Any) -> None:
        from . import telemetry as _telemetry
        retired = _telemetry._retired_tenant_field(event)
        if retired:
            raise ValueError(retired)
        if not self.enabled:
            return
        ctx = current_trace_context()
        for key in ("request_id", "trace_id", "agent"):
            if not event.get(key) and ctx.get(key):
                event[key] = ctx[key]
        self._publish_live(kind, self._clean_event(event))

    def _refresh_telemetry_report_writer(self, report: dict[str, Any]) -> dict[str, Any]:
        """Refresh cached status-view writer evidence without querying SQLite."""
        refreshed = dict(report)
        summary = refreshed.get("summary")
        if isinstance(summary, dict):
            refreshed["summary"] = self._refresh_cached_writer_status(
                summary, summary.get("writer", {})
            )
        return refreshed

    _refresh_cached_event_report_writer = _refresh_telemetry_report_writer

    def record(self, **event: Any) -> bool:
        from . import telemetry as _telemetry
        retired = _telemetry._retired_tenant_field(event)
        if retired:
            raise ValueError(retired)
        if not self.enabled:
            return False
        if getattr(self, "mode", "full") == "minimal":
            event_type = event.get("event_type")
            inference = event_type == "inference"
            in_tok = _telemetry._telemetry_counter(event.get("input_tokens")) if inference else 0
            out_tok = _telemetry._telemetry_counter(event.get("output_tokens")) if inference else 0
            with self._stats_lock:
                self._stats["attempted"] += 1
                self._stats["accepted"] += 1
                self._stats["processed"] += 1
                self._minimal_stats["requests_total"] += int(event_type == "http")
                self._minimal_stats["inference_events"] += int(inference)
                self._minimal_stats["inference_attempts_observed"] += int(
                    event_type == "stage" and event.get("stage") == "inference_attempt"
                    and event.get("error_type") != "http_redirect"
                )
                self._minimal_stats["cache_or_coalesced_events"] += int(
                    inference and ((cache_flag_measured(event.get("cache_hit")) and bool(event.get("cache_hit")))
                                   or (cache_flag_measured(event.get("coalesced")) and bool(event.get("coalesced"))))
                )
                if inference:
                    for field in ("cache_hit", "coalesced"):
                        if cache_flag_measured(event.get(field)):
                            self._minimal_stats[field + "_measured_events"] += 1
                            self._minimal_stats[field + "_events"] += int(bool(event[field]))
                    retries = event.get("retry_count")
                    if type(retries) is int and 0 <= retries <= 2 ** 31 - 1:
                        self._minimal_stats["retry_count_events"] += 1
                        self._minimal_stats["retries_observed"] += retries
                self._minimal_stats["confirmed_no_dispatch_events"] += int(
                    inference and confirmed_no_dispatch(event.get("cache_hit"), event.get("coalesced"), event.get("cache_layer"))
                )
                self._minimal_stats["tokens_total"] += (in_tok + out_tok)
                self._minimal_stats["input_tokens_total"] += in_tok
                self._minimal_stats["output_tokens_total"] += out_tok
            return True
        ctx = current_trace_context()
        for key in ("request_id", "trace_id", "agent"):
            if not event.get(key) and ctx.get(key):
                event[key] = ctx[key]
        return self._enqueue("event", self._clean_event(event))

    def record_http(self, **event: Any) -> None:
        event["event_type"] = "http"
        request_id = str(event.get("request_id") or current_trace_context().get("request_id") or "")
        try:
            self.record(**event)
        finally:
            if request_id:
                with self._live_lock:
                    self._active_requests.pop(request_id, None)

    def record_stage(self, **event: Any) -> None:
        event["event_type"] = "stage"
        self.record(**event)

    def record_tool_accounting(self, event: dict[str, Any]) -> bool:
        """Record one agent-visible MCP call without storing arguments or output.

        Signed net deltas are stored independently from inference context reduction.
        Gross savings, protocol cost and schema exposure remain separate so the
        operator reports can explain the accounting without double counting.
        """
        from . import telemetry as _telemetry
        if not isinstance(event, dict):
            raise TypeError("tool accounting event must be an object")
        retired = _telemetry._retired_tenant_field(event)
        if retired:
            raise ValueError(retired)
        tool_name = event.get("tool")
        if isinstance(tool_name, str) and tool_name[:160] == "local_ai_telemetry":
            return False
        breakdown = event.get("savings_breakdown") if isinstance(event.get("savings_breakdown"), dict) else {}
        clean_breakdown_json = _telemetry._clean_savings_breakdown(breakdown)
        clean_breakdown = json.loads(clean_breakdown_json) if clean_breakdown_json else {}
        primary = max(clean_breakdown.items(), key=lambda kv: kv[1], default=("", 0))[0]
        from .operation_contracts import mcp_accounting_labels
        tool, operation = mcp_accounting_labels(
            tool_name, event.get("operation", event.get("action")), recorded_labels=True,
        )
        operation_outcome = event.get("operation_outcome")
        tracked_operation = (
            (tool == "local_ai_repo" and operation == "solve")
            or (tool == "local_ai_task" and operation == "reason")
        )
        outcome_stages = {
            "used": "mcp_result_used",
            "fallback_used": "mcp_result_fallback_used",
            "failed": "mcp_result_failed",
            "blocked": "mcp_result_blocked",
            "outcome_unknown": "mcp_result_outcome_unknown",
            "in_progress": "mcp_result_in_progress",
        }
        outcome_stage = outcome_stages.get(operation_outcome) if isinstance(operation_outcome, str) else None
        if tracked_operation and outcome_stage is None:
            outcome_stage = "mcp_result_unknown"
        request_id = event.get("request_id", "") if tracked_operation else ""
        gross = _telemetry._telemetry_counter(event.get("gross_cloud_tokens_avoided_est"))
        input_source = _telemetry._clean_savings_source(event.get("input_savings_source", ""))
        output_source = _telemetry._clean_savings_source(event.get("output_savings_source", ""))
        gross_input = _telemetry._telemetry_counter(event.get("gross_input_tokens_avoided_est"))
        gross_output = _telemetry._telemetry_counter(event.get("gross_output_tokens_avoided_est"))
        retries = event.get("retry_count")
        retries_measured = (type(retries) is int and 0 <= retries <= 2 ** 31 - 1
                            and event.get("retry_count_measured", True) is not False)
        _, duration_measured = _telemetry._phase_timing(event, "duration_ms")
        accepted = self.record(
            **({"retry_count": retries} if retries_measured else {}),
            **({"duration_ms": event["duration_ms"]} if duration_measured else {}),
            event_type="tool_accounting",
            degraded=event.get("degraded") is True,
            fallback_used=event.get("fallback_used") is True,
            agent=str(event.get("agent", ""))[:80],
            action=tool,
            task_type=str(operation)[:80] if tracked_operation else "",
            stage=outcome_stage or "",
            request_id=request_id,
            trace_id=request_id if request_id else "",
            success=True,
            tool_calls=1,
            input_tokens=_telemetry._telemetry_counter(event.get("agent_tool_request_tokens_est")),
            output_tokens=_telemetry._telemetry_counter(event.get("agent_tool_response_tokens_est")),
            avoided_cloud_tokens=0,
            gross_avoided_cloud_tokens=gross,
            gross_input_tokens_avoided=gross_input,
            gross_output_tokens_avoided=gross_output,
            agent_protocol_tokens=_telemetry._telemetry_counter(event.get("agent_protocol_tokens_est")),
            tool_request_tokens=_telemetry._telemetry_counter(event.get("agent_tool_request_tokens_est")),
            tool_response_tokens=_telemetry._telemetry_counter(event.get("agent_tool_response_tokens_est")),
            tool_schema_tokens=_telemetry._telemetry_counter(event.get("tool_schema_tokens_est")),
            local_compute_tokens_avoided=_telemetry._telemetry_counter(event.get("local_compute_tokens_avoided_est")),
            net_cloud_token_delta=int(event.get("net_cloud_token_delta_est", 0) or 0),
            cloud_token_overhead=_telemetry._telemetry_counter(event.get("cloud_token_overhead_est")),
            net_after_schema_token_delta=int(event.get("net_after_schema_token_delta_est", 0) or 0),
            schema_adjusted_overhead=_telemetry._telemetry_counter(event.get("schema_adjusted_overhead_est")),
            savings_source=primary,
            input_savings_source=input_source,
            output_savings_source=output_source,
            savings_breakdown_json=json_dumps(clean_breakdown, separators=(",", ":"), sort_keys=True),
        )
        return accepted

    def record_system(self, action: str, *, success: bool = True, duration_ms: float = 0.0, **event: Any) -> bool:
        event.update({"event_type": "system", "action": action, "success": success, "duration_ms": duration_ms})
        return self.record(**event)

    def record_error(
        self,
        component: str,
        operation: str,
        error: Any,
        *,
        request_id: str = "",
        agent: str = "",
        error_type_override: str = "",
        error_code_override: str = "",
        admission_reason: str = "",
        retryable: bool = False,
        recovered: bool = False,
    ) -> str:
        from . import telemetry as _telemetry
        retired = _telemetry._retired_tenant_field({"component": component, "operation": operation})
        if retired:
            raise ValueError(retired)
        if not self.enabled:
            return ""
        if getattr(self, "mode", "full") == "minimal":
            with self._stats_lock:
                self._minimal_stats["errors_total"] += 1
            return "minimal_err"
        ctx = current_trace_context()
        request_id = request_id or str(ctx.get("request_id") or "")
        agent = agent or str(ctx.get("agent") or "")
        error_type = error_type_override or (type(error).__name__ if isinstance(error, BaseException) else "Error")
        safe_request_id = _telemetry._safe_error_metadata(request_id, 96)
        request_id_exact = (
            isinstance(request_id, str)
            and bool(_telemetry._SAFE_REQUEST_ID_RE.fullmatch(request_id))
            and request_id == safe_request_id
        )
        safe_agent = _telemetry._safe_error_metadata(agent, 80)
        safe_component = _telemetry._safe_error_metadata(component, 120)
        safe_operation = _telemetry._safe_operation_metadata(operation)
        safe_error_type = _telemetry._safe_error_metadata(error_type, 120)
        safe_error_code_override = error_code_override
        if (
            isinstance(safe_error_code_override, str)
            and safe_error_code_override in _telemetry._BATCH_REPLACE_PREWRITE_ERRORS
            and not (
                component == safe_component == "http"
                and operation == safe_operation == "/api/code/batch_replace"
                and error_type == safe_error_type == "http_error"
            )
        ):
            # Other producers also forward their own error codes. A batch-only
            # code cannot establish an unrelated component or route's cause.
            safe_error_code_override = ""
        if safe_error_type == "QueueFullError":
            # Generation forwards QueueFullError.reason as the error code.
            scheduler_reason = _telemetry._safe_admission_reason(error_code_override)
            if scheduler_reason or error_code_override in {"local_backend_transport", "local_model_error"}:
                safe_error_code_override = "scheduler_admission_rejected"
                admission_reason = scheduler_reason or admission_reason
        safe_error_code = safe_error_code_override if safe_error_code_override in _telemetry._SAFE_ERROR_CODE_MESSAGES else _telemetry._safe_error_code(error)
        message = (
            f"{safe_error_type}: {_telemetry._SAFE_ERROR_CODE_MESSAGES[safe_error_code_override]}"
            if safe_error_code_override in _telemetry._SAFE_ERROR_CODE_MESSAGES
            else _telemetry._safe_error_message(error, error_type_override=safe_error_type)
        )[:96]
        reason = _telemetry._safe_admission_reason(admission_reason)
        if safe_error_code == "scheduler_admission_rejected" and reason:
            message = f"{message} ({reason})"[:96]
        fp = _telemetry._error_fingerprint(safe_error_type, safe_component, safe_operation, safe_error_code)
        payload = {
            "created_at": time.time(), "request_id": safe_request_id,
            "request_id_exact": int(request_id_exact), "agent": safe_agent,
            "component": safe_component, "operation": safe_operation, "error_type": safe_error_type,
            "fingerprint": fp, "safe_message": message, "retryable": 1 if retryable else 0,
            "recovered": 1 if recovered else 0,
        }
        self._enqueue("error", payload)
        self.record(
            event_type="error", agent=safe_agent, request_id=request_id,
            action=(
                safe_operation
                if safe_component == "http" and safe_operation in _telemetry._SAFE_HTTP_ROUTE_LABELS
                else f"{safe_component}:{safe_operation}"
            ), success=False,
            error_type=safe_error_type, error_fingerprint=fp,
        )
        return fp

    def session_start(self, pid: int | None = None, version: str = "") -> int:
        with self._storage_lock:
            if self.storage_unavailable:
                self._pending_session = (pid, str(version), time.time())
                return 0
            if not self.enabled:
                return 0
            try:
                return self._start_session(pid, version)
            except (OSError, sqlite3.DatabaseError) as exc:
                if not self._allow_unavailable:
                    raise
                from .telemetry import _telemetry_storage_retryable

                self._pending_session = (pid, str(version), time.time())
                self.storage_unavailable = True
                self.mode = "unavailable"
                self.enabled = False
                if _telemetry_storage_retryable(exc):
                    self._schedule_storage_recovery()
                return 0

    def _start_session(self, pid: int | None, version: str, *, started_at: float | None = None) -> int:
        if not self.enabled:
            return 0
        if getattr(self, "mode", "full") == "minimal":
            self.process_started_at = time.time()
            self._current_session_id = 1
            return 1
        now = time.time() if started_at is None else started_at
        pid = os.getpid() if pid is None else int(pid)
        self._current_pid = pid
        self._current_version = str(version)
        self.process_started_at = now
        with closing(self._connect()) as con:
            cur = con.execute(
                "INSERT INTO process_sessions (pid, version, started_at, last_heartbeat, exit_clean) VALUES (?, ?, ?, ?, 0)",
                (pid, str(version), now, now),
            )
            con.commit()
            session_id = int(cur.lastrowid or 0)
        self._current_session_id = session_id
        return session_id

    def session_heartbeat(self) -> None:
        if not self.enabled or not self._current_session_id or getattr(self, "mode", "full") == "minimal":
            return
        now = time.time()
        try:
            with closing(self._connect()) as con:
                con.execute(
                    "UPDATE process_sessions SET last_heartbeat=? WHERE id=?",
                    (now, self._current_session_id),
                )
                con.commit()
        except Exception:
            pass

    def session_stop(self) -> None:
        with self._storage_lock:
            self._pending_session = None
            self._stop_session()

    def _stop_session(self) -> None:
        if not self.enabled or not self._current_session_id or getattr(self, "mode", "full") == "minimal":
            return
        now = time.time()
        try:
            with closing(self._connect()) as con:
                con.execute(
                    "UPDATE process_sessions SET stopped_at=?, last_heartbeat=?, exit_clean=1 WHERE id=?",
                    (now, now, self._current_session_id),
                )
                con.commit()
        except Exception:
            pass
        self._current_session_id = None

    def sessions(self, days: int = 30, limit: int = 100, *, scope: str | None = None) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        cutoff = self._scope_cutoff(days, scope)[0] if scope is not None else self._cutoff(days)
        now = time.time()
        session_limit = max(1, min(int(limit), 100))
        with closing(self._connect()) as con:
            session_rows = con.execute(
                "SELECT id,pid,version,started_at,stopped_at,last_heartbeat,exit_clean "
                "FROM process_sessions WHERE started_at>=? ORDER BY started_at DESC LIMIT ?",
                (cutoff, session_limit),
            ).fetchall()
            if not session_rows:
                return []

            sessions = []
            for row in session_rows:
                sid, _pid, _version, _started_at, stopped_at, last_heartbeat, exit_clean = row
                if sid == self._current_session_id and stopped_at is None:
                    status = "active"
                    end_time = now
                elif exit_clean:
                    status = "clean_stop"
                    end_time = stopped_at if stopped_at is not None else last_heartbeat
                else:
                    status = "crashed"
                    end_time = stopped_at if stopped_at is not None else last_heartbeat
                sessions.append((*row, status, end_time))

            aggregates = (
                "COUNT(*), COALESCE(SUM(cache_hit),0), "
                "COALESCE(SUM(CASE WHEN event_type='inference' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN event_type='inference' AND cache_hit=1 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN event_type='tool_accounting' THEN net_cloud_token_delta ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN cache_hit_measured=1 OR cache_hit=1 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN event_type='inference' AND (cache_hit_measured=1 OR cache_hit=1) THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN event_type IN ('http','inference') AND success_measured=1 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN event_type IN ('http','inference') AND success_measured=0 THEN 1 ELSE 0 END),0)"
            )
            branches = []
            parameters = []
            for position, session in enumerate(sessions):
                # position is generated locally; all database values remain bound.
                branches.append(
                    f"SELECT {position}, {aggregates} FROM events "
                    "WHERE created_at>=? AND created_at<=?"
                )
                parameters.extend((session[3], session[8]))
            aggregate_sql = " UNION ALL ".join(branches)
            aggregate_rows = con.execute(aggregate_sql, parameters).fetchall()

        aggregates_by_position = {int(row[0]): row[1:] for row in aggregate_rows}
        result = []
        for position, session in enumerate(sessions):
            (sid, pid, version, started_at, stopped_at, last_heartbeat, exit_clean,
             status, end_time) = session
            (total, total_cache_hits, inf_events, inf_cache_hits,
             avoided_tokens, failures, total_observed, inf_observed,
             outcomes_observed, outcomes_unknown) = aggregates_by_position[position]
            duration_seconds = max(0.0, float(end_time - started_at))
            total_events = int(total or 0)
            total_cache_hits = int(total_cache_hits or 0)
            inf_events = int(inf_events or 0)
            inf_cache_hits = int(inf_cache_hits or 0)
            avoided_tokens = int(avoided_tokens or 0)
            failures = int(failures or 0)
            observed = int((inf_observed if inf_events > 0 else total_observed) or 0)
            hits = inf_cache_hits if inf_events > 0 else total_cache_hits
            hit_rate = round(hits / observed, 4) if observed else None

            result.append({
                "session_id": sid,
                "pid": pid,
                "version": version,
                "started_at": started_at,
                "stopped_at": stopped_at,
                "last_heartbeat": last_heartbeat,
                "duration_seconds": round(duration_seconds, 1),
                "exit_clean": int(exit_clean),
                "status": status,
                "events": total_events,
                "cache_hits": inf_cache_hits if inf_events > 0 else total_cache_hits,
                "cache_hit_rate": hit_rate,
                "cache_observed_events": observed,
                "tokens_saved": avoided_tokens,
                "failures": failures,
                "outcomes_observed": int(outcomes_observed or 0),
                "outcomes_unknown": int(outcomes_unknown or 0),
            })
        return result

    def record_snapshot(self, name: str, metrics: dict[str, Any]) -> bool:
        from . import telemetry as _telemetry
        retired = _telemetry._retired_tenant_field(metrics)
        if retired:
            raise ValueError(retired)
        if not self.enabled:
            return False
        # Snapshot payloads are internal numeric/status metrics only. Bound size to
        # keep observability from becoming an accidental generic data store.
        safe: dict[str, Any] = {}
        for key, value in metrics.items():
            if isinstance(value, (bool, int, float)) or value is None:
                safe[str(key)[:80]] = value
            elif isinstance(value, str) and len(value) <= 160:
                safe[str(key)[:80]] = value
        return self._enqueue("snapshot", {"created_at": time.time(), "name": str(name)[:80], "metrics_json": json_dumps(safe, separators=(",", ":"))[:8000]})

    def record_laya_decision(
        self,
        metadata: dict[str, Any],
        *,
        repository_id: str,
        task_id: str | None,
        session_id: str | None,
        provider_label: str = "generic_mcp",
        execution_runtime: Any = None,
    ) -> bool:
        """Persist one validated Laya decision projection in existing snapshots.

        This accepts only the side-effect-free decision contract's metadata. It is
        intentionally not an inference or candidate-text API. Identity arguments
        must come from the server-bound request context, never from caller payload.
        """
        from . import telemetry as _telemetry
        metadata = normalize_laya_decision_metadata(metadata)
        if not isinstance(metadata, dict) or set(metadata) != _telemetry._LAYA_DECISION_FIELDS:
            raise ValueError("invalid Laya decision metadata fields")
        server_task_id = task_id
        for field, value in (
            ("repository_id", repository_id),
            ("provider_label", provider_label),
        ):
            if not isinstance(value, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(value):
                raise ValueError(f"invalid server-bound Laya {field}")
        if session_id is not None and (
            not isinstance(session_id, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(session_id)
        ):
            raise ValueError("invalid server-bound Laya session_id")
        if server_task_id is not None and (
            not isinstance(server_task_id, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(server_task_id)
        ):
            raise ValueError("invalid server-bound Laya task_id")
        for field in ("decision_id", "repository_id"):
            value = metadata[field]
            if not isinstance(value, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(value):
                raise ValueError(f"invalid Laya {field}")
        metadata_session_id = metadata["session_id"]
        if metadata_session_id is not None and (
            not isinstance(metadata_session_id, str)
            or not _telemetry._LAYA_IDENTIFIER.fullmatch(metadata_session_id)
        ):
            raise ValueError("invalid Laya session_id")
        task_id = metadata["task_id"]
        if task_id is not None and (
            not isinstance(task_id, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(task_id)
        ):
            raise ValueError("invalid Laya task_id")
        if (
            metadata["repository_id"] != repository_id
            or metadata["task_id"] != server_task_id
            or metadata["session_id"] != session_id
            or metadata["provider_label"] != provider_label
        ):
            raise ValueError("Laya metadata identity does not match server-bound context")
        mode = metadata["mode"]
        status = metadata["status"]
        category = metadata["category"]
        if mode != "advisory":
            raise ValueError("invalid Laya mode")
        if not isinstance(status, str) or status not in _telemetry._LAYA_DECISION_STATUSES:
            raise ValueError("invalid Laya status")
        if not isinstance(category, str) or category not in _telemetry._LAYA_DECISION_OPTIONS:
            raise ValueError("invalid Laya category")
        if type(metadata["success"]) is not bool:
            raise ValueError("invalid Laya success flag")
        if metadata["success"] is not (status in {"success", "abstain"}):
            raise ValueError("inconsistent Laya success status")
        if type(metadata["model_estimate"]) is not bool:
            raise ValueError("invalid Laya model_estimate flag")
        if metadata["model_estimate"] is not (status in {"success", "abstain"}):
            raise ValueError("inconsistent Laya model_estimate status")
        if type(metadata["baseline_available"]) is not bool:
            raise ValueError("invalid Laya baseline_available flag")
        if metadata["baseline_match"] is not None and type(metadata["baseline_match"]) is not bool:
            raise ValueError("invalid Laya baseline_match flag")
        if metadata["baseline_match"] is not None and not metadata["baseline_available"]:
            raise ValueError("Laya baseline match requires an available baseline")
        if metadata["baseline_match"] is not None and (
            status != "success" or not isinstance(metadata["suggestion"], str)
        ):
            raise ValueError("Laya baseline match requires a successful suggestion")
        expected_uncertainty = "UNCALIBRATED" if metadata["model_estimate"] else "NOT_APPLICABLE"
        if metadata["uncertainty"] != expected_uncertainty:
            raise ValueError("invalid Laya uncertainty")
        from .laya_candidates import _telemetry_execution_receipt
        receipt = _telemetry_execution_receipt(execution_runtime, metadata)
        if metadata["execution_verification"] == "VERIFIED":
            if receipt is None or metadata["execution_receipt"] != receipt or metadata["backend"] != receipt["provider"]:
                raise ValueError("Laya execution provenance is not verified")
        elif metadata["execution_verification"] != "NOT_VERIFIED" or metadata["execution_receipt"] is not None:
            raise ValueError("Laya execution provenance is not verified")

        suggestion = metadata["suggestion"]
        if status == "success":
            if not isinstance(suggestion, str) or suggestion not in _telemetry._LAYA_DECISION_OPTIONS[category]:
                raise ValueError("invalid Laya suggestion")
        elif suggestion is not None:
            raise ValueError("non-success Laya decision cannot include a suggestion")

        reason_codes = metadata["reason_codes"]
        evidence_ids = metadata["evidence_ids"]
        if not isinstance(reason_codes, list) or len(reason_codes) > 8:
            raise ValueError("invalid Laya reason_codes")
        if not isinstance(evidence_ids, list) or len(evidence_ids) > 64:
            raise ValueError("invalid Laya evidence_ids")
        if any(not isinstance(code, str) or code not in _telemetry._LAYA_REASON_CODES for code in reason_codes):
            raise ValueError("invalid Laya reason_codes")
        if len(set(reason_codes)) != len(reason_codes):
            raise ValueError("invalid Laya reason_codes")
        if status != "success" and not reason_codes:
            raise ValueError("non-success Laya decision requires a reason code")
        if any(not isinstance(item, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(item) for item in evidence_ids):
            raise ValueError("invalid Laya evidence_ids")
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ValueError("invalid Laya evidence_ids")

        safe = dict(metadata)
        safe["reason_codes"] = json_dumps(reason_codes, separators=(",", ":"))
        safe["evidence_ids"] = json_dumps(evidence_ids, separators=(",", ":"))
        for field in ("runtime_latency_ms", "inference_latency_ms", "queue_wait_ms"):
            value = safe[field]
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(float(value)) or not 0 <= float(value) <= 86_400_000
            ):
                raise ValueError(f"invalid Laya {field}")
        backend = safe["backend"]
        if backend is not None and (
            not isinstance(backend, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(backend)
        ):
            raise ValueError("invalid Laya backend")
        fallback_used = safe["fallback_used"]
        if fallback_used is not None and type(fallback_used) is not bool:
            raise ValueError("invalid Laya fallback flag")
        fallback_reason = safe["fallback_reason"]
        if fallback_reason is not None and (
            not isinstance(fallback_reason, str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", fallback_reason)
        ):
            raise ValueError("invalid Laya fallback reason")
        if (fallback_used is True) != (fallback_reason is not None):
            raise ValueError("inconsistent Laya fallback metadata")
        encoded = json_dumps(safe, separators=(",", ":"), sort_keys=True)
        if len(encoded) > 8000:
            raise ValueError("Laya decision metadata exceeds snapshot limit")
        if not self.enabled:
            return False
        return self._enqueue(
            "snapshot",
            {"created_at": time.time(), "name": "laya_decision", "metrics_json": encoded},
        )

    def record_laya_eligibility(
        self,
        *,
        decision_id: str,
        mode: str,
        category: str,
        provider_label: str = "generic_mcp",
    ) -> bool:
        """Record one validated Laya inference attempt before model execution."""
        from . import telemetry as _telemetry
        if not isinstance(decision_id, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(decision_id):
            raise ValueError("invalid Laya decision_id")
        if mode != "advisory":
            raise ValueError("invalid Laya mode")
        if not isinstance(category, str) or category not in _telemetry._LAYA_DECISION_OPTIONS:
            raise ValueError("invalid Laya category")
        if not isinstance(provider_label, str) or not _telemetry._LAYA_IDENTIFIER.fullmatch(provider_label):
            raise ValueError("invalid Laya provider_label")
        encoded = json_dumps(
            {"decision_id": decision_id, "mode": mode, "category": category, "provider_label": provider_label},
            separators=(",", ":"), sort_keys=True,
        )
        if not self.enabled:
            return False
        return self._enqueue(
            "snapshot",
            {"created_at": time.time(), "name": "laya_decision_eligible", "metrics_json": encoded},
        )

    def record_evaluation(
        self,
        *,
        task_id: str,
        cohort: str,
        quality_pass: bool | None = None,
        test_pass: bool | None = None,
        duration_ms: float = 0.0,
    ) -> dict[str, Any]:
        task_id = str(task_id).strip()
        if not task_id or len(task_id) > 96 or not re.fullmatch(r"[A-Za-z0-9._:-]+", task_id):
            return {"success": False, "error": "task_id must be an opaque identifier up to 96 characters", "terminal": True}
        if cohort not in {"hub_on", "hub_off"}:
            return {"success": False, "error": "cohort must be hub_on or hub_off", "terminal": True}
        if quality_pass is not None and not isinstance(quality_pass, bool):
            return {"success": False, "error": "quality_pass must be boolean", "terminal": True}
        if test_pass is not None and not isinstance(test_pass, bool):
            return {"success": False, "error": "test_pass must be boolean", "terminal": True}
        accepted = self.record_snapshot("agent_evaluation", {
            "task_id": task_id,
            "cohort": cohort,
            "quality_pass": quality_pass,
            "test_pass": test_pass,
            "duration_ms": max(0.0, float(duration_ms)),
        })
        if not accepted:
            return {"success": False, "error": "telemetry_disabled" if not self.enabled else "telemetry_queue_rejected", "terminal": True}
        return {"success": True, "task_id": task_id, "cohort": cohort}

    def record_request_evaluation(self, evaluation: Any, *, duration_ms: float) -> dict[str, Any]:
        """Persist request-attached A/B metadata with measured server duration."""
        if not isinstance(evaluation, dict):
            return {"success": False, "error": "evaluation must be an object", "terminal": True}
        try:
            measured = max(0.0, float(duration_ms))
        except (TypeError, ValueError):
            return {"success": False, "error": "duration_ms must be numeric", "terminal": True}
        result = self.record_evaluation(
            task_id=evaluation.get("task_id", ""),
            cohort=evaluation.get("cohort", ""),
            quality_pass=evaluation.get("quality_pass"),
            test_pass=evaluation.get("test_pass"),
            duration_ms=measured,
        )
        if result.get("success"):
            result["duration_ms"] = measured
        return result

    @staticmethod
    def _evaluation_summary(rows: list[tuple[Any, ...]]) -> dict[str, Any]:
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for _created_at, raw_metrics in rows:
            try:
                metrics = json.loads(raw_metrics)
            except (TypeError, ValueError):
                continue
            if not isinstance(metrics, dict):
                continue
            task_id = metrics.get("task_id")
            cohort = metrics.get("cohort")
            if not isinstance(task_id, str) or cohort not in {"hub_on", "hub_off"}:
                continue
            latest[(task_id, cohort)] = metrics
        matched = [
            task_id for task_id in {key[0] for key in latest}
            if (task_id, "hub_on") in latest and (task_id, "hub_off") in latest
        ]
        cohorts: dict[str, dict[str, Any]] = {}
        for cohort in ("hub_on", "hub_off"):
            records = [latest[(task_id, cohort)] for task_id in matched]
            durations = [float(item.get("duration_ms", 0) or 0) for item in records]
            quality = [item["quality_pass"] for item in records if isinstance(item.get("quality_pass"), bool)]
            tests = [item["test_pass"] for item in records if isinstance(item.get("test_pass"), bool)]
            cohorts[cohort] = {
                "records": len(records),
                "avg_duration_ms": round(sum(durations) / len(durations), 1) if durations else 0.0,
                "quality_evaluated": len(quality),
                "quality_pass_rate": round(sum(quality) / len(quality), 4) if quality else None,
                "tests_evaluated": len(tests),
                "test_pass_rate": round(sum(tests) / len(tests), 4) if tests else None,
            }
        gate = {"verdict": "hold", "reason": "insufficient_matched_tasks", "minimum_matched_tasks": 10}
        if len(matched) >= 10:
            on, off = cohorts["hub_on"], cohorts["hub_off"]
            evidence_complete = on["quality_evaluated"] == len(matched) and off["quality_evaluated"] == len(matched) and on["tests_evaluated"] == len(matched) and off["tests_evaluated"] == len(matched)
            if not evidence_complete:
                gate = {"verdict": "hold", "reason": "missing_quality_or_test_evidence", "minimum_matched_tasks": 10}
            elif on["quality_pass_rate"] < off["quality_pass_rate"] or on["test_pass_rate"] < off["test_pass_rate"]:
                gate = {"verdict": "hold", "reason": "quality_or_test_regression", "minimum_matched_tasks": 10}
            elif on["avg_duration_ms"] < off["avg_duration_ms"]:
                gate = {"verdict": "promote", "reason": "quality_test_safe_and_faster", "minimum_matched_tasks": 10}
            else:
                gate = {"verdict": "hold", "reason": "no_duration_improvement", "minimum_matched_tasks": 10}
        return {
            "verdict": "comparison_ready" if matched else "insufficient_evidence",
            "matched_tasks": len(matched),
            "cohorts": cohorts,
            "gate": gate,
        }
