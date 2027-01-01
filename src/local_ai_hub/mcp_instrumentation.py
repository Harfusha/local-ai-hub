from __future__ import annotations

import functools
from contextvars import ContextVar
from dataclasses import dataclass
import inspect
import re
import sys
import threading
import time
from typing import Any
import uuid

from .client import CURRENT_REQUEST_ATTEMPTS
from .telemetry_modes import telemetry_mode_settings
from .operation_contracts import mcp_accounting_labels, operation_output_contract_failure


class ClientRootResolutionError(ValueError):
    """An explicitly supplied adapter root could not be resolved safely."""


def _get_services_module() -> Any:
    for mod_name, mod in list(sys.modules.items()):
        if mod_name.startswith("local_ai_hub._mcp_server_") and mod is not None:
            return mod
    from . import mcp_server
    return mcp_server



@dataclass(frozen=True, slots=True)
class _WireAdoptionItem:
    tool: str
    arguments: dict[str, Any]
    duration_ms: float
    event_id: str
    attempts: int
    retries: int
    recommended: bool
    predispatch: bool
    predispatch_reason: str | None
    exception_reason: str | None


class _PendingWireAdoption:
    """One SDK call's pending adoption, safe across its worker cancellation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[_WireAdoptionItem] = []
        self._closed = False

    def offer(self, item: _WireAdoptionItem) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._items.append(item)
            return True

    def close(self) -> tuple[_WireAdoptionItem, ...]:
        with self._lock:
            self._closed = True
            items = tuple(self._items)
            self._items.clear()
            return items


_CURRENT_WIRE_ADOPTION: ContextVar[_PendingWireAdoption | None] = ContextVar(
    "local_ai_mcp_pending_adoption", default=None,
)


def _exception_adoption_reason(exc: Any) -> str:
    return ("timeout" if isinstance(exc, TimeoutError)
            else "unavailable" if isinstance(exc, ConnectionError)
            else "policy" if isinstance(exc, PermissionError) else "other")


def _record_wire_adoption_item(services_module: Any, item: _WireAdoptionItem,
                               result: Any, *, duration_ms: float | None = None,
                               abandoned: bool = False) -> None:
    if abandoned:
        # A cancelled/failed wire cannot establish a usable result. Do not
        # claim a mutation failed; its outcome may be unknown to the caller.
        result = ({"success": False, "operation_not_started": True}
                  if item.predispatch else {"success": False, "outcome_unknown": True})
    outcome = services_module._operation_outcome(result)
    reason = (item.exception_reason if outcome == "failed" else
              item.predispatch_reason if outcome == "blocked" else None)
    routing = result.get("routing") if isinstance(result, dict) else None
    recommended = bool(not abandoned and item.recommended and isinstance(result, dict) and (
        isinstance(result.get("local_handoff"), dict)
        or isinstance(routing, dict) and isinstance(routing.get("semantic_handoff"), dict)
    ))
    services_module._record_adoption(
        item.tool, item.arguments, result,
        item.duration_ms if duration_ms is None else duration_ms,
        recommended=recommended, event_id=item.event_id, attempts=item.attempts,
        retries=item.retries, **({"failure_reason": reason} if reason is not None else {}),
    )


def _record_or_defer_adoption(services_module: Any, tool: str, arguments: dict[str, Any],
                              result: Any, duration_ms: float, *, failed: bool = False,
                              recommended: bool = False, event_id: str = "", attempts: int = 0,
                              retries: int = 0) -> None:
    pending = _CURRENT_WIRE_ADOPTION.get()
    if pending is None:
        services_module._record_adoption(tool, arguments, result, duration_ms, failed=failed,
                                         recommended=recommended, event_id=event_id,
                                         attempts=attempts, retries=retries)
        return
    predispatch = isinstance(result, dict) and result.get("operation_not_started") is True
    item = _WireAdoptionItem(
        tool, {key: arguments[key] for key in ("action", "root", "adoption_signal", "target_tool", "target_action")
               if key in arguments}, duration_ms, event_id, attempts, retries, recommended,
        predispatch, services_module._adoption_reason(result.get("error")) if predispatch else None,
        _exception_adoption_reason(result) if failed else None,
    )
    if not pending.offer(item):
        # asyncio.to_thread may finish after the SDK task was cancelled. The
        # current receipt owns the close/add race; record exactly one unknown.
        _record_wire_adoption_item(services_module, item, None, abandoned=True)

def _sanitize_telemetry_payload(value: Any, *, field: str = "", context: str = "") -> Any:
    """Preserve metrics and known labels while removing untrusted diagnostic text."""
    services_module = _get_services_module()
    # Resolve the current service owner once for this synchronous projection.
    # Keep any explicitly supplied alternate recursion hook, without caching
    # service authority across calls.
    recursive_hook = services_module._sanitize_telemetry_payload

    def sanitize(value: Any, *, field: str = "", context: str = "") -> Any:
        if field in {"detail", "queue", "hotspots", "decision_grade"}:
            context = field
        if isinstance(value, dict):
            return {
                str(key): recurse(item, field=str(key), context=context)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [recurse(item, field=field, context=context) for item in value]
        if not isinstance(value, str):
            return value

        if field == "writer_error_attempts_unit" and value == "attempts":
            return value
        if services_module._TELEMETRY_SENSITIVE_TEXT_FIELD_RE.search(field):
            return "Error details omitted"
        if context == "detail":
            if field == "omitted_sections":
                return value if value in services_module._TELEMETRY_DETAIL_LABELS["omitted_sections"] else "Error details omitted"
            return value if value in services_module._TELEMETRY_DETAIL_LABELS.get(field, frozenset()) else "Error details omitted"
        if context == "queue":
            return "Error details omitted"
        if context == "hotspots":
            return value if value in services_module._TELEMETRY_HOTSPOT_LABELS.get(field, frozenset()) else "Error details omitted"
        if context == "decision_grade":
            if field in {"action", "component", "error_type", "operation", "route", "signal", "type"}:
                return services_module._safe_error_metadata(value)
            return "Error details omitted"
        if context == "error_fingerprints" and field in {"component", "error_type", "operation"}:
            return services_module._safe_error_metadata(value)
        if context == "by_operation" and field in {"action", "event_type"}:
            return services_module._safe_error_metadata(value)
        if context == "window" and field == "scope":
            return value if value in {"window", "process"} else "Error details omitted"
        return services_module._safe_error_metadata(value)
    recurse = sanitize if recursive_hook is _sanitize_telemetry_payload else recursive_hook
    return sanitize(value, field=field, context=context)


def _telemetry_failure(value: Any) -> dict[str, Any]:
    if isinstance(value, BaseException):
        retryable = isinstance(value, (TimeoutError, ConnectionError, OSError))
        status_code = 503 if retryable else 500
        terminal = not retryable
    else:
        status = value if isinstance(value, dict) else {}
        supplied_status = status.get("status_code")
        status_code = supplied_status if type(supplied_status) is int and 100 <= supplied_status <= 599 else 500
        retryable = status.get("retryable") if type(status.get("retryable")) is bool else status_code >= 500
        terminal = status.get("terminal") if type(status.get("terminal")) is bool else not retryable
    result: dict[str, Any] = {
        "success": False,
        "status_code": status_code,
        "terminal": terminal,
        "retryable": retryable,
        "error": "Telemetry report failed; details omitted",
    }
    if isinstance(value, dict):
        for key in ("degraded", "stale"):
            if type(value.get(key)) is bool:
                result[key] = value[key]
    return result

def _preserve_contract_state(raw: Any, projected: Any) -> Any:
    """Restore bounded result-state fields after projection and compaction."""
    services_module = _get_services_module()
    state_keys = {
        *services_module._RELIABILITY_PROTECTED_KEYS,
        "hub_online", "status_code", "error", "cancel", "timed_out",
    }
    recursive_hook = services_module._preserve_contract_state
    bound_context = None

    def bound(value: Any) -> Any:
        nonlocal bound_context
        if bound_context is None:
            from .mcp_response_budget import _bound_context_json_recursor
            bound_context = _bound_context_json_recursor(services_module)
        return bound_context(value)

    def preserve(raw: Any, projected: Any) -> Any:
        if isinstance(raw, dict) and isinstance(projected, dict):
            for key in state_keys:
                if key not in raw:
                    continue
                value = raw[key]
                if key == "success" and projected.get("success") is False and value is True:
                    continue
                if key == "error" and isinstance(value, str):
                    value = value[:500]
                elif key == "evidence" and isinstance(value, list):
                    value = bound(value[:services_module.MAX_EVIDENCE])
                elif key == "evidence_ids" and isinstance(value, (list, tuple)):
                    value = [str(item)[:160] for item in value[:services_module.MAX_EVIDENCE] if str(item)]
                elif key == "cancel":
                    value = bound(value)
                elif key == "retry_after_seconds":
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not services_module.math.isfinite(value) or value < 0:
                        continue
                projected[key] = value
            if not projected.get("evidence_ids"):
                context_pack = raw.get("adaptive_context_pack") or raw.get("context_pack")
                evidence = context_pack.get("evidence") if isinstance(context_pack, dict) else None
                if isinstance(evidence, list):
                    ids = [
                        str(item.get("evidence_id"))[:160]
                        for item in evidence[:services_module.MAX_EVIDENCE]
                        if isinstance(item, dict) and item.get("evidence_id")
                    ]
                    if ids:
                        projected["evidence_ids"] = ids
            for key, value in raw.items():
                if key in projected and key not in state_keys:
                    projected[key] = recurse(value, projected[key])
            return projected
        if isinstance(raw, list) and isinstance(projected, list):
            for index, value in enumerate(raw[:len(projected)]):
                projected[index] = recurse(value, projected[index])
        return projected
    recurse = preserve if recursive_hook is _preserve_contract_state else recursive_hook
    return preserve(raw, projected)


def _telemetry_status_projection(value: Any) -> dict[str, Any]:
    """Keep status telemetry decision-grade instead of returning the full report."""
    services_module = _get_services_module()
    if not isinstance(value, dict):
        return {"success": False, "terminal": True, "retryable": False, "error": "telemetry response must be an object"}
    envelope_success = bool(value.get("success", True))
    report = value.get("report") if isinstance(value.get("report"), dict) else value
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    keep_summary = (
        "events", "cache_hits", "coalesced", "input_tokens", "output_tokens",
        "avoided_cloud_tokens", "avg_duration_ms", "duration_observed_events",
        "duration_unknown_events", "failure_rate", "avg_queue_wait_ms",
        "queue_wait_observed_events", "queue_wait_unknown_events",
        "model_load_duration_observed_events", "model_load_duration_unknown_events",
        "fallback_count", "degraded_count", "retry_count", "retry_count_observed_events",
        "retry_count_unknown_events", "cache_hit_rate", "net_cloud_token_delta_est",
        "preprocessed_query_hits", "preprocessed_query_events", "preprocessed_query_hit_rate",
    )
    projected_summary = {key: summary[key] for key in keep_summary if key in summary}
    scope = summary.get("scope", report.get("scope"))
    if isinstance(scope, str) and scope in {"window", "process"}:
        projected_summary["scope"] = scope
    summary_cache_stale = summary.get("summary_cache_stale", report.get("summary_cache_stale"))
    if type(summary_cache_stale) is bool:
        projected_summary["summary_cache_stale"] = summary_cache_stale
    writer = summary.get("writer")
    if isinstance(writer, dict):
        projected_writer: dict[str, Any] = {}
        numeric_fields = {
            "process_started_at", "snapshot_end_at", "interval_seconds",
            "accepted_rate", "overflow_rejection_rate", "post_acceptance_loss_rate",
            "written_rate", "pending_rate",
        }
        count_fields = {
            "attempted", "accepted", "rejected_overflow", "lost_after_acceptance",
            "processed", "written", "pending", "dropped", "writer_errors", "writer_error_attempts",
        }
        for key in numeric_fields:
            if key not in writer:
                continue
            item = writer[key]
            if key.endswith("_rate") and item is None:
                projected_writer[key] = item
            elif type(item) in {int, float} and services_module.math.isfinite(item):
                lower, upper = (0.0, 1.0) if key.endswith("_rate") else (0.0, None)
                if item >= lower and (upper is None or item <= upper):
                    projected_writer[key] = item
        for key in count_fields:
            item = writer.get(key)
            if type(item) is int and item >= 0:
                projected_writer[key] = item
        if isinstance(writer.get("scope"), str) and writer["scope"] == "current_process":
            projected_writer["scope"] = "current_process"
        for key in ("accounting_balanced", "activity_observed"):
            if type(writer.get(key)) is bool:
                projected_writer[key] = writer[key]
        if "writer_error_attempts" in projected_writer:
            projected_writer["writer_error_attempts_unit"] = "attempts"
        projected_summary["writer"] = projected_writer
    projected: dict[str, Any] = {
        "success": envelope_success and bool(report.get("success", True)),
        "window": services_module._sanitize_telemetry_payload(report.get("window") if isinstance(report.get("window"), dict) else {}, field="window"),
        "summary": services_module._sanitize_telemetry_payload(projected_summary, field="summary"),
        "queue": services_module._sanitize_telemetry_payload(report.get("queue") if isinstance(report.get("queue"), dict) else summary.get("queue", {}), field="queue"),
        "hotspots": services_module._sanitize_telemetry_payload(list(report.get("hotspots") or [])[:12], field="hotspots"),
        "by_operation": services_module._sanitize_telemetry_payload(list(report.get("by_operation") or [])[:20], field="by_operation"),
        "error_fingerprints": services_module._sanitize_telemetry_payload(list(report.get("error_fingerprints") or [])[:12], field="error_fingerprints"),
        "detail": services_module._sanitize_telemetry_payload(report.get("detail") if isinstance(report.get("detail"), dict) else {}, field="detail"),
        "decision_grade": services_module._sanitize_telemetry_payload(report.get("decision_grade") if isinstance(report.get("decision_grade"), dict) else {}, field="decision_grade"),
    }
    if value.get("error") or report.get("error"):
        projected.update(services_module._telemetry_failure(value if value.get("error") else report))
    return projected

def _schema_descriptor(tool_name: str) -> dict[str, Any]:
    """Return a current public-tool descriptor for token-cost estimation."""
    services_module = _get_services_module()
    from .mcp_accounting import schema_descriptor
    return schema_descriptor(tool_name, services_module.__dict__, services_module._all_desc_map)


def _tool_catalog_schema_tokens() -> int:
    """Read the immutable estimate of the currently published MCP catalog.

    The estimate is separate from protocol cost; it does not establish how
    often a particular host actually reinjected the catalog. Publishing it at
    reconciliation keeps worker accounting independent of mutable features.
    """
    services_module = _get_services_module()
    return services_module._CATALOG_ACCOUNTING_ESTIMATE


def _operation_outcome(payload: Any) -> str:
    """Keep local adoption and HTTP accounting consistent for the same event."""
    if not isinstance(payload, dict):
        return "failed"
    if payload.get("outcome_unknown") is True:
        return "outcome_unknown"
    from .semantic_quality import semantic_job_pending
    if payload.get("in_progress") is True or semantic_job_pending(payload):
        return "in_progress"
    if (any(payload.get(key) is True for key in ("blocked", "policy_blocked", "unsupported", "operation_not_started"))
            or payload.get("status_code") in (401, 403)):
        return "blocked"
    if payload.get("success") is not True:
        return "failed"
    return "fallback_used" if payload.get("fallback_used") is True else "used"


def _mcp_http_request_id(
    tool_name: str, operation: str, response: Any, *, diagnostics_enabled: bool,
    attempts: list[tuple[str, int]] | None = None,
) -> str:
    """Keep exact client-issued HTTP IDs for detailed solve/reason attribution."""
    if not diagnostics_enabled or not (
        (tool_name == "local_ai_repo" and operation == "solve")
        or (tool_name == "local_ai_task" and operation == "reason")
    ):
        return ""
    request_id = response.get("request_id") if isinstance(response, dict) else None
    if not isinstance(request_id, str) or not re.fullmatch(r"req_[0-9a-f]{12}", request_id):
        return ""
    return request_id if attempts and any(attempt_id == request_id for attempt_id, _ in attempts) else ""


def _record_tool_accounting(
    *, tool_name: str, arguments: dict[str, Any], response: Any,
    measured: dict[str, Any], metadata: dict[str, Any], result_id_value: str = "",
    event_id: str = "", duration_ms: float = 0.0, call_success: bool | None = None,
    include_request_id: bool = False, attribution_request_id: str = "",
    record_agent_diagnostics: bool = False,
    _wire_response_receipt: tuple[Any, int] | None = None,
) -> None:
    services_module = _get_services_module()
    if not telemetry_mode_settings(services_module.CFG)[1]:
        return
    try:
        outcome_payload = (response.get("structuredContent") if isinstance(response, dict)
                           and isinstance(response.get("content"), list)
                           and isinstance(response.get("structuredContent"), dict) else response)
        outcome = _operation_outcome(outcome_payload)
        tool_label, operation_label = mcp_accounting_labels(tool_name, arguments.get("action"))
        event = services_module.finalize_tool_accounting(
            tool_name=tool_name, arguments=arguments, response=response, measured=measured,
            schema_tokens_est=services_module._CATALOG_ACCOUNTING_ESTIMATE, metadata=metadata,
            **({"_wire_response_receipt": _wire_response_receipt} if _wire_response_receipt is not None else {}),
        )
        # Token estimation above uses the actual submitted names/arguments;
        # only canonical low-cardinality labels leave this accounting boundary.
        retry_count = measured.get("transport_retry_count")
        if type(retry_count) is int and retry_count >= 0:
            event["retry_count"] = retry_count
        event.update({"tool": tool_label, "agent": services_module.AGENT_NAME, "created_at": services_module.time.time()})
        if isinstance(outcome_payload, dict):
            for field in ("degraded", "fallback_used"):
                if type(outcome_payload.get(field)) is bool:
                    event[field] = outcome_payload[field]
        if event_id:
            raw_root = arguments.get("root", "")
            root = raw_root if isinstance(raw_root, str) and (services_module.os.path.isabs(raw_root) or services_module.ntpath.isabs(raw_root)) else ""
            event.update({"event_id": event_id, "operation": operation_label,
                          "operation_outcome": outcome,
                          "root": root, "duration_ms": duration_ms, "success": call_success})
            request_id = attribution_request_id if include_request_id else ""
            if request_id and (not re.fullmatch(r"req_[0-9a-f]{12}", request_id)
                               or not services_module.detailed_diagnostics_enabled(services_module.CFG)):
                request_id = ""
            if request_id:
                event["request_id"] = request_id
        services_module.CONTEXT_LEDGER.record(
            tool=tool_label,
            operation=operation_label,
            request_tokens=event["agent_tool_request_tokens_est"],
            response_tokens=event["agent_tool_response_tokens_est"],
            saved_tokens=event["projected_response_saved_tokens_est"],
            cache_outcome=event["cache_outcome"],
            result_id=result_id_value,
            session_id=arguments.get("session_id", ""),
        )
        services_module._ACCOUNTING_REPORTER.record(event)

        try:
            if not record_agent_diagnostics:
                return
            from .agent_telemetry import record_agent_event
            record_agent_event(
                agent=arguments.get("agent") or services_module.AGENT_NAME or "generic",
                tool=tool_label,
                action=operation_label,
                profile=arguments.get("response_profile") or "compact",
                outcome=(outcome if call_success is None else
                         "success" if call_success else "error"),
                duration_ms=duration_ms,
                tokens_est=event.get("agent_tool_response_tokens_est", 0),
                tokens_saved_est=event.get("projected_response_saved_tokens_est", 0),
                write_allowed=lambda: services_module.detailed_diagnostics_enabled(services_module.CFG),
            )
        except Exception:
            pass
    except Exception:
        pass


def _project_minimal_agent_response(result: dict[str, Any], tool: str, action: str) -> dict[str, Any]:
    """Strict minimal profile projection: returns ONLY core decision-grade payload."""
    minimal: dict[str, Any] = {}
    if "success" in result:
        minimal["success"] = result["success"]
    if "error" in result:
        minimal["error"] = result["error"]
    if "terminal" in result:
        minimal["terminal"] = result["terminal"]
    if "context_id" in result:
        minimal["context_id"] = result["context_id"]

    if "task" in result and isinstance(result["task"], dict):
        t = result["task"]
        min_task = {
            "task_id": t.get("task_id"),
            "status": t.get("status"),
        }
        if "checkpoint" in t and isinstance(t["checkpoint"], dict):
            cp = t["checkpoint"]
            if "phase" in cp:
                min_task["phase"] = cp["phase"]
            if "next_action" in cp:
                min_task["next_action"] = cp["next_action"]
            state_data = cp.get("state_data")
            if isinstance(state_data, dict):
                contract_state = {
                    key: state_data[key]
                    for key in ("memory_context", "memory_audit")
                    if key in state_data
                }
                if contract_state:
                    min_task["checkpoint"] = {"state_data": contract_state}
        minimal["task"] = min_task

    if "completion" in result:
        minimal["completion"] = result["completion"]
    if "unsatisfied_criteria" in result:
        minimal["unsatisfied_criteria"] = result["unsatisfied_criteria"]

    for key in ("matches", "symbols", "results", "files", "references"):
        if key in result and isinstance(result[key], list):
            if tool == "local_ai_repo" and action == "search" and key == "results":
                from .projection import EVIDENCE_PROVENANCE_FIELDS, mark_evidence_projection_partial

                hits = []
                for item in result[key][:24]:
                    if isinstance(item, dict) and (
                        any(field in item for field in EVIDENCE_PROVENANCE_FIELDS)
                        or ("start_line" in item and "end_line" in item)
                    ):
                        fields = {"path", "start_line", "end_line", "evidence_id"} | EVIDENCE_PROVENANCE_FIELDS
                        hit = {field: value for field, value in item.items() if field in fields}
                        if any(isinstance(item.get(field), str) and item[field] for field in ("text", "raw")):
                            mark_evidence_projection_partial(hit, item, "minimal_response")
                        hits.append(hit)
                    else:
                        hit = ({field: item[field] for field in ("path", "start_line", "end_line", "evidence_id")
                                if field in item} if isinstance(item, dict) else item)
                        if isinstance(hit, dict) and (item.get("partial") is True or item.get("truncated") is True):
                            hit["partial"] = True
                        hits.append(hit)
                minimal[key] = hits
                minimal["count"] = len(result[key])
                continue
            minimal[key] = [
                {"path": it.get("path") or it.get("file"), "line": it.get("line") or it.get("lineno")}
                if isinstance(it, dict) and ("path" in it or "file" in it)
                else it
                for it in result[key][:24]
            ]
            minimal["count"] = len(result[key])

    for key in ("text", "content"):
        if key in result:
            minimal[key] = result[key]
    for key in ("path", "line_start", "line_end", "total_lines", "virtualized", "lease_id", "released_rows", "lease", "mutation_applied"):
        if key in result:
            minimal[key] = result[key]
    for key in (
        "advisory_only", "semantic_quality", "review_consistency", "quality_warning",
        "bypass_reason", "task_id",
    ):
        if key in result:
            minimal[key] = result[key]
    if tool == "local_ai_task" and action == "assist":
        # Assist is a caller-requested inference result. The shared minimal
        # projection must retain its bounded output and completion contract.
        for key in ("complete", "task_kind", "purpose", "result", "model", "executed_tools"):
            if key in result:
                minimal[key] = result[key]
    if tool == "local_ai_coord" and action.startswith("task_"):
        for key in ("context_id", "request_id"):
            if key in result:
                minimal[key] = result[key]

    return minimal if len(minimal) > 1 else result


def _agent_output(
    value: Any,
    tool: str,
    arguments: dict[str, Any],
    *,
    retain_internal_metadata: bool = False,
) -> Any:
    """Keep internal observations out of ordinary agent responses.

    Agent MCP responses are clean by default. Background debug traces (SQLite)
    operate independently and do not pollute agent context windows.
    """
    services_module = _get_services_module()
    learning_field = ({
        "candidate_create": "candidate", "candidate_advance": "candidate", "candidate_promote": "decision",
    }.get(arguments.get("action")) if tool == "local_ai_task" else None)
    if (learning_field and isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get(learning_field), dict)):
        # Metrics and empty fields are part of the signed candidate snapshot,
        # even when their names resemble ordinary diagnostic envelope fields.
        envelope = _agent_output(
            {key: item for key, item in value.items() if key != learning_field},
            tool, arguments, retain_internal_metadata=retain_internal_metadata,
        )
        envelope[learning_field] = services_module.copy.deepcopy(value[learning_field])
        return envelope
    detail_checker = getattr(services_module, "agent_diagnostics_enabled", None)
    detail_enabled = detail_checker(services_module.CFG, arguments) if detail_checker else False
    budget_enabled = services_module.agent_response_budget_enabled(arguments, detail_enabled)
    # Full telemetry capture stays internal. It must not turn every ordinary
    # agent response into a diagnostics response; agent_diagnostics_enabled
    # also requires the explicit debug profile or output-diagnostics setting.
    internal_fields = (
        {key: value[key] for key in ("response_budget", "token_efficiency", "request_id", "reused") if key in value}
        if retain_internal_metadata and isinstance(value, dict) else {}
    )
    recovery_fields = (
        {key: value[key] for key in ("next_action", "task_context_artifact_id") if isinstance(value.get(key), str)}
        if tool == "local_ai_coord" and arguments.get("action") == "context_compile"
        and isinstance(value, dict) and value.get("success") is False else {}
    )
    truncated = (
        isinstance(value, dict)
        and isinstance(value.get("response_budget"), dict)
        and value["response_budget"].get("truncated") is True
    )
    projector = (services_module.project_status_response if tool == "local_ai_status"
                 else services_module.project_pubsub_poll_response if tool == "local_ai_coord" and arguments.get("action") == "pubsub_poll"
                 else services_module.project_wait_event_response if tool == "local_ai_coord" and arguments.get("action") == "wait_for_event"
                 else services_module.project_agent_response)
    extra = arguments.get("extra_fields") or ()
    if tool == "local_ai_repo" and arguments.get("action") == "git_diff":
        extra = tuple(dict.fromkeys((*extra, "diff_sha256", "stats_complete", "paths_complete", "comparison", "rev1", "rev2", "resolved_rev1", "resolved_rev2")))
    profile = str(arguments.get("response_profile") or "").strip().lower()
    task_state = tool == "local_ai_coord" and str(arguments.get("action") or "").startswith("task_")
    result = (services_module._task_private_state_projection(value)
              if task_state and profile != "minimal"
              else projector(value, enabled=detail_enabled, extra_fields=extra,
                             include_response_budget=budget_enabled))
    if isinstance(value, dict) and isinstance(result, dict):
        for field in ("request_id", "context_id", "evidence_id", "artifact_id"):
            item = value.get(field)
            if (isinstance(item, str) and len(item) <= (160 if field == "request_id" else 4096)
                    and (field != "request_id" or item)
                    and not any(ord(char) < 32 or ord(char) == 127 for char in item)):
                result[field] = item
        for field in ("evidence_ids", "artifact_ids"):
            items = value.get(field)
            if isinstance(items, list) and len(items) <= 64 and all(
                isinstance(item, str) and 0 < len(item) <= 200
                and not any(ord(char) < 32 or ord(char) == 127 for char in item)
                for item in items
            ):
                result[field] = items
        if tool == "local_ai_coord" and arguments.get("action") == "plan_get":
            for field in (
                "file_revision", "rel_path", "partial", "truncated", "complete",
                "next_action", "omitted_fields", "incomplete_fields",
            ):
                if field in value:
                    result[field] = value[field]
            plan_id = value.get("plan_id") or arguments.get("plan_id")
            if isinstance(plan_id, str) and plan_id:
                result.setdefault("plan_id", plan_id)
        if tool == "local_ai_artifact" and value.get("success") is True:
            artifact_action = arguments.get("action")
            if artifact_action in {"get", "slice"}:
                fields = (
                    ("artifact_id", "kind", "slices", "total_chars", "sections", "truncated", "budget_limited")
                    if isinstance(value.get("slices"), list)
                    else ("artifact_id", "kind", "text", "offset", "next_offset", "total_chars", "sections",
                      "section", "requested_max_chars", "effective_max_chars")
                )
                fields += ("sections_truncated", "partial", "truncated", "complete", "has_more", "budget_limited")
                result.update({field: services_module.copy.deepcopy(value[field]) for field in fields if field in value})
            elif artifact_action == "list" and isinstance(value.get("artifacts"), list):
                result["artifacts"] = services_module.copy.deepcopy(value["artifacts"])
            elif artifact_action == "source":
                from .source_slice import SOURCE_SLICE_FIELDS
                result.update({field: value[field] for field in SOURCE_SLICE_FIELDS if field in value})
    if (tool == "local_ai_task" and arguments.get("action") == "hardware_benchmark"
            and isinstance(value, dict) and isinstance(result, dict)):
        result.update({key: value[key] for key in services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS if key in value})
    operation = arguments.get("laya_operation")
    if (tool == "local_ai_coord" and arguments.get("action") == "curate_dataset"
            and isinstance(operation, dict) and operation.get("action") == "runtime_status"
            and isinstance(value, dict) and isinstance(value.get("runtime"), dict)
            and isinstance(result, dict)):
        allowed = {
            "model_configuration", "missing_configuration_fields", "provider_close_configured",
            "idle_unload_seconds", "inflight", "loading", "closing", "runtime_verification",
            "device_policy", "loaded_device_class", "device_fallback",
        }
        result["runtime"] = {key: item for key, item in value["runtime"].items() if key in allowed}

    # local_ai_status already has a dedicated compact projection above. The
    # generic minimal projection drops its required readiness identity fields.
    from .mcp_response_budget import (
        BINARY_ARTIFACT_METADATA_FIELDS, EVIDENCE_PAGE_FIELDS, FILE_PAGE_FIELDS, WORKSPACE_PAGE_FIELDS,
        is_binary_artifact_metadata, is_evidence_page, is_file_page, is_workspace_page,
    )
    from .structural_page_contract import STRUCTURAL_PAGE_FIELDS, is_structural_page
    from .api_spec_page import API_SPEC_PAGE_FIELDS, is_api_spec_page
    api_spec_page = is_api_spec_page(value, tool, arguments.get("action"))
    evidence_page = is_evidence_page(value, tool, arguments.get("action"))
    binary_metadata = is_binary_artifact_metadata(value, tool, arguments)
    file_page = is_file_page(value, tool, arguments.get("action"))
    workspace_page = is_workspace_page(value, tool, arguments.get("action"))
    structural_page = is_structural_page(value, tool, arguments.get("action"))
    source_slice = tool in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source"
    relation_page = (tool == "local_ai_repo" and arguments.get("action") in {"callers", "callees", "implementations"}
                     and isinstance(value, dict) and value.get("success") is True
                     and isinstance(value.get(arguments["action"]), list))
    if (profile == "minimal" and tool != "local_ai_status" and not source_slice
            and not evidence_page and not structural_page and not relation_page and not api_spec_page and not file_page and not workspace_page and not binary_metadata
            and isinstance(result, dict) and result.get("success") is True):
        result = _project_minimal_agent_response(result, tool=tool, action=str(arguments.get("action", "")))

    if isinstance(result, dict):
        if retain_internal_metadata:
            result.update(internal_fields)
        result.update(recovery_fields)
        if truncated:
            result["truncated"] = True
    result = services_module._reconcile_existing_budget(result) or result
    # Reconciliation updates accounting after the first projection. Project
    # once more so that private envelope fields stay off the wire by default.
    projected = projector(result, enabled=detail_enabled, extra_fields=extra,
                          include_response_budget=budget_enabled)
    if (tool == "local_ai_task" and arguments.get("action") == "hardware_benchmark"
            and isinstance(result, dict) and isinstance(projected, dict)):
        projected.update({
            key: result[key] for key in services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS
            if key in result
        })
        if budget_enabled and "response_budget" in result:
            projected["response_budget"] = result["response_budget"]
    projected = services_module._reconcile_existing_budget(projected) or projected
    if source_slice and isinstance(value, dict) and isinstance(projected, dict):
        from .source_slice import SOURCE_SLICE_FIELDS
        projected.update({field: value[field] for field in SOURCE_SLICE_FIELDS if field in value})
    if (tool == "local_ai_task" and arguments.get("action") == "hardware_benchmark"
            and isinstance(result, dict) and isinstance(projected, dict)):
        projected.update({key: result[key] for key in services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS if key in result})
        if budget_enabled and "response_budget" in result:
            projected["response_budget"] = result["response_budget"]
    if (tool == "local_ai_work" and arguments.get("action") == "submit"
            and isinstance(value, dict) and isinstance(projected, dict)):
        for key in ("work_id", "status", "idempotent_replay", "conflict", "outcome_unknown",
                    "terminal", "retryable", "operation_not_started"):
            item = value.get(key)
            if isinstance(item, bool) or (isinstance(item, str) and len(item) <= 160
                                          and not any(ord(c) < 32 or ord(c) == 127 for c in item)):
                projected[key] = item
    if (tool == "local_ai_task" and arguments.get("action") == "submit"
            and isinstance(value, dict) and isinstance(projected, dict)):
        # Job identity and replay/durability are the acknowledgement of a
        # committed submission, including under the minimal response profile.
        for field in ("job_id", "task_id", "state", "durability", "admission_state"):
            item = value.get(field)
            if isinstance(item, str) and len(item) <= 160 and not any(ord(c) < 32 or ord(c) == 127 for c in item):
                projected[field] = item
        for field in ("coalesced", "idempotent_replay", "conflict", "outcome_unknown",
                      "terminal", "retryable", "operation_not_started"):
            if isinstance(value.get(field), bool):
                projected[field] = value[field]
    if isinstance(value, dict) and isinstance(projected, dict):
        if task_state and isinstance(value.get("attempt_fence"), dict):
            projected["attempt_fence"] = services_module.copy.deepcopy(value["attempt_fence"])
        for field in ("request_id", "context_id", "evidence_id", "artifact_id"):
            item = value.get(field)
            if isinstance(item, str) and len(item) <= (160 if field == "request_id" else 4096) and not any(
                ord(char) < 32 or ord(char) == 127 for char in item
            ):
                projected[field] = item
        for field in ("evidence_ids", "artifact_ids"):
            items = value.get(field)
            if isinstance(items, list) and len(items) <= 64 and all(
                isinstance(item, str) and 0 < len(item) <= 200
                and not any(ord(char) < 32 or ord(char) == 127 for char in item)
                for item in items
            ):
                projected[field] = items
        if tool == "local_ai_coord" and arguments.get("action") == "plan_get":
            for field in (
                "file_revision", "rel_path", "partial", "truncated", "complete",
                "next_action", "omitted_fields", "incomplete_fields",
            ):
                if field in value:
                    projected[field] = value[field]
            plan_id = value.get("plan_id") or arguments.get("plan_id")
            if isinstance(plan_id, str) and plan_id:
                projected.setdefault("plan_id", plan_id)
    if isinstance(projected, dict) and projected.get("success") is False:
        projected.update(recovery_fields)
    if truncated and isinstance(projected, dict):
        projected["truncated"] = True
    projected = services_module._reconcile_existing_budget(projected) or projected
    if (retain_internal_metadata and tool == "local_ai_coord" and arguments.get("action") == "plan_catalog"
            and isinstance(value, dict) and isinstance(projected, dict)):
        # The wire paginator needs observed file offsets, even after projection.
        # It removes these fields before emitting the response.
        source_rows, rows = value.get("projects"), projected.get("projects")
        if isinstance(source_rows, list) and isinstance(rows, list) and len(source_rows) == len(rows):
            for source, row in zip(source_rows, rows):
                if (isinstance(source, dict) and isinstance(row, dict)
                        and source.get("root") == row.get("root") and source.get("plans") == row.get("plans")):
                    for field in ("_plan_cursors", "_plan_directory_revision"):
                        if field in source:
                            row[field] = source[field]
    if not budget_enabled and not retain_internal_metadata and isinstance(projected, dict):
        budget = projected.pop("response_budget", None)
        if isinstance(budget, dict):
            if budget.get("truncated") is True:
                projected.setdefault("truncated", True)
            required = budget.get("required_tokens")
            if type(required) is int and required >= 0:
                projected.setdefault("required_tokens", required)
    if (tool == "local_ai_repo" and arguments.get("action") == "search"
            and isinstance(value, dict) and value.get("success") is True and isinstance(projected, dict)):
        # Search pagination, nullable completeness and source identity are
        # operation results, not private diagnostic observations.
        from .mcp_response_budget import restore_search_page_metadata

        restore_search_page_metadata(value, projected)
        source_rows, rows = value.get("results"), projected.get("results")
        if isinstance(source_rows, list) and isinstance(rows, list) and len(source_rows) == len(rows):
            restored = []
            for source, row in zip(source_rows, rows):
                if (isinstance(source, dict) and isinstance(row, dict)
                        and isinstance(source.get("path"), str) and source["path"] == row.get("path")
                        and (row.get("line") is None or row["line"] == source.get("start_line", source.get("line")))):
                    row = dict(row)
                    evidence = source.get("evidence_id")
                    if (isinstance(evidence, str) and 0 < len(evidence) <= 4096
                            and not any(ord(c) < 32 or ord(c) == 127 for c in evidence)):
                        row["evidence_id"] = evidence
                    for field in ("start_line", "end_line"):
                        if type(source.get(field)) is int:
                            row[field] = source[field]
                restored.append(row)
            projected["results"] = restored
    if tool == "local_ai_artifact" and isinstance(value, dict) and value.get("success") is True and isinstance(projected, dict):
        artifact_action = arguments.get("action")
        if artifact_action in {"get", "slice"}:
            fields = (
                ("artifact_id", "kind", "slices", "total_chars", "sections", "truncated", "budget_limited")
                if isinstance(value.get("slices"), list)
                else ("artifact_id", "kind", "text", "offset", "next_offset", "total_chars", "sections",
                      "section", "requested_max_chars", "effective_max_chars")
            )
            fields += ("sections_truncated", "partial", "truncated", "complete", "has_more", "budget_limited")
            projected.update({field: services_module.copy.deepcopy(value[field]) for field in fields if field in value})
        elif artifact_action == "list" and isinstance(value.get("artifacts"), list):
            projected["artifacts"] = services_module.copy.deepcopy(value["artifacts"])
    if evidence_page and isinstance(projected, dict):
        projected.update({key: services_module.copy.deepcopy(value[key])
                          for key in EVIDENCE_PAGE_FIELDS if key in value})
    if binary_metadata and isinstance(projected, dict):
        projected.update({key: value[key] for key in BINARY_ARTIFACT_METADATA_FIELDS if key in value})
    if (tool == "local_ai_repo" and arguments.get("action") == "git_status"
            and arguments.get("file_offset") is not None and isinstance(value, dict)
            and value.get("success") is True and isinstance(projected, dict)):
        from .git_status_page import PAGE_FIELDS
        projected.update({key: value[key] for key in PAGE_FIELDS if key in value})
    if file_page and isinstance(projected, dict):
        projected.update({key: value[key] for key in FILE_PAGE_FIELDS if key in value})
    if workspace_page and isinstance(projected, dict):
        projected.update({key: value[key] for key in WORKSPACE_PAGE_FIELDS if key in value})
    if structural_page and isinstance(projected, dict):
        projected.update({key: services_module.copy.deepcopy(value[key])
                          for key in STRUCTURAL_PAGE_FIELDS if key in value})
    if api_spec_page and isinstance(projected, dict):
        projected.update({key: services_module.copy.deepcopy(value[key])
                          for key in (*API_SPEC_PAGE_FIELDS, "paths") if key in value})
    return projected

def _instrumented_tool(services_module: Any = None):
    if services_module is None:
        services_module = _get_services_module()
    def decorator(fn: Any) -> Any:
        signature = inspect.signature(fn)

        @functools.wraps(fn)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            handoff_added = False
            try:
                bound = signature.bind_partial(*args, **kwargs)
                # Do not apply Python defaults: omitted optional arguments are not
                # emitted by the model and therefore must not inflate tool-call cost.
                arguments = dict(bound.arguments)
            except Exception:
                arguments = dict(kwargs)

            def reject(payload: dict[str, Any]) -> Any:
                # The dispatcher was never entered. Record one aggregate attempt
                # without changing the caller's response or forwarding arguments.
                payload = {**payload, "operation_not_started": True, "outcome_unknown": False}
                output = services_module._agent_output(payload, fn.__name__, arguments)
                _record_or_defer_adoption(
                    services_module, fn.__name__, arguments, {"operation_not_started": True, "error": payload.get("error")},
                    (time.monotonic() - started) * 1000, event_id=uuid.uuid4().hex,
                )
                return output

            budget_rejection = services_module._explicit_budget_rejection(arguments, fn.__name__)
            if budget_rejection is not None:
                return reject(budget_rejection)
            # Universal MCP-level Token Economy hard guard for all connected agents
            if fn.__name__ == "local_ai_repo":
                act = arguments.get("action")
                if act == "search" and ("limit" not in arguments or arguments.get("limit") is None):
                    arguments["limit"] = 24
            try:
                mode_state_dir = services_module.configured_state_dir(services_module.CFG, create=False)
                mode_snapshot = services_module.load_operational_mode(mode_state_dir)
            except Exception:
                mode_snapshot = services_module.OperationalModeSnapshot(
                    "maintenance", 0, None, degraded=True,
                    error="operational mode state is unavailable",
                )
            action_name, requires_heavy_work = services_module._classify_mcp_operation(fn.__name__, arguments)
            mode_rejection = services_module.operational_mode_gate_error(
                mode_snapshot,
                action_name,
                requires_heavy_work=requires_heavy_work,
            )
            operator_status = fn.__name__ == "local_ai_status" and not requires_heavy_work
            reservation_control = (fn.__name__ == "local_ai_coord" and arguments.get("action") in {
                "gpu_reservation_status", "gpu_reservation_release", "gpu_reservation_release_authorized", "gpu_capacity_lease_release", "gpu_scheduler_capacity_lease_release",
            })
            if mode_rejection is not None and not operator_status and not reservation_control:
                return reject(mode_rejection)
            diagnostics = services_module.detailed_diagnostics_enabled(services_module.CFG)
            if not diagnostics and services_module.diagnostic_mcp_operation(fn.__name__, arguments):
                return reject(services_module.diagnostics_disabled_response())
            if fn.__name__ == "local_ai_task" and arguments.get("action") == "benchmark":
                # MCP adapters materialize Python signature defaults before
                # invoking this wrapper. Validate the original caller object so
                # omitted defaults do not become false unsupported controls.
                raw_call = getattr(services_module, "_CURRENT_MCP_CALL_ARGUMENTS", None)
                raw_value = raw_call.get() if raw_call is not None else None
                benchmark_arguments = (
                    dict(raw_value[1])
                    if isinstance(raw_value, tuple) and len(raw_value) == 2
                    and raw_value[0] == fn.__name__ and isinstance(raw_value[1], dict)
                    else dict(arguments)
                )
                validation_error = services_module.validate_operation_arguments(
                    "local_ai_task", "benchmark", benchmark_arguments, features=services_module.FEATURES,
                )
                if "execution_budget" in benchmark_arguments:
                    validation_error = "execution_budget is not valid for action='benchmark'"
                if validation_error is not None:
                    return reject(services_module.contract_error(
                        f"{validation_error}; benchmark runs the configured model suite with a fixed "
                        "prompt and does not accept per-input model, prompt, or deadline options",
                        status_code=400,
                    ))
            extra = arguments.get("extra_fields") or kwargs.get("extra_fields")
            token = services_module._CURRENT_EXTRA_FIELDS.set(extra) if extra is not None else None
            response_profile = arguments.get("response_profile", "")
            if not response_profile:
                if fn.__name__ == "local_ai_status":
                    response_profile = "compact"
                elif fn.__name__ == "local_ai_repo" and arguments.get("action") in {"context", "search", "code_index"}:
                    response_profile = "compact"
                elif fn.__name__ == "local_ai_coord" and arguments.get("action") in {
                    "task_list", "task_checkpoint", "task_update", "task_get", "plan_board_view", "memory_find", "leases"
                }:
                    response_profile = "compact"
                elif fn.__name__ == "local_ai_artifact" and arguments.get("action") in {"list", "slice"}:
                    response_profile = "compact"
            response_token = services_module._CURRENT_RESPONSE_OPTIONS.set({
                "action": arguments.get("action", ""),
                "max_response_tokens": arguments.get("max_response_tokens", 0),
                "response_profile": response_profile,
                "reuse_key": arguments.get("reuse_key", ""),
                "tool": fn.__name__,
                "arguments": arguments,
            })
            operational_token = services_module._CURRENT_OPERATIONAL_CONTEXT.set(
                (action_name, requires_heavy_work)
            )
            _, activity_label = mcp_accounting_labels(fn.__name__, arguments.get("action"))
            metadata_token = services_module.set_metadata(
                task_id=arguments.get("task_id", ""),
                parent_task=arguments.get("parent_task_id", ""),
                phase=arguments.get("phase", ""),
                activity=f"{fn.__name__}:{activity_label}",
                revision=arguments.get("repository_revision") or arguments.get("repo_revision", ""),
                context_digest=services_module.context_digest(arguments.get("context", "")) if arguments.get("context") else "",
                fanout_count=len(arguments.get("tasks") or []) if isinstance(arguments.get("tasks"), list) else 0,
            )
            metadata = {}
            call_event_id = uuid.uuid4().hex
            attempts: list[tuple[str, int]] = []
            attempt_token = CURRENT_REQUEST_ATTEMPTS.set(attempts)

            def transport_counts() -> dict[str, int]:
                # Client-local ordinals count actual attempts, including failed ones.
                # Retry counts do not persist IDs or infer attempts from result status.
                return {"attempts": len(attempts), "retries": sum(n > 1 for _, n in attempts)}

            try:
                result = fn(*args, **kwargs)
            except ClientRootResolutionError as exc:
                # Explicit scope failures are terminal user errors, not an
                # unexpected SDK/dispatcher exception. A helper may run after
                # a successful read; do not globally claim nothing started.
                result = {**services_module.contract_error(str(exc), status_code=400),
                          "error_code": "invalid_root", "terminal": True, "retryable": False}
            except Exception as exc:
                duration_ms = (time.monotonic() - started) * 1000
                _record_or_defer_adoption(services_module, fn.__name__, arguments, exc, duration_ms, failed=True, event_id=call_event_id, **transport_counts())
                pending = services_module._PENDING_MCP_ACCOUNTING.get()
                if pending is None:
                    services_module._record_tool_accounting(tool_name=fn.__name__, arguments=arguments, response={"success": False},
                                            measured={"transport_retry_count": transport_counts()["retries"]}, metadata={}, event_id=call_event_id,
                                            duration_ms=duration_ms, call_success=False,
                                            record_agent_diagnostics=diagnostics)
                else:
                    pending.append({"tool_name": fn.__name__, "arguments": arguments,
                                    "response": {"success": False}, "measured": {"transport_retry_count": transport_counts()["retries"]}, "metadata": {},
                                    "event_id": call_event_id, "duration_ms": duration_ms, "call_success": False,
                                    "record_agent_diagnostics": diagnostics})
                raise
            finally:
                CURRENT_REQUEST_ATTEMPTS.reset(attempt_token)
                metadata = services_module.efficiency_metadata()
                services_module.reset_metadata(metadata_token)
                if token is not None:
                    services_module._CURRENT_EXTRA_FIELDS.reset(token)
                services_module._CURRENT_RESPONSE_OPTIONS.reset(response_token)
                services_module._CURRENT_OPERATIONAL_CONTEXT.reset(operational_token)
            clean, measured = services_module.pop_accounting(result)
            measured["transport_retry_count"] = transport_counts()["retries"]
            proactive_hint = None
            if (fn.__name__ == "local_ai_repo"
                    and arguments.get("action") in {"affected_tests", "test_matrix"}
                    and ("routing" in (arguments.get("extra_fields") or ())
                         or arguments.get("response_profile") == "debug")):
                proactive_hint = services_module.targeted_semantic_handoff(
                    fn.__name__, str(arguments.get("action") or "").lower(), clean,
                    services_module.FEATURES.tasks,
                )
            if proactive_hint is not None and isinstance(clean, dict) and "local_handoff" not in clean:
                candidate = {**clean, "local_handoff": proactive_hint}
                requested_tokens = int(arguments.get("max_response_tokens") or 0)
                if requested_tokens <= 0 or services_module.json_tokens(candidate) <= requested_tokens:
                    clean = candidate
                    handoff_added = True
            if (isinstance(clean, dict) and clean.get("success") is True
                    and ("routing" in (arguments.get("extra_fields") or ())
                         or arguments.get("response_profile") == "debug")):
                hint = proactive_hint or services_module.semantic_handoff_hint(
                    fn.__name__,
                    str(arguments.get("action") or "").lower(),
                    services_module.FEATURES.tasks,
                    services_module.FEATURES.status,
                )
                if hint is not None:
                    candidate = dict(clean)
                    routing = candidate.get("routing")
                    routing_added = False
                    if routing is None:
                        candidate["routing"] = {"semantic_handoff": hint}
                        routing_added = True
                    elif isinstance(routing, dict) and "semantic_handoff" not in routing:
                        candidate["routing"] = {**routing, "semantic_handoff": hint}
                        routing_added = True
                    elif not isinstance(routing, dict):
                        candidate["routing"] = {"value": routing, "semantic_handoff": hint}
                        routing_added = True
                    requested_tokens = int(arguments.get("max_response_tokens") or 0)
                    if routing_added and (requested_tokens <= 0 or services_module.json_tokens(candidate) <= requested_tokens):
                        clean = candidate
                        handoff_added = True
            identity_source = clean
            clean = services_module._agent_output(
                clean, fn.__name__, arguments, retain_internal_metadata=True,
            )
            if isinstance(identity_source, dict) and isinstance(clean, dict):
                services_module._restore_checkpoint_projection_fields(identity_source, clean)
                if ((fn.__name__ == "local_ai_task" or
                     (fn.__name__ == "local_ai_rag" and arguments.get("action") == "index"))
                        and isinstance(identity_source.get("job_id"), str)
                        and identity_source["job_id"]):
                    for field in ("job_id", "state", "trace_id", "outcome_unknown", "operation_not_started",
                                  "in_progress", "retryable", "terminal", "error_code", "durability", "coalesced"):
                        if field in identity_source and isinstance(identity_source[field], (str, bool)):
                            clean[field] = identity_source[field]
                if (fn.__name__ == "local_ai_repo" and arguments.get("action") == "search"
                        and isinstance(identity_source.get("search_revision"), str)):
                    for field in ("search_revision", "next_offset", "continuation_unavailable"):
                        if field in identity_source:
                            clean[field] = identity_source[field]
                if fn.__name__ == "local_ai_repo" and arguments.get("action") == "git_diff":
                    digest = identity_source.get("diff_sha256")
                    if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                        clean["diff_sha256"] = digest
                if (fn.__name__ == "local_ai_coord" and arguments.get("action") == "plan_update"
                        and identity_source.get("success") is True
                        and isinstance(identity_source.get("mutation_applied"), bool)
                        and isinstance(identity_source.get("plan_id"), str)
                        and isinstance(identity_source.get("file_revision"), str)):
                    for field in ("plan_id", "file_revision", "mutation_applied", "no_op"):
                        if field in identity_source:
                            clean[field] = identity_source[field]
                for field in ("request_id", "context_id", "evidence_id", "artifact_id"):
                    if isinstance(identity_source.get(field), str):
                        clean.setdefault(field, identity_source[field])
            if (
                isinstance(clean, dict)
                and clean.get("unsupported") is True
                and clean.get("blocked") is not True
                and clean.get("status_code") not in {401, 403}
            ):
                clean = dict(clean)
                clean.setdefault("terminal", True)
                clean.setdefault("retryable", False)
            selector = "detail" if fn.__name__ == "local_ai_status" else "action"
            parameter = signature.parameters.get(selector)
            contract_action = arguments.get(selector, parameter.default if parameter is not None else "")
            output_error = services_module.validate_operation_output(fn.__name__, str(contract_action), clean)
            if output_error is not None:
                compacted_result = clean
                clean = operation_output_contract_failure(fn.__name__, str(contract_action), output_error)
                for source in (identity_source, compacted_result):
                    if not isinstance(source, dict):
                        continue
                    for field in ("request_id", "context_id", "evidence_id", "artifact_id", "root", "task_id"):
                        value = source.get(field)
                        max_length = 160 if field == "request_id" else 4096
                        if (field not in clean and isinstance(value, str) and len(value) <= max_length
                                and not any(ord(char) < 32 or ord(char) == 127 for char in value)
                                and (field != "request_id" or value)):
                            clean[field] = value
                    for field in ("evidence_ids", "artifact_ids"):
                        value = source.get(field)
                        if (field not in clean and isinstance(value, list) and len(value) <= 64
                                and all(isinstance(item, str) and 0 < len(item) <= 200
                                        and not any(ord(char) < 32 or ord(char) == 127 for char in item)
                                        for item in value)):
                            clean[field] = value
            duration_ms = (services_module.time.monotonic() - started) * 1000
            outcome = _operation_outcome(clean)
            call_success = (None if outcome in {"in_progress", "outcome_unknown"}
                            else outcome in {"used", "fallback_used"})
            _record_or_defer_adoption(services_module, fn.__name__, arguments, clean, duration_ms, recommended=handoff_added, event_id=call_event_id, **transport_counts())
            # Start-of-call detail is only eligibility. Recheck a real
            # request ID when accounting is finalized and check legacy logging
            # after its writer lock, rather than re-reading full config here.
            include_request_id = diagnostics
            pending = services_module._PENDING_MCP_ACCOUNTING.get()
            if pending is None:
                services_module._record_tool_accounting(
                    tool_name=fn.__name__, arguments=arguments, response=clean,
                    measured=measured, metadata=metadata,
                    event_id=call_event_id, duration_ms=duration_ms, call_success=call_success,
                    include_request_id=include_request_id, record_agent_diagnostics=include_request_id,
                    attribution_request_id=_mcp_http_request_id(
                        fn.__name__, str(arguments.get("action") or "default").lower(), clean,
                        diagnostics_enabled=include_request_id, attempts=attempts,
                    ),
                    result_id_value=clean["result_id"] if isinstance(clean, dict) and "result_id" in clean else "",
                )
            else:
                pending.append({
                    "tool_name": fn.__name__, "arguments": arguments, "response": clean,
                    "measured": measured, "metadata": metadata,
                    "event_id": call_event_id, "duration_ms": duration_ms, "call_success": call_success,
                    "include_request_id": include_request_id, "record_agent_diagnostics": include_request_id,
                    "attribution_request_id": _mcp_http_request_id(
                        fn.__name__, str(arguments.get("action") or "default").lower(), clean,
                        diagnostics_enabled=include_request_id, attempts=attempts,
                    ),
                })
            return clean

        return wrapped
    return decorator
