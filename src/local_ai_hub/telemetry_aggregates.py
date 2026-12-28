from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time
from typing import Any, Iterable

from .telemetry import (
    _REPORT_CACHE_LIMIT,
    _DECISION_DETAIL_LIMIT,
    _MAX_QUERY_WINDOW_DAYS,
    _REPORT_GROUP_LIMIT,
    _SUMMARY_CACHE_LIMIT,
    _bound_telemetry_report,
    _decode_error_page_cursor,
    _encode_error_page_cursor,
    _laya_decision_report,
    _percentile,
    _tail_latency,
)
from . import telemetry as services_module
from .telemetry_cache import minimal_cache_metrics
from .telemetry_attempts import (
    inference_attempt_count_status, inference_attempt_error_type, inference_attempt_status,
)

class TelemetryAggregateMixin:
    def telemetry_report(self, days: int = 30, ttl_seconds: float = 5.0, *, scope: str = "window") -> dict[str, Any]:
        """Cached persistent report used by desktop and operator views.

        Most status reads are RAM-only; at most one thread refreshes the SQLite
        aggregate every few seconds. This keeps counters stable across hub restarts.
        """
        bounded_days = max(1, min(int(days), _MAX_QUERY_WINDOW_DAYS))
        _, scope = self._scope_cutoff(bounded_days, scope)
        key = (bounded_days, scope)
        now = time.monotonic()
        with self._report_lock:
            cached = self._report_cache.get(key)
            cached_at = self._report_cache_at.get(key, 0.0)
            if cached and now - cached_at < max(1.0, float(ttl_seconds)):
                return self._refresh_telemetry_report_writer(deepcopy(cached))
            try:
                report = self.report(bounded_days, recent_errors=12, scope=scope, _flush=False)
                if not self.enabled or getattr(self, "mode", "full") == "minimal":
                    report["recent_http"], report["recent_http_status"] = [], "unavailable"
                else:
                    try:
                        report["recent_http"] = self.recent_http(50, _flush=False, scope=scope, days=bounded_days)
                        report["recent_http_status"] = "available"
                    except sqlite3.Error:
                        report["recent_http"], report["recent_http_status"] = [], "unavailable"
                report["summary"] = {**report.get("summary", {}), "data_available": self.enabled, "stale": False}
                if getattr(self, "storage_unavailable", False):
                    report["summary"].update(degraded=True, reason="telemetry_storage_unavailable")
            except Exception:
                report = dict(cached) if cached else {"summary": {"enabled": self.enabled}}
                report["recent_http_status"] = (
                    "stale" if cached and cached.get("recent_http_status") in {"available", "stale"} else "unavailable"
                )
                report["summary"] = {
                    **report.get("summary", {}), "data_available": False,
                    "stale": bool(cached), "degraded": True,
                }
                if cached:
                    report = self._refresh_telemetry_report_writer(report)
            self._report_cache[key] = deepcopy(report)
            self._report_cache_at[key] = now
            while len(self._report_cache) > _REPORT_CACHE_LIMIT:
                oldest_key = min(self._report_cache_at, key=self._report_cache_at.get)
                self._report_cache.pop(oldest_key, None)
                self._report_cache_at.pop(oldest_key, None)
            return dict(report)

    def cached_event_report(self, days: int = 30, ttl_seconds: float = 5.0, *, scope: str = "window") -> dict[str, Any]:
        """Return the same bounded cached event report as the telemetry view."""
        return self.telemetry_report(days, ttl_seconds, scope=scope)

    def active_request_page(self, *, offset: int = 0, limit: int = 24) -> dict[str, Any] | None:
        if type(offset) is not int or type(limit) is not int or not 0 <= offset <= 1_000_000 or not 1 <= limit <= 24:
            raise ValueError("Invalid active request page")
        if not self.enabled or getattr(self, "mode", "full") == "minimal":
            return None
        with self._live_lock:
            active = list(self._active_requests.items())
        active.sort(key=lambda item: (float(item[1].get("created_at", 0) or 0), item[0]))
        now = time.time()
        rows = [
            {
                "request_id": request_id,
                "request_id_exact": event.get("request_id_exact") is True,
                "agent": str(event.get("agent") or "")[:40],
                "action": str(event.get("action") or "")[:100],
                "age_ms": max(0, int((now - float(event.get("created_at", now) or now)) * 1000)),
            }
            for request_id, event in active[offset:offset + limit]
        ]
        return {
            "active_requests": rows,
            "active_request_count": len(active),
            "active_requests_offset": offset,
            "active_requests_limit": limit,
            "active_requests_has_more": offset + len(rows) < len(active),
        }

    def realtime_summary(self, *, scope: str = "process", light: bool = False) -> dict[str, Any]:
        if getattr(self, "storage_unavailable", False):
            return {"enabled": False, "mode": "unavailable", "data_available": False,
                    "reason": "telemetry_storage_unavailable"}
        if not self.enabled:
            return {"enabled": False}
        if getattr(self, "mode", "full") == "minimal":
            with self._stats_lock:
                return {
                    "enabled": True,
                    "mode": "minimal",
                    "events": self._minimal_stats["inference_events"],
                    "requests_total": self._minimal_stats["requests_total"],
                    "inference_attempts_observed": self._minimal_stats["inference_attempts_observed"],
                    "inference_attempts_status": inference_attempt_count_status(
                        self._minimal_stats["inference_events"], self._minimal_stats["confirmed_no_dispatch_events"],
                        self._minimal_stats["inference_attempts_observed"],
                    ),
                    "auxiliary_by_model": [],
                    "auxiliary_attempts_status": "unavailable",
                    "cache_or_coalesced_events": self._minimal_stats["cache_or_coalesced_events"],
                    **minimal_cache_metrics(self._minimal_stats),
                    "confirmed_no_dispatch_events": self._minimal_stats["confirmed_no_dispatch_events"],
                    "errors_total": self._minimal_stats["errors_total"],
                    "uptime_seconds": round(time.time() - self._minimal_stats["start_time"], 2),
                }
        with self._live_lock:
            window_events = len(self._live_events)
            inference_count = self._live_inference_count
            active = list(self._active_requests.items())
        now_wall = time.time()
        active_requests = []
        for request_id, event in active:
            active_requests.append({
                # The desktop uses this identity for an exact trace lookup. A
                # display prefix cannot distinguish concurrent related requests.
                "request_id": request_id, "request_id_exact": event.get("request_id_exact") is True,
                "agent": str(event.get("agent") or "")[:40],
                "action": str(event.get("action") or "")[:100],
                "age_ms": max(0, int((now_wall - float(event.get("created_at", now_wall) or now_wall)) * 1000)),
            })
        active_requests.sort(key=lambda item: int(item.get("age_ms", 0)), reverse=True)
        active_request_count = len(active_requests)
        active_requests = active_requests[:24]

        if light:
            # Polling status must never start or wait for a historical SQLite scan.
            _, scope = self._scope_cutoff(30, scope)
            report = {"summary": {"data_available": False, "reason": "historical_summary_not_loaded"}}
            if self._report_lock.acquire(blocking=False):
                try:
                    cached = self._report_cache.get((30, scope))
                    if cached:
                        report = dict(cached)
                        cached_summary = cached.get("summary", {})
                        stale = (time.monotonic() - self._report_cache_at.get((30, scope), 0.0) >= 5.0
                                 or bool(cached_summary.get("stale") or cached_summary.get("summary_cache_stale")))
                        report["summary"] = {
                            **cached_summary,
                            "stale": stale,
                            "summary_cache_stale": stale or bool(cached.get("summary", {}).get("summary_cache_stale")),
                        }
                        if stale and report.get("recent_http_status") == "available":
                            report["recent_http_status"] = "stale"
                finally:
                    self._report_lock.release()
        else:
            report = self.cached_event_report(30, scope=scope) if self.enabled else {"summary": {}}
        history = report.get("summary", {}) if isinstance(report, dict) else {}
        auxiliary_attempts_status = report.get("auxiliary_attempts_status", "unknown") if isinstance(report, dict) else "unknown"
        history_available = bool(
            history.get("data_available", self.enabled and "net_cloud_token_delta_est" in history)
        )
        if not history_available:
            auxiliary_attempts_status = "unavailable"
        result = {
            "enabled": self.enabled,
            "data_available": bool(history.get("data_available", self.enabled and "net_cloud_token_delta_est" in history)),
            "reason": history.get("reason"),
            "stale": bool(history.get("stale", False)),
            "writer": history.get("writer", {}),
            "summary_cache_stale": bool(history.get("summary_cache_stale", False)),
            "scope": str(history.get("scope", scope) or scope),
            "window_days": history.get("window_days"),
            "process_started_at": history.get("process_started_at") if scope == "process" else None,
            "window_events": window_events, "live_inference_events": inference_count,
            "inference_events": int(history.get("events", inference_count) or 0),
            "cache_hits": int(history.get("cache_hits", 0) or 0),
            "cache_observed_events": int(history.get("cache_observed_events", 0) or 0),
            "cache_hit_rate": history.get("cache_hit_rate"),
            "generation_cache_hits": int(history.get("generation_cache_hits", history.get("cache_hits", 0)) or 0),
            "generation_cache_hit_rate": history.get("generation_cache_hit_rate", history.get("cache_hit_rate")),
            "preprocessed_query_hits": int(history.get("preprocessed_query_hits", 0) or 0),
            "preprocessed_query_events": int(history.get("preprocessed_query_events", 0) or 0),
            "preprocessed_query_hit_rate": (
                float(history["preprocessed_query_hit_rate"])
                if history.get("preprocessed_query_hit_rate") is not None else None
            ),
            "sessions": [] if light else history.get("sessions", []),
            "cache_domains": history.get("cache_domains", {}),
            "cache_reuse_breakdown": history.get("cache_reuse_breakdown", {}),
            "http_outcomes": history.get("http_outcomes", {}),
            "net_cloud_token_delta_est": int(history.get("net_cloud_token_delta_est", 0) or 0),
            "cloud_token_overhead_est": int(history.get("cloud_token_overhead_est", 0) or 0),
            "gross_cloud_tokens_avoided_est": int(history.get("gross_cloud_tokens_avoided_est", 0) or 0),
            "gross_input_cloud_tokens_avoided_est": int(history.get("gross_input_cloud_tokens_avoided_est", 0) or 0),
            "gross_output_cloud_tokens_avoided_est": int(history.get("gross_output_cloud_tokens_avoided_est", 0) or 0),
            "agent_protocol_tokens_est": int(history.get("agent_protocol_tokens_est", 0) or 0),
            "agent_tool_request_tokens_est": int(history.get("agent_tool_request_tokens_est", 0) or 0),
            "agent_tool_response_tokens_est": int(history.get("agent_tool_response_tokens_est", 0) or 0),
            "tool_schema_tokens_exposure_est": int(history.get("tool_schema_tokens_exposure_est", 0) or 0),
            "net_after_schema_token_delta_est": int(history.get("net_after_schema_token_delta_est", 0) or 0),
            "schema_adjusted_overhead_est": int(history.get("schema_adjusted_overhead_est", 0) or 0),
            "local_compute_tokens_avoided_est": int(history.get("local_compute_tokens_avoided_est", 0) or 0),
            "token_savings_breakdown": history.get("token_savings_breakdown", {}),
            "tool_accounting_events": int(history.get("tool_accounting_events", 0) or 0),
            "accounting_boundary_incomplete": bool(history.get("accounting_boundary_incomplete", False)),
            "token_accounting_storage": history.get("token_accounting_storage", "retained_process_events"),
            "estimated_savings_usd": history.get("estimated_savings_usd"),
            "estimated_input_savings_usd": history.get("estimated_input_savings_usd"),
            "estimated_output_savings_usd": history.get("estimated_output_savings_usd"),
            "estimated_savings_pricing_mode": str(history.get("estimated_savings_pricing_mode", "unknown")),
            "cloud_input_token_cost_usd_per_million": history.get("cloud_input_token_cost_usd_per_million"),
            "cloud_output_token_cost_usd_per_million": history.get("cloud_output_token_cost_usd_per_million"),
            "cloud_cache_read_token_cost_usd_per_million": history.get("cloud_cache_read_token_cost_usd_per_million"),
            "cloud_cache_write_token_cost_usd_per_million": history.get("cloud_cache_write_token_cost_usd_per_million"),
            "active_pricing_profile": str(history.get("active_pricing_profile", self.pricing_profile)),
            "pricing_profiles": history.get("pricing_profiles", services_module.CLOUD_PRICING_PROFILES),

            "call_categories": history.get("call_categories", {}),
            "fallback_count": int(history.get("fallback_count", 0) or 0),
            "degraded_count": int(history.get("degraded_count", 0) or 0),
            "retry_count": history.get("retry_count"),
            "retry_count_observed_events": history.get("retry_count_observed_events"),
            "retry_count_unknown_events": history.get("retry_count_unknown_events"),
            "failures": int(history.get("failures", 0) or 0),
            "failure_rate": history.get("failure_rate"),
            "p50_duration_ms": history.get("p50_duration_ms"),
            "p95_duration_ms": history.get("p95_duration_ms"),
            "p99_duration_ms": history.get("p99_duration_ms"),
            "aggregate_duration_scope": str(history.get("aggregate_duration_scope", "") or ""),
            "cohorts": history.get("cohorts", {}),
            "avg_queue_wait_ms": history.get("avg_queue_wait_ms"),
            "avg_measured_queue_wait_ms": history.get("avg_measured_queue_wait_ms"),
            # A cache-layer label does not identify a dispatched provider.
            "ollama_inference_calls": None,
            "ollama_calls_avoided_est": None,
            "cache_layers": report.get("cache_layers", []) if isinstance(report, dict) else [],
            "http_tail_latency": report.get("http_tail_latency", {}) if isinstance(report, dict) else {},
            "http": history.get("http", {}),
            "tool_adoption": history.get("tool_adoption", {}),
            "by_model": report.get("by_model", []) if isinstance(report, dict) else [],
            "by_model_page": report.get("by_model_page", {}) if isinstance(report, dict) else {},
            "auxiliary_by_model": report.get("auxiliary_by_model", []) if isinstance(report, dict) else [],
            "auxiliary_attempts_status": auxiliary_attempts_status,
            "auxiliary_by_model_page": report.get("auxiliary_by_model_page", {}) if isinstance(report, dict) else {},
            "by_agent": report.get("by_agent", []) if isinstance(report, dict) else [],
            "provider_token_usage": report.get("provider_token_usage", []) if isinstance(report, dict) else [],
            "agent_slo": report.get("agent_slo", {}) if isinstance(report, dict) else {},
            "evaluation": report.get("evaluation", {}) if isinstance(report, dict) else {},
            "execution_routes": report.get("execution_routes", []) if isinstance(report, dict) else [],
            "recent_errors": report.get("error_fingerprints", []) if isinstance(report, dict) else [],
            "runtime_work_snapshots": report.get("runtime_work_snapshots", []) if isinstance(report, dict) else [],
            "laya_decisions": report.get("laya_decisions", {}) if isinstance(report, dict) else {},
            "laya_capture_stages": report.get("laya_capture_stages", []) if isinstance(report, dict) else [],
            "laya_capture_reasons": report.get("laya_capture_reasons", []) if isinstance(report, dict) else [],
            "hotspots": report.get("hotspots", []) if isinstance(report, dict) else [],
            "active_request_count": active_request_count, "active_requests": active_requests,
            "live_cursor": self._live_seq,
            "recent_http": report.get("recent_http", []) if isinstance(report, dict) else [],
            "recent_http_status": report.get("recent_http_status", "unavailable") if isinstance(report, dict) else "unavailable",
            "window": history.get("window", {"scope": scope}),
            "counts": history.get("counts", {}),
            "routes": [] if light else history.get("routes", []),
            "cache": [] if light else history.get("cache", []),
            "bypass": [] if light else history.get("bypass", []),
            "errors": history.get("errors", {}),
            "queue": history.get("queue", {}),
            "detail": {} if light else history.get("detail", {}),
            "decision_grade": {} if light else history.get("decision_grade", {}),
        }
        # A partial or unloaded historical snapshot cannot establish a zero.
        # Live counters above remain independently observable.
        aliases = {
            "inference_events": ("events",),
            "generation_cache_hits": ("generation_cache_hits", "cache_hits"),
            "generation_cache_hit_rate": ("generation_cache_hit_rate", "cache_hit_rate"),
        }
        for key in (
            "inference_events", "cache_hits", "cache_hit_rate", "generation_cache_hits",
            "generation_cache_hit_rate", "preprocessed_query_hits", "preprocessed_query_events",
            "preprocessed_query_hit_rate", "net_cloud_token_delta_est",
            "cloud_token_overhead_est",
            "gross_cloud_tokens_avoided_est", "gross_input_cloud_tokens_avoided_est",
            "gross_output_cloud_tokens_avoided_est", "agent_protocol_tokens_est",
            "agent_tool_request_tokens_est", "agent_tool_response_tokens_est",
            "tool_schema_tokens_exposure_est", "net_after_schema_token_delta_est",
            "schema_adjusted_overhead_est", "fallback_count", "degraded_count", "retry_count",
            "failures", "failure_rate", "p50_duration_ms", "p95_duration_ms", "p99_duration_ms",
            "avg_queue_wait_ms", "ollama_inference_calls", "ollama_calls_avoided_est",
        ):
            source = next((name for name in aliases.get(key, (key,)) if name in history), None)
            if source is None or history[source] is None:
                result[key] = None
        return result

    def _cutoff(self, days: int) -> float:
        bounded_days = max(1, min(int(days), _MAX_QUERY_WINDOW_DAYS))
        return time.time() - bounded_days * 86400

    def _scope_cutoff(self, days: int, scope: str) -> tuple[float, str]:
        normalized = str(scope or "window").strip().lower()
        if normalized not in {"window", "process"}:
            raise ValueError("scope must be 'window' or 'process'")
        cutoff = self._cutoff(days)
        if normalized == "process":
            # A process cohort is a deployment boundary, not a rolling window.
            # It must include the full current process even for long-lived hubs.
            cutoff = float(self.process_started_at)
        return cutoff, normalized

    @staticmethod
    def _event_cohort(event_type: str, error_type: str) -> str:
        if event_type == "inference":
            return "inference"
        if event_type == "http" and error_type == "policy_block":
            return "policy_rejection"
        if event_type == "http":
            return "agent_http"
        return "internal"

    @classmethod
    def _cohort_summary(cls, rows: Iterable[tuple[Any, ...]]) -> dict[str, dict[str, Any]]:
        cohorts: dict[str, dict[str, Any]] = {
            name: {
                "events": 0,
                "failures": 0,
                "outcomes_observed": 0,
                "outcomes_unknown": 0,
                "retry_count": 0,
                "retry_count_observed_events": 0,
                "fallback_count": 0,
                "degraded_count": 0,
                "durations": [],
            }
            for name in ("agent_http", "inference", "policy_rejection", "internal")
        }
        for row in rows:
            cohort = cohorts[cls._event_cohort(str(row[0]), str(row[1]))]
            cohort["events"] += 1
            if row[7] == 1:
                cohort["outcomes_observed"] += 1
                cohort["failures"] += int(not int(row[3]))
            else:
                cohort["outcomes_unknown"] += 1
            if row[8] == 1:
                cohort["retry_count_observed_events"] += 1
                cohort["retry_count"] += int(row[4])
            cohort["fallback_count"] += int(row[5])
            cohort["degraded_count"] += int(row[6])
            if row[2] is not None:
                cohort["durations"].append(float(row[2]))
        result: dict[str, dict[str, Any]] = {}
        for name, values in cohorts.items():
            events = int(values["events"])
            durations = values["durations"]
            result[name] = {
                "events": events,
                "failures": int(values["failures"]),
                "outcomes_observed": int(values["outcomes_observed"]),
                "outcomes_unknown": int(values["outcomes_unknown"]),
                "failure_rate": (
                    round(values["failures"] / values["outcomes_observed"], 4)
                    if values["outcomes_observed"] else None
                ),
                "p50_duration_ms": _percentile(durations, 0.50) if durations else None,
                "p95_duration_ms": _percentile(durations, 0.95) if durations else None,
                "p99_duration_ms": _percentile(durations, 0.99) if durations else None,
                "duration_observed_events": len(durations),
                "duration_unknown_events": events - len(durations),
                "retry_count": int(values["retry_count"]) if values["retry_count_observed_events"] else None,
                "retry_count_observed_events": int(values["retry_count_observed_events"]),
                "retry_count_unknown_events": events - int(values["retry_count_observed_events"]),
                "fallback_count": int(values["fallback_count"]),
                "degraded_count": int(values["degraded_count"]),
            }
        return result

    def _decision_grade(self, con: sqlite3.Connection, cutoff: float) -> dict[str, Any]:
        """Return bounded, metadata-only aggregates for operational decisions."""
        limit = _DECISION_DETAIL_LIMIT
        route_rows = con.execute(
            """SELECT route,COUNT(*),COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN success_measured=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN success_measured=0 THEN 1 ELSE 0 END),0),
                      COUNT(CASE WHEN duration_measured=1 THEN 1 END),
                      COUNT(CASE WHEN duration_measured=0 THEN 1 END),
                      AVG(CASE WHEN duration_measured=1 THEN duration_ms END)
               FROM events WHERE created_at>=? AND route<>''
               GROUP BY route ORDER BY COUNT(*) DESC,route LIMIT ?""",
            (cutoff, limit + 1),
        ).fetchall()
        cache_rows = con.execute(
            """SELECT CASE WHEN cache_layer='' THEN 'uncategorized' ELSE cache_layer END,
                      COUNT(*),COALESCE(SUM(cache_hit),0),COALESCE(SUM(coalesced),0),
                      COALESCE(SUM(CASE WHEN cache_hit_measured=1 OR cache_hit=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN coalesced_measured=1 OR coalesced=1 THEN 1 ELSE 0 END),0)
               FROM events WHERE created_at>=?
                 AND (cache_layer<>'' OR cache_hit_measured=1 OR coalesced_measured=1
                      OR cache_hit<>0 OR coalesced<>0)
               GROUP BY cache_layer ORDER BY COUNT(*) DESC,cache_layer LIMIT ?""",
            (cutoff, limit + 1),
        ).fetchall()
        bypass_rows = con.execute(
            """SELECT bypass_reason,error_type,COUNT(*) FROM events
               WHERE created_at>=? AND bypass_reason<>''
               GROUP BY bypass_reason,error_type ORDER BY COUNT(*) DESC,bypass_reason,error_type LIMIT ?""",
            (cutoff, limit + 1),
        ).fetchall()
        queue_rows = con.execute(
            "SELECT queue_age_ms FROM events INDEXED BY idx_events_created "
            "WHERE created_at>=? AND event_type IN ('http','inference') AND queue_age_measured=1 "
            "ORDER BY id DESC LIMIT 1001",
            (cutoff,),
        ).fetchall()
        metrics = con.execute(
            """SELECT COUNT(*),
                      COALESCE(SUM(cache_hit),0),
                      COALESCE(SUM(CASE WHEN bypass_reason<>'' THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN terminal=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN retryable=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN terminal>=0 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN retryable>=0 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(receipt_count),0),
                      COALESCE(SUM(CASE WHEN receipt_count>0 THEN 1 ELSE 0 END),0),
                      COALESCE(MAX(receipt_count),0),
                      COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN event_type IN ('http','inference') AND success_measured=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN event_type IN ('http','inference') AND success_measured=0 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN event_type IN ('http','inference') AND queue_age_measured=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN event_type IN ('http','inference') THEN 1 ELSE 0 END),0)
               FROM events WHERE created_at>=?""",
            (cutoff,),
        ).fetchone()
        total = int(metrics[0] or 0)
        cache_hits = int(metrics[1] or 0)
        bypass_total = int(metrics[2] or 0)
        outcome = tuple(int(metrics[index] or 0) for index in range(3, 7))
        receipts = tuple(int(metrics[index] or 0) for index in range(7, 10))
        failures = int(metrics[10] or 0)
        outcomes_observed = int(metrics[11] or 0)
        outcomes_unknown = int(metrics[12] or 0)
        truncated = any(len(rows) > limit for rows in (route_rows, cache_rows, bypass_rows))
        queue_ages = [float(row[0] or 0) for row in queue_rows[:1000]]
        queue_age_observed = int(metrics[13] or 0)
        queue_age_unknown = max(0, int(metrics[14] or 0) - queue_age_observed)
        routes = [
            {"route": str(row[0]), "events": int(row[1]), "failures": int(row[2]),
             "outcomes_observed": int(row[3]), "outcomes_unknown": int(row[4]),
             "duration_observed_events": int(row[5]),
             "duration_unknown_events": int(row[6]),
             "avg_ms": round(float(row[7]), 1) if row[7] is not None else None}
            for row in route_rows[:limit]
        ]
        cache = [
            {
                "layer": str(row[0]), "events": int(row[1]), "hits": int(row[2]),
                "coalesced": int(row[3]),
                "cache_hit_observed_events": int(row[4]),
                "cache_hit_unknown_events": max(0, int(row[1]) - int(row[4])),
                "coalesced_observed_events": int(row[5]),
                "coalesced_unknown_events": max(0, int(row[1]) - int(row[5])),
                "hit_rate": round(int(row[2]) / int(row[4]), 4) if int(row[4]) else None,
            }
            for row in cache_rows[:limit]
        ]
        bypass = [{"reason": str(row[0]), **({"error_type": str(row[1])} if row[1] else {}), "events": int(row[2])} for row in bypass_rows[:limit]]
        return {
            "counts": {
                "events": total, "cache_hits": cache_hits, "bypasses": bypass_total,
                "terminal": int(outcome[0]), "retryable": int(outcome[1]), "receipts": int(receipts[0]),
                "cache_hit_count": cache_hits, "bypass_count": bypass_total,
                "terminal_count": int(outcome[0]), "retryable_count": int(outcome[1]),
                "receipt_count": int(receipts[0]),
                "outcomes_observed": outcomes_observed,
                "outcomes_unknown": outcomes_unknown,
            },
            "routes": routes,
            "cache": cache,
            "bypass": bypass,
            "queue": {
                "events": len(queue_ages),
                "observed_events": queue_age_observed,
                "unknown_events": queue_age_unknown,
                "sampled_events": len(queue_ages),
                "sample_limit": 1000,
                "sample_truncated": queue_age_observed > len(queue_ages),
                "avg_age_ms": round(sum(queue_ages) / len(queue_ages), 1) if queue_ages else None,
                "p95_age_ms": _percentile(queue_ages, 0.95) if queue_ages else None,
                "max_age_ms": round(max(queue_ages), 1) if queue_ages else None,
                "avg_queue_age_ms": round(sum(queue_ages) / len(queue_ages), 1) if queue_ages else None,
                "p95_queue_age_ms": _percentile(queue_ages, 0.95) if queue_ages else None,
                "max_queue_age_ms": round(max(queue_ages), 1) if queue_ages else None,
            },
            "outcomes": {
                "terminal": int(outcome[0]), "retryable": int(outcome[1]),
                "terminal_known": int(outcome[2]), "retryable_known": int(outcome[3]),
            },
            "receipts": {
                "events": int(receipts[1]), "total": int(receipts[0]), "max_per_event": int(receipts[2]),
            },
            "errors": {"failures": failures, "outcomes_observed": outcomes_observed,
                       "outcomes_unknown": outcomes_unknown},
            "_truncated": truncated,
        }

    @staticmethod
    def _detail_status(
        *, truncated: bool, flush_complete: bool, writer: dict[str, Any],
        summary_cache_stale: bool = False,
    ) -> dict[str, Any]:
        incomplete = bool(
            truncated or not flush_complete or writer.get("pending")
            or writer.get("dropped") or writer.get("writer_errors")
            or not writer.get("activity_observed", False)
            or writer.get("accounting_balanced") is False
            or summary_cache_stale
        )
        omitted: list[str] = []
        if truncated:
            omitted.append("decision_grade_lists")
        if not flush_complete or writer.get("pending"):
            omitted.append("pending_events")
        if writer.get("dropped") or writer.get("writer_errors"):
            omitted.append("writer_failures")
        if not writer.get("activity_observed", False):
            omitted.append("writer_activity_unobserved")
        if writer.get("accounting_balanced") is False:
            omitted.append("writer_accounting_unbalanced")
        if summary_cache_stale:
            omitted.append("cached_summary_data")
        return {
            "status": "incomplete" if incomplete else "complete",
            "truncated": bool(truncated),
            "incomplete": incomplete,
            "omitted_sections": omitted,
            "list_limit": _DECISION_DETAIL_LIMIT,
        }

    @staticmethod
    def _inference_totals(con: sqlite3.Connection, cutoff: float) -> tuple[Any, ...]:
        return con.execute(
            """SELECT COUNT(*), COALESCE(SUM(cache_hit),0), COALESCE(SUM(coalesced),0),
                      COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0),
                      COALESCE(SUM(avoided_cloud_tokens),0), AVG(CASE WHEN duration_measured=1 THEN duration_ms END),
                      COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN success_measured=1 THEN 1 ELSE 0 END),0),
                      COALESCE(SUM(CASE WHEN success_measured=0 THEN 1 ELSE 0 END),0),
                      AVG(CASE WHEN load_duration_measured=1 THEN load_duration_ms END),
                      AVG(CASE WHEN queue_wait_measured=1 THEN queue_wait_ms END), COALESCE(SUM(fallback_used),0), COALESCE(SUM(degraded),0),
                      COALESCE(SUM(CASE WHEN retry_count_measured=1 THEN retry_count ELSE 0 END),0),
                      COALESCE(SUM(retry_count_measured),0),
                      COALESCE(SUM(CASE WHEN cache_hit_measured=1 OR cache_hit=1 THEN 1 ELSE 0 END),0),
                      ROUND(AVG(CASE WHEN queue_wait_measured=1 THEN queue_wait_ms END),1),
                      COALESCE(SUM(queue_wait_measured),0),
                      COUNT(*)-COALESCE(SUM(queue_wait_measured),0),
                      COALESCE(SUM(duration_measured),0),
                      COUNT(*)-COALESCE(SUM(duration_measured),0),
                      COALESCE(SUM(load_duration_measured),0),
                      COUNT(*)-COALESCE(SUM(load_duration_measured),0)
               FROM events WHERE created_at>=? AND event_type='inference'""",
            (cutoff,),
        ).fetchone()

    @staticmethod
    def _inference_signals(row: tuple[Any, ...]) -> dict[str, Any]:
        cached = int(row[1])
        cache_observed = int(row[16] or 0)
        cache_rate = round(cached / cache_observed, 4) if cache_observed else None
        return {
            "cache_hits": cached, "cache_observed_events": cache_observed, "cache_hit_rate": cache_rate,
            "generation_cache_hits": cached,
            "generation_cache_hit_rate": cache_rate,
            "failure_rate": round(int(row[7]) / int(row[8]), 4) if int(row[8]) else None,
            "avg_queue_wait_ms": round(float(row[11]), 1) if row[11] is not None else None,
            "fallback_count": int(row[12]),
            "retry_count": int(row[14]) if int(row[15]) else None,
        }

    def summary(self, days: int = 30, *, scope: str = "window", _flush: bool = True, session_limit: int = 10) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False}
        if getattr(self, "mode", "full") == "minimal":
            with self._stats_lock:
                return {
                    "enabled": True,
                    "mode": "minimal",
                    "events": self._minimal_stats["inference_events"],
                    "requests_total": self._minimal_stats["requests_total"],
                    "inference_attempts_observed": self._minimal_stats["inference_attempts_observed"],
                    "inference_attempts_status": inference_attempt_count_status(
                        self._minimal_stats["inference_events"], self._minimal_stats["confirmed_no_dispatch_events"],
                        self._minimal_stats["inference_attempts_observed"],
                    ),
                    "cache_or_coalesced_events": self._minimal_stats["cache_or_coalesced_events"],
                    **minimal_cache_metrics(self._minimal_stats),
                    "confirmed_no_dispatch_events": self._minimal_stats["confirmed_no_dispatch_events"],
                    "errors_total": self._minimal_stats["errors_total"],
                    "input_tokens": self._minimal_stats["input_tokens_total"],
                    "output_tokens": self._minimal_stats["output_tokens_total"],
                    "total_tokens": self._minimal_stats["tokens_total"],
                    "uptime_seconds": round(time.time() - self._minimal_stats["start_time"], 2),
                }
        now = time.monotonic()
        bounded_days = max(1, min(int(days), _MAX_QUERY_WINDOW_DAYS))
        bounded_session_limit = max(1, min(int(session_limit), 20))
        cutoff, scope = self._scope_cutoff(bounded_days, scope)
        # Summary output is independent of diagnostic-detail toggles; process
        # cohorts still need the start boundary in their own cache key.
        key = (bounded_days, scope, int(self.process_started_at) if scope == "process" else None,
               bounded_session_limit)
        with self._summary_cache_lock:
            cached = self._summary_cache.get(key)
        if cached and now - cached["time"] < 3.0:
            return self._refresh_cached_writer_status(
                deepcopy(cached["data"]), cached.get("writer_snapshot", {})
            )
        flush_complete = True
        if _flush:
            flush_complete = self.flush(0.5)
        accounting_boundary_incomplete = False
        with closing(self._connect()) as con:
            row = self._inference_totals(con, cutoff)
            provider_cache_read_tokens, provider_cache_read_samples = con.execute(
                "SELECT SUM(CASE WHEN cache_read_tokens_measured=1 THEN cache_read_tokens END), "
                "COALESCE(SUM(cache_read_tokens_measured),0) FROM events WHERE created_at>=? AND event_type='inference'",
                (cutoff,),
            ).fetchone()
            wait_metrics = con.execute(
                "SELECT COALESCE(SUM(wait_count),0), COALESCE(SUM(wait_duration_ms),0) FROM events WHERE created_at>=? AND wait_count>0",
                (cutoff,),
            ).fetchone()
            by_action = con.execute(
                """SELECT action,COUNT(*),COALESCE(SUM(avoided_cloud_tokens),0),
                          COUNT(CASE WHEN duration_measured=1 THEN 1 END),
                          COUNT(CASE WHEN duration_measured=0 THEN 1 END),
                          AVG(CASE WHEN duration_measured=1 THEN duration_ms END)
                   FROM events WHERE created_at>=? AND event_type='inference' GROUP BY action ORDER BY COUNT(*) DESC LIMIT 20""",
                (cutoff,),
            ).fetchall()
            by_cache = con.execute(
                """SELECT CASE WHEN cache_layer='' THEN 'uncategorized' ELSE cache_layer END,COUNT(*)
                   FROM events WHERE created_at>=? AND event_type='inference' GROUP BY cache_layer ORDER BY COUNT(*) DESC, cache_layer LIMIT ?""",
                (cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            cache_domains_rows = con.execute(
                """SELECT CASE
                           WHEN event_type='inference' THEN 'generation'
                           WHEN action='/api/command' THEN 'command'
                           WHEN cache_layer IN ('workspace','workspace-miss') THEN 'repository'
                           ELSE 'other'
                       END AS domain,
                       COUNT(*),COALESCE(SUM(cache_hit),0),COALESCE(SUM(coalesced),0),
                       COALESCE(SUM(CASE WHEN event_type='inference' AND cache_layer='semantic' AND cache_hit=1 THEN 1 ELSE 0 END),0),
                       COALESCE(SUM(CASE WHEN cache_hit_measured=1 OR cache_hit=1 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type IN ('inference','http')
                   GROUP BY domain ORDER BY domain""",
                (cutoff,),
            ).fetchall()
            cache_decision_rows = con.execute(
                """SELECT error_type,COUNT(*) FROM events
                   WHERE created_at>=? AND event_type='stage' AND stage='cache_decision'
                   GROUP BY error_type ORDER BY COUNT(*) DESC, error_type LIMIT ?""",
                (cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            http_outcome_rows = con.execute(
                """SELECT CASE WHEN success_measured=0 THEN 'unknown'
                                WHEN success=0 THEN COALESCE(NULLIF(error_type,''),'failure')
                                ELSE 'success' END,
                          COUNT(*),COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type='http'
                   GROUP BY CASE WHEN success_measured=0 THEN 'unknown'
                                 WHEN success=0 THEN COALESCE(NULLIF(error_type,''),'failure')
                                 ELSE 'success' END
                   ORDER BY COUNT(*) DESC,1 LIMIT ?""",
                (cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            durations = [float(r[0]) for r in con.execute(
                "SELECT duration_ms FROM events WHERE created_at>=? AND event_type='inference' AND duration_measured=1 ORDER BY id DESC LIMIT 10000", (cutoff,)
            )]
            cohort_rows = con.execute(
                """SELECT event_type,error_type,CASE WHEN duration_measured=1 THEN duration_ms END,success,retry_count,fallback_used,degraded,success_measured,retry_count_measured
                   FROM events WHERE created_at>=? AND event_type IN ('inference','http')""",
                (cutoff,),
            )
            cohorts = self._cohort_summary(cohort_rows)
            http = con.execute(
                """SELECT COUNT(*),COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN success_measured=1 THEN 1 ELSE 0 END),0),
                          AVG(CASE WHEN duration_measured=1 THEN duration_ms END)
                   FROM events WHERE created_at>=? AND event_type='http'""",
                (cutoff,),
            ).fetchone()
            # Persistent tool-adoption metric.  This deliberately counts agent -> hub
            # application calls, not health/control polling, so it survives
            # hub restarts and reflects whether agents are actually using the local
            # tool layer rather than the ephemeral in-process ToolAwareLocalAgent count.
            tool_http = con.execute(
                """SELECT COUNT(*), COUNT(DISTINCT CASE WHEN agent<>'' THEN agent END),
                          COALESCE(SUM(CASE WHEN action='/api/command' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN action LIKE '/api/repo/%' OR action='/api/solve/repo' THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type='http'
                     AND action LIKE '/api/%'
                     AND action NOT IN ('/api/live','/api/live/status','/api/status')""",
                (cutoff,),
            ).fetchone()
            prep_query = con.execute(
                """SELECT
                       COALESCE(SUM(CASE WHEN action LIKE '/api/repo/%' OR action='/api/search' OR action='/api/solve/repo' THEN 1 ELSE 0 END),0),
                       COALESCE(SUM(CASE WHEN (action LIKE '/api/repo/%' OR action='/api/search' OR action='/api/solve/repo') AND preprocessed_hit=1 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type='http'""",
                (cutoff,),
            ).fetchone()
            # Channel counters are row-level evidence. Aggregate equality can hide
            # legacy rows when another row has overlapping input/output counters.
            unpriced_row = (
                "NOT (gross_avoided_cloud_tokens = gross_input_tokens_avoided + gross_output_tokens_avoided "
                "OR (gross_input_tokens_avoided > 0 AND gross_avoided_cloud_tokens = gross_input_tokens_avoided) "
                "OR (gross_input_tokens_avoided = 0 AND gross_avoided_cloud_tokens = gross_output_tokens_avoided)) "
                "OR net_cloud_token_delta <> gross_avoided_cloud_tokens - tool_request_tokens - tool_response_tokens"
            )
            if scope == "window":
                # Raw retention is shorter than the reporting window. Use daily
                # totals once per complete UTC day, and raw rows only for the
                # partial first day. This preserves the exact rolling cutoff
                # without counting retained rows a second time.
                columns = (
                    "gross_avoided_cloud_tokens", "gross_input_tokens_avoided", "gross_output_tokens_avoided",
                    "agent_protocol_tokens", "tool_request_tokens", "tool_response_tokens", "tool_schema_tokens",
                    "local_compute_tokens_avoided", "net_cloud_token_delta", "cloud_token_overhead",
                    "net_after_schema_token_delta", "schema_adjusted_overhead",
                )
                boundary = datetime.fromtimestamp(cutoff, tz=timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
                boundary_end = (boundary + timedelta(days=1)).timestamp()
                day = boundary.strftime("%Y-%m-%d")
                fields = ",".join(columns)
                sums = ",".join(f"COALESCE(SUM({column}),0)" for column in ("events", *columns))
                tool_accounting = con.execute(
                    f"SELECT {sums} FROM ("
                    f"SELECT events,{fields} FROM daily_rollups WHERE day>? AND event_type='tool_accounting' "
                    f"UNION ALL SELECT 1 AS events,{fields} FROM events "
                    "WHERE created_at>=? AND created_at<? AND event_type='tool_accounting')",
                    (day, cutoff, boundary_end),
                ).fetchone()
                boundary_rollup = con.execute(
                    "SELECT COALESCE(SUM(events),0) FROM daily_rollups WHERE day=? AND event_type='tool_accounting'", (day,)
                ).fetchone()[0]
                boundary_raw = con.execute(
                    "SELECT COUNT(*) FROM events WHERE created_at>=? AND created_at<? AND event_type='tool_accounting'",
                    (boundary.timestamp(), boundary_end),
                ).fetchone()[0]
                accounting_boundary_incomplete = boundary_rollup > boundary_raw
                pricing_table = (
                    "(SELECT events, gross_avoided_cloud_tokens, gross_input_tokens_avoided, gross_output_tokens_avoided, "
                    "tool_request_tokens, tool_response_tokens, net_cloud_token_delta FROM daily_rollups "
                    "WHERE day>? AND event_type='tool_accounting' "
                    "UNION ALL SELECT 1 AS events, gross_avoided_cloud_tokens, gross_input_tokens_avoided, gross_output_tokens_avoided, "
                    "tool_request_tokens, tool_response_tokens, net_cloud_token_delta FROM events "
                    "WHERE created_at>=? AND created_at<? AND event_type='tool_accounting')"
                )
                pricing_table_params = (day, cutoff, boundary_end)
                pricing_rollup_rows = int(con.execute(
                    f"""SELECT COUNT(*) FROM daily_rollups WHERE day>? AND event_type='tool_accounting'
                       AND events>0 AND (gross_avoided_cloud_tokens<>0 OR gross_input_tokens_avoided<>0
                           OR gross_output_tokens_avoided<>0 OR tool_request_tokens<>0
                           OR tool_response_tokens<>0 OR net_cloud_token_delta<>0)
                       AND ({unpriced_row})""",
                    (day,),
                ).fetchone()[0])
                unpriced_event_rows = int(con.execute(
                    f"SELECT COUNT(*) FROM events WHERE created_at>=? AND created_at<? AND event_type='tool_accounting' AND ({unpriced_row})",
                    (cutoff, boundary_end),
                ).fetchone()[0])
                cat_rows = con.execute(
                    """SELECT
                           CASE
                               WHEN action IN ('local_ai_repo', 'local_ai_artifact', 'local_ai_rag') THEN 'discovery'
                               WHEN action IN ('local_ai_coord') THEN 'agent_os'
                               WHEN action IN ('local_ai_task', 'local_ai_work') THEN 'local_inference'
                               ELSE 'system'
                           END AS category,
                           COALESCE(SUM(events),0),
                           COALESCE(SUM(agent_protocol_tokens),0),
                           COALESCE(SUM(gross_avoided_cloud_tokens),0),
                           COALESCE(SUM(net_cloud_token_delta),0)
                       FROM (
                           SELECT action, events, agent_protocol_tokens, gross_avoided_cloud_tokens, net_cloud_token_delta
                           FROM daily_rollups WHERE day>? AND event_type='tool_accounting'
                           UNION ALL
                           SELECT action, 1 AS events, agent_protocol_tokens, gross_avoided_cloud_tokens, net_cloud_token_delta
                           FROM events WHERE created_at>=? AND created_at<? AND event_type='tool_accounting'
                       ) GROUP BY 1""",
                    (day, cutoff, boundary_end),
                ).fetchall()
            else:
                tool_accounting = con.execute(
                    """SELECT COUNT(*), COALESCE(SUM(gross_avoided_cloud_tokens),0),
                              COALESCE(SUM(gross_input_tokens_avoided),0), COALESCE(SUM(gross_output_tokens_avoided),0),
                              COALESCE(SUM(agent_protocol_tokens),0), COALESCE(SUM(tool_request_tokens),0),
                              COALESCE(SUM(tool_response_tokens),0), COALESCE(SUM(tool_schema_tokens),0),
                              COALESCE(SUM(local_compute_tokens_avoided),0), COALESCE(SUM(net_cloud_token_delta),0),
                              COALESCE(SUM(cloud_token_overhead),0), COALESCE(SUM(net_after_schema_token_delta),0),
                              COALESCE(SUM(schema_adjusted_overhead),0)
                       FROM events WHERE created_at>=? AND event_type='tool_accounting'""",
                    (cutoff,),
                ).fetchone()
                pricing_table = (
                    "(SELECT 1 AS events, gross_avoided_cloud_tokens, gross_input_tokens_avoided, gross_output_tokens_avoided, "
                    "tool_request_tokens, tool_response_tokens, net_cloud_token_delta FROM events "
                    "WHERE created_at>=? AND event_type='tool_accounting')"
                )
                pricing_table_params = (cutoff,)
                pricing_rollup_rows = 0
                unpriced_event_rows = int(con.execute(
                    f"SELECT COUNT(*) FROM events WHERE created_at>=? AND event_type='tool_accounting' AND ({unpriced_row})",
                    (cutoff,),
                ).fetchone()[0])
                cat_rows = con.execute(
                    """SELECT
                           CASE
                               WHEN action IN ('local_ai_repo', 'local_ai_artifact', 'local_ai_rag') THEN 'discovery'
                               WHEN action IN ('local_ai_coord') THEN 'agent_os'
                               WHEN action IN ('local_ai_task', 'local_ai_work') THEN 'local_inference'
                               ELSE 'system'
                           END AS category,
                           COUNT(*),
                           COALESCE(SUM(agent_protocol_tokens),0),
                           COALESCE(SUM(gross_avoided_cloud_tokens),0),
                           COALESCE(SUM(net_cloud_token_delta),0)
                       FROM events
                       WHERE created_at>=? AND event_type='tool_accounting'
                       GROUP BY 1""",
                    (cutoff,),
                ).fetchall()
            known_channel_rows = con.execute(
                f"""SELECT COALESCE(SUM(events),0),
                           COALESCE(SUM(CASE
                               WHEN gross_avoided_cloud_tokens = gross_input_tokens_avoided + gross_output_tokens_avoided
                                   THEN gross_input_tokens_avoided
                               WHEN gross_input_tokens_avoided > 0 THEN gross_input_tokens_avoided
                               ELSE 0 END),0),
                           COALESCE(SUM(CASE
                               WHEN gross_avoided_cloud_tokens = gross_input_tokens_avoided + gross_output_tokens_avoided
                                   THEN gross_output_tokens_avoided
                               WHEN gross_input_tokens_avoided = 0 THEN gross_output_tokens_avoided
                               ELSE 0 END),0),
                           COALESCE(SUM(tool_request_tokens),0), COALESCE(SUM(tool_response_tokens),0)
                    FROM {pricing_table} WHERE NOT ({unpriced_row})""",
                pricing_table_params,
            ).fetchone()
            pricing_incomplete = bool(
                pricing_rollup_rows or unpriced_event_rows or accounting_boundary_incomplete
            )
            # Realtime summaries must stay cheap even at max raw-event retention.
            # Attribute each call to its dominant savings source in SQL; the full
            # multi-source breakdown is parsed only by the explicit diagnostic report.
            tool_breakdown_rows = con.execute(
                """SELECT source,COALESCE(SUM(tokens),0) FROM (
                       SELECT input_savings_source AS source,gross_input_tokens_avoided AS tokens
                         FROM events WHERE created_at>=? AND event_type='tool_accounting' AND input_savings_source<>''
                       UNION ALL
                       SELECT output_savings_source AS source,gross_output_tokens_avoided AS tokens
                         FROM events WHERE created_at>=? AND event_type='tool_accounting' AND output_savings_source<>''
                   ) GROUP BY source ORDER BY 2 DESC, source LIMIT ?""",
                (cutoff, cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            if scope == "process":
                session_count_raw = con.execute(
                    "SELECT COUNT(DISTINCT trace_id) FROM events WHERE created_at>=? AND trace_id<>''",
                    (cutoff,),
                ).fetchone()[0]
            else:
                session_count_raw = con.execute(
                    "SELECT COUNT(*) FROM process_sessions WHERE started_at>=?",
                    (cutoff,),
                ).fetchone()[0]
            decision_grade = self._decision_grade(con, cutoff)
        total = int(row[0]); http_total = int(http[0])
        cache_domains: dict[str, dict[str, Any]] = {}
        semantic_hits = 0
        for domain, events, hits, coalesced, semantic, observed in cache_domains_rows:
            count = int(events)
            semantic_hits += int(semantic)
            cache_domains[str(domain)] = {
                "events": count,
                "hits": int(hits),
                "coalesced": int(coalesced),
                "observed_events": int(observed),
                "hit_rate": round(int(hits) / int(observed), 4) if observed else None,
            }
        cache_decisions = {str(reason): int(count) for reason, count in cache_decision_rows}
        http_outcomes = {
            str(category): {"events": int(events), "failures": int(failures)}
            for category, events, failures in http_outcome_rows
        }
        tool_accounting_events = int(tool_accounting[0])
        gross_avoided_cloud_tokens = int(tool_accounting[1])
        gross_input_tokens_avoided = int(tool_accounting[2])
        gross_output_tokens_avoided = int(tool_accounting[3])
        agent_protocol_tokens = int(tool_accounting[4])
        tool_request_tokens = int(tool_accounting[5])
        tool_response_tokens = int(tool_accounting[6])
        tool_schema_tokens = int(tool_accounting[7])
        local_compute_tokens_avoided = int(tool_accounting[8])
        net_cloud_token_delta = int(tool_accounting[9])
        cloud_token_overhead = int(tool_accounting[10])
        net_after_schema_token_delta = int(tool_accounting[11])
        schema_adjusted_overhead = int(tool_accounting[12])
        savings_breakdown = {str(source)[:64]: max(0, int(tokens or 0)) for source, tokens in tool_breakdown_rows}
        priced_events = int(known_channel_rows[0])
        estimated_gross_input_tokens = int(known_channel_rows[1])
        estimated_gross_output_tokens = int(known_channel_rows[2])
        priced_tool_request_tokens = int(known_channel_rows[3])
        priced_tool_response_tokens = int(known_channel_rows[4])
        if priced_events and (estimated_gross_input_tokens or estimated_gross_output_tokens):
            # Tool responses are cloud input; tool calls are cloud output. Keep
            # the token delta signed, but price each side with its own rate. SQL
            # selects overlapping channels per row before summing contributions.
            net_input_tokens = estimated_gross_input_tokens - priced_tool_response_tokens
            net_output_tokens = estimated_gross_output_tokens - priced_tool_request_tokens
            estimated_input_savings_usd = round(
                net_input_tokens * self.cloud_input_token_cost_usd_per_million / 1_000_000, 4
            )
            estimated_output_savings_usd = round(
                net_output_tokens * self.cloud_output_token_cost_usd_per_million / 1_000_000, 4
            )
            if pricing_incomplete:
                # Legacy rows without channel counters remain in accounting totals,
                # but their USD cost cannot be reconstructed from channel rates.
                estimated_savings_usd = None
                pricing_mode = "incomplete"
            else:
                estimated_savings_usd = round(estimated_input_savings_usd + estimated_output_savings_usd, 4)
                pricing_mode = "input_output"
        elif pricing_incomplete and not priced_events:
            # Older rows may retain gross and signed token accounting without
            # either channel counter. Never price those rows with a blended rate.
            estimated_input_savings_usd = None
            estimated_output_savings_usd = None
            estimated_savings_usd = None
            pricing_mode = "incomplete"
        else:
            estimated_input_savings_usd = round(
                -priced_tool_response_tokens * self.cloud_input_token_cost_usd_per_million / 1_000_000, 4
            )
            estimated_output_savings_usd = round(
                -priced_tool_request_tokens * self.cloud_output_token_cost_usd_per_million / 1_000_000, 4
            )
            if pricing_incomplete:
                estimated_savings_usd = None
                pricing_mode = "incomplete"
            else:
                estimated_savings_usd = round(estimated_input_savings_usd + estimated_output_savings_usd, 4)
                pricing_mode = "input_output"

        call_categories = {
            "discovery": {"events": 0, "protocol_tokens": 0, "gross_avoided": 0, "net_delta": 0},
            "agent_os": {"events": 0, "protocol_tokens": 0, "gross_avoided": 0, "net_delta": 0},
            "local_inference": {"events": 0, "protocol_tokens": 0, "gross_avoided": 0, "net_delta": 0},
            "system": {"events": 0, "protocol_tokens": 0, "gross_avoided": 0, "net_delta": 0},
        }
        for cat_name, cat_events, cat_proto, cat_avoided, cat_net in cat_rows:
            if cat_name in call_categories:
                call_categories[cat_name] = {
                    "events": int(cat_events or 0),
                    "protocol_tokens": int(cat_proto or 0),
                    "gross_avoided": int(cat_avoided or 0),
                    "net_delta": int(cat_net or 0),
                }
        discovery_events = call_categories["discovery"]["events"]

        session_count = max(1, int(session_count_raw or 0))
        calls_per_session = max(1, round(tool_accounting_events / session_count)) if tool_accounting_events else 1
        dynamic_depth_tokens = int(min(128_000, max(6_000, 6_000 + (calls_per_session * 1_800))))

        avoided_turns = discovery_events
        avoided_turn_output_tokens = avoided_turns * 250
        avoided_cache_read_tokens = avoided_turns * dynamic_depth_tokens
        avoided_slice_tokens = avoided_turns * 600

        scenario_gross_tokens = gross_avoided_cloud_tokens + (avoided_turn_output_tokens + avoided_slice_tokens)
        scenario_net_cloud_token_delta = scenario_gross_tokens - agent_protocol_tokens

        selected_output_rate = self.cloud_output_token_cost_usd_per_million

        scenario_output_cost_delta_usd = round(
            (estimated_gross_output_tokens + avoided_turn_output_tokens - priced_tool_request_tokens)
            * selected_output_rate / 1_000_000, 4
        )
        scenario_cache_read_cost_delta_usd = round(
            avoided_cache_read_tokens * self.cloud_cache_read_token_cost_usd_per_million / 1_000_000, 4
        )
        scenario_input_cost_delta_usd = round(
            (estimated_gross_input_tokens + avoided_slice_tokens - priced_tool_response_tokens)
            * self.cloud_input_token_cost_usd_per_million / 1_000_000, 4
        )

        if pricing_incomplete or accounting_boundary_incomplete:
            scenario_total_cost_delta_usd = None
        else:
            scenario_total_cost_delta_usd = round(
                scenario_output_cost_delta_usd + scenario_cache_read_cost_delta_usd + scenario_input_cost_delta_usd, 4
            )

        prep_events = int(prep_query[0] or 0)
        prep_hits = int(prep_query[1] or 0)
        prep_hit_rate = round(prep_hits / prep_events, 4) if prep_events else None
        writer = self._writer_snapshot()
        decision_grade["detail"] = self._detail_status(
            truncated=bool(decision_grade.pop("_truncated", False)),
            flush_complete=flush_complete,
            writer=writer,
        )
        pricing_profiles = {
            profile_id: dict(profile)
            for profile_id, profile in services_module.CLOUD_PRICING_PROFILES.items()
        }
        if "custom" in pricing_profiles:
            pricing_profiles["custom"].update({
                "input": self.cloud_input_token_cost_usd_per_million,
                "output": self.cloud_output_token_cost_usd_per_million,
                "cache_read": self.cloud_cache_read_token_cost_usd_per_million,
                "cache_write": self.cloud_cache_write_token_cost_usd_per_million,
            })
        res = {
            "enabled": True, "window_days": bounded_days, "scope": scope,
            "process_started_at": self.process_started_at if scope == "process" else None, "events": total,
            **self._inference_signals(row),
            "preprocessed_query_hits": prep_hits,
            "preprocessed_query_events": prep_events,
            "preprocessed_query_hit_rate": prep_hit_rate,
            "sessions": self.sessions(days=bounded_days, limit=bounded_session_limit, scope=scope),
            "cache_domains": cache_domains,
            "cache_decisions": cache_decisions,
            "cache_reuse_breakdown": {
                "semantic_hits": semantic_hits,
                "single_flight_waiters": cache_domains.get("generation", {}).get("coalesced", 0),
            },
            "http_outcomes": http_outcomes,
            "coalesced_waiters": int(row[2]), "local_input_tokens_est": int(row[3]),
            "provider_cache_read_tokens": int(provider_cache_read_tokens) if provider_cache_read_samples else None,
            "provider_cache_read_samples": int(provider_cache_read_samples),
            "local_output_tokens_est": int(row[4]),
            "context_tokens_avoided_est": int(row[5]),
            "net_cloud_token_delta_est": net_cloud_token_delta,
            "cloud_token_overhead_est": cloud_token_overhead,
            "gross_cloud_tokens_avoided_est": gross_avoided_cloud_tokens,
            "gross_input_cloud_tokens_avoided_est": gross_input_tokens_avoided,
            "gross_output_cloud_tokens_avoided_est": gross_output_tokens_avoided,
            "agent_protocol_tokens_est": agent_protocol_tokens,
            "agent_tool_request_tokens_est": tool_request_tokens,
            "agent_tool_response_tokens_est": tool_response_tokens,
            "tool_schema_tokens_exposure_est": tool_schema_tokens,
            "net_after_schema_token_delta_est": net_after_schema_token_delta,
            "schema_adjusted_overhead_est": schema_adjusted_overhead,
            "local_compute_tokens_avoided_est": local_compute_tokens_avoided,
            "token_savings_breakdown": dict(sorted(savings_breakdown.items(), key=lambda kv: (-kv[1], kv[0]))),
            "tool_accounting_events": tool_accounting_events,
            "accounting_boundary_incomplete": accounting_boundary_incomplete,
            "token_accounting_storage": "daily_rollups_and_boundary_events" if scope == "window" else "retained_process_events",
            "cloud_input_token_cost_usd_per_million": self.cloud_input_token_cost_usd_per_million,
            "cloud_output_token_cost_usd_per_million": self.cloud_output_token_cost_usd_per_million,
            "cloud_cache_read_token_cost_usd_per_million": self.cloud_cache_read_token_cost_usd_per_million,
            "cloud_cache_write_token_cost_usd_per_million": self.cloud_cache_write_token_cost_usd_per_million,
            "call_categories": call_categories,
            "active_pricing_profile": self.pricing_profile,
            "pricing_profiles": pricing_profiles,
            "estimated_input_savings_usd": estimated_input_savings_usd,
            "estimated_output_savings_usd": estimated_output_savings_usd,
            "estimated_savings_pricing_mode": pricing_mode,
            "estimated_savings_usd": estimated_savings_usd,
            "avg_duration_ms": round(float(row[6]), 1) if row[6] is not None else None,
            "p50_duration_ms": _percentile(durations, 0.50) if durations else None,
            "p95_duration_ms": _percentile(durations, 0.95) if durations else None,
            "p99_duration_ms": _percentile(durations, 0.99) if durations else None,
            "aggregate_duration_scope": "inference_only", "cohorts": cohorts,
            "failures": int(row[7]),
            "outcomes_observed": int(row[8]), "outcomes_unknown": int(row[9]),
            "avg_model_load_duration_ms": round(float(row[10]), 1) if row[10] is not None else None,
            "avg_measured_queue_wait_ms": row[17],
            "queue_wait_observed_events": int(row[18]), "queue_wait_unknown_events": int(row[19]),
            "duration_observed_events": int(row[20]), "duration_unknown_events": int(row[21]),
            "model_load_duration_observed_events": int(row[22]),
            "model_load_duration_unknown_events": int(row[23]),
            "wait_count": int(wait_metrics[0]), "wait_duration_ms": round(float(wait_metrics[1]), 1),
            "degraded_count": int(row[13]),
            "retry_count_observed_events": int(row[15]),
            "retry_count_unknown_events": max(0, int(row[0]) - int(row[15])),
            # Neither provider dispatch nor the counterfactual avoided call is
            # established by an inference event's cache layer.
            "ollama_inference_calls": None,
            "ollama_calls_avoided_est": None,
            "cache_layers": {str(r[0]): int(r[1]) for r in by_cache},
            "by_action": [
                {"action": r[0], "calls": int(r[1]), "context_tokens_avoided_est": int(r[2]),
                 "duration_observed_events": int(r[3]), "duration_unknown_events": int(r[4]),
                 "avg_ms": round(float(r[5]), 1) if r[5] is not None else None}
                for r in by_action
            ],
            "http": {
                "requests": http_total, "failures": int(http[1]),
                "failure_rate": round(int(http[1]) / int(http[2]), 4) if int(http[2]) else None,
                "outcomes_observed": int(http[2]),
                "outcomes_unknown": max(0, http_total - int(http[2])),
                "avg_ms": round(float(http[3]), 1) if http[3] is not None else None,
            },
            "tool_adoption": {
                "http_calls": int(tool_http[0]), "agents": int(tool_http[1]),
                "command_calls": int(tool_http[2]), "repo_calls": int(tool_http[3]),
            },
            "writer": writer,
            "window": {"days": max(1, int(days)), "scope": scope,
                       "events": decision_grade["counts"]["events"], "inference_events": total},
            "counts": decision_grade["counts"],
            "routes": decision_grade["routes"],
            "cache": decision_grade["cache"],
            "bypass": decision_grade["bypass"],
            "errors": decision_grade["errors"],
            "queue": decision_grade["queue"],
            "detail": decision_grade["detail"],
            "decision_grade": decision_grade,
            "summary_cache_stale": False,
        }
        comparison_complete = not (pricing_incomplete or accounting_boundary_incomplete)
        comparison_unavailable_reasons = []
        if pricing_incomplete:
            comparison_unavailable_reasons.append("pricing_incomplete")
        if accounting_boundary_incomplete:
            comparison_unavailable_reasons.append("accounting_boundary_incomplete")
        res["cloud_usage_scenario"] = {
            "schema_version": 1,
            "kind": "discovery_heuristic_v1",
            "interpretation": "modeled_not_measured",
            "status": "incomplete" if not comparison_complete else "available",
            "discovery_events": avoided_turns,
            "estimated_tokens": {
                "agent_output": avoided_turn_output_tokens,
                "cache_read": avoided_cache_read_tokens,
                "repository_slice": avoided_slice_tokens,
                "net_cloud_delta": scenario_net_cloud_token_delta,
            },
            "estimated_cost_delta_usd": {
                "agent_output": scenario_output_cost_delta_usd,
                "cache_read": scenario_cache_read_cost_delta_usd,
                "repository_input": scenario_input_cost_delta_usd,
                "total": scenario_total_cost_delta_usd,
            },
            "delta_convention": "positive_is_modeled_savings",
            "assumptions": {
                "agent_output_tokens_per_event": 250,
                "repository_slice_tokens_per_event": 600,
                "calls_per_session_estimate": calls_per_session,
                "cache_read_tokens_per_event": dynamic_depth_tokens,
                "cache_read_depth_base_tokens": 6_000,
                "cache_read_depth_tokens_per_call": 1_800,
                "cache_read_depth_cap_tokens": 128_000,
            },
            "pricing": {
                "profile": self.pricing_profile,
                "input_usd_per_million": self.cloud_input_token_cost_usd_per_million,
                "output_usd_per_million": selected_output_rate,
                "cache_read_usd_per_million": self.cloud_cache_read_token_cost_usd_per_million,
            },
            "recorded_accounting": {
                "status": "available" if comparison_complete else "unavailable",
                "interpretation": "recorded_accounting_estimate",
                "unavailable_reasons": comparison_unavailable_reasons,
                "estimated_tokens": {
                    "input": (estimated_gross_input_tokens - priced_tool_response_tokens)
                    if comparison_complete else None,
                    "output": (estimated_gross_output_tokens - priced_tool_request_tokens)
                    if comparison_complete else None,
                },
                "estimated_cost_delta_usd": {
                    "input": estimated_input_savings_usd if comparison_complete else None,
                    "output": estimated_output_savings_usd if comparison_complete else None,
                    "total": estimated_savings_usd if comparison_complete else None,
                },
            },
        }
        with self._summary_cache_lock:
            self._summary_cache[key] = {"time": time.monotonic(), "data": deepcopy(res), "writer_snapshot": dict(writer)}
            while len(self._summary_cache) > _SUMMARY_CACHE_LIMIT:
                oldest_key = min(self._summary_cache, key=lambda item: self._summary_cache[item]["time"])
                self._summary_cache.pop(oldest_key, None)
        return res

    @staticmethod
    def _report_error_page(
        con: sqlite3.Connection, cutoff: float, error_limit: int, error_offset: int,
        error_cursor: str | None,
    ) -> dict[str, Any]:
        cursor_requested = error_cursor is not None
        cursor_values = _decode_error_page_cursor(error_cursor)
        if cursor_requested and error_offset:
            raise ValueError("internal offset cannot be combined with error_cursor")
        error_select = """SELECT fingerprint,error_type,component,operation,COUNT(*),MIN(created_at),MAX(created_at),
                                  COUNT(DISTINCT CASE WHEN request_id_exact=1 THEN NULLIF(request_id,'') END),
                                  SUM(CASE WHEN request_id='' THEN 1 ELSE 0 END),
                                  SUM(CASE WHEN request_id<>'' AND request_id_exact<>1 THEN 1 ELSE 0 END),
                                  MAX(safe_message),SUM(retryable),SUM(recovered)
                          FROM errors WHERE created_at>=?"""
        if cursor_requested:
            if cursor_values is None:
                error_snapshot_cutoff = cutoff
                error_snapshot_id = int(con.execute(
                    "SELECT COALESCE(MAX(id),0) FROM errors WHERE created_at>=?", (error_snapshot_cutoff,),
                ).fetchone()[0])
                error_rows = con.execute(
                    error_select + " AND id<=? GROUP BY fingerprint,error_type,component,operation "
                    "ORDER BY fingerprint,error_type,component,operation LIMIT ?",
                    (error_snapshot_cutoff, error_snapshot_id, error_limit + 1),
                ).fetchall()
            else:
                error_snapshot_id, error_snapshot_cutoff, *group_cursor = cursor_values
                error_rows = con.execute(
                    error_select + " AND id<=? AND (fingerprint,error_type,component,operation)>(?,?,?,?) "
                    "GROUP BY fingerprint,error_type,component,operation ORDER BY fingerprint,error_type,component,operation LIMIT ?",
                    (error_snapshot_cutoff, error_snapshot_id, *group_cursor, error_limit + 1),
                ).fetchall()
            error_total = int(con.execute(
                """SELECT COUNT(*) FROM (
                       SELECT 1 FROM errors WHERE created_at>=? AND id<=?
                       GROUP BY fingerprint,error_type,component,operation
                   )""",
                (error_snapshot_cutoff, error_snapshot_id),
            ).fetchone()[0])
        else:
            error_rows = con.execute(
                error_select + " GROUP BY fingerprint,error_type,component,operation "
                "ORDER BY COUNT(*) DESC,MAX(created_at) DESC LIMIT ? OFFSET ?",
                (cutoff, error_limit + 1, error_offset),
            ).fetchall()
            error_total = int(con.execute(
                """SELECT COUNT(*) FROM (
                       SELECT 1 FROM errors WHERE created_at>=?
                       GROUP BY fingerprint,error_type,component,operation
                   )""",
                (cutoff,),
            ).fetchone()[0])
        error_has_more = len(error_rows) > error_limit
        errors = error_rows[:error_limit]
        overlap_cutoff = error_snapshot_cutoff if cursor_requested else cutoff
        overlap_snapshot_clause = " AND id<=?" if cursor_requested else ""
        overlap_params = (overlap_cutoff, "", error_snapshot_id) if cursor_requested else (overlap_cutoff, "")
        error_request_overlaps = con.execute(
            f"""WITH request_types AS (
                    SELECT DISTINCT request_id,error_type
                    FROM errors
                    WHERE created_at>=? AND request_id<>? AND request_id_exact=1{overlap_snapshot_clause}
                )
                SELECT left_type.error_type,right_type.error_type,COUNT(*)
                FROM request_types AS left_type
                JOIN request_types AS right_type
                  ON left_type.request_id=right_type.request_id
                 AND left_type.error_type<right_type.error_type
                GROUP BY left_type.error_type,right_type.error_type
                ORDER BY COUNT(*) DESC,left_type.error_type,right_type.error_type
                LIMIT 32""",
            overlap_params,
        ).fetchall()
        return {
            "error_fingerprints": [
                {"fingerprint": r[0], "error_type": r[1], "component": r[2], "operation": r[3], "count": int(r[4]),
                 "first_seen": float(r[5]), "last_seen": float(r[6]),
                 "request_count": int(r[7]), "unattributed_events": int(r[8]),
                 "unverified_request_id_events": int(r[9]),
                 "safe_message": r[10], "retryable_count": int(r[11]), "recovered_count": int(r[12])}
                for r in errors
            ],
            "error_fingerprints_page": {
                "limit": error_limit,
                "total": error_total,
                "request_overlaps": [
                    {"error_type_a": str(r[0]), "error_type_b": str(r[1]), "shared_requests": int(r[2])}
                    for r in error_request_overlaps
                ],
                **({
                    "cursor": error_cursor or "",
                    "snapshot_id": error_snapshot_id,
                    "snapshot_cutoff": error_snapshot_cutoff,
                    "has_more": error_has_more,
                    "next_cursor": _encode_error_page_cursor(
                        error_snapshot_id, error_snapshot_cutoff, errors[-1][:4]
                    )
                    if error_has_more and errors else None,
                } if cursor_requested else {
                    "offset": error_offset,
                    "next_offset": (
                        error_offset + len(errors) if error_offset + len(errors) < error_total else None
                    ),
                }),
            },
        }

    @staticmethod
    def _report_http_sample(con: sqlite3.Connection, cutoff: float) -> list[tuple[Any, ...]]:
        return con.execute(
            """SELECT action, CASE WHEN cache_layer='' THEN 'uncategorized' ELSE cache_layer END,
                      CASE WHEN agent='' THEN 'unknown' ELSE agent END,
                      CASE WHEN duration_measured=1 THEN duration_ms END, CASE WHEN queue_wait_measured=1 THEN queue_wait_ms END,
                      CASE WHEN service_measured=1 THEN service_ms END,
                      CASE WHEN success_measured=1 THEN success END
               FROM events WHERE created_at>=? AND event_type='http'
               ORDER BY id DESC LIMIT 10000""",
            (cutoff,),
        ).fetchall()

    @staticmethod
    def _report_evaluations(con: sqlite3.Connection, cutoff: float) -> list[tuple[Any, ...]]:
        return con.execute(
            "SELECT created_at,metrics_json FROM snapshots WHERE created_at>=? AND name='agent_evaluation' ORDER BY created_at",
            (cutoff,),
        ).fetchall()

    @staticmethod
    def _report_hotspots(summary: dict[str, Any]) -> list[dict[str, Any]]:
        hotspots: list[dict[str, Any]] = []
        summary_failure_rate = summary.get("failure_rate")
        if summary_failure_rate is not None and summary_failure_rate >= 0.02:
            hotspots.append({"type": "reliability", "signal": "inference_failure_rate", "value": summary["failure_rate"]})
        if summary.get("avg_queue_wait_ms") is not None and summary["avg_queue_wait_ms"] >= 500:
            hotspots.append({"type": "latency", "signal": "queue_wait", "value_ms": summary["avg_queue_wait_ms"]})
        if (summary.get("cache_hit_rate") is not None and summary["cache_hit_rate"] < 0.35
                and summary.get("cache_observed_events", 0) >= 50):
            hotspots.append({"type": "efficiency", "signal": "low_cache_hit_rate", "value": summary["cache_hit_rate"]})
        if summary.get("fallback_count", 0) >= 5:
            hotspots.append({"type": "quality", "signal": "frequent_model_fallbacks", "count": summary["fallback_count"]})
        retry_count = summary.get("retry_count")
        if type(retry_count) is int and retry_count >= 10:
            hotspots.append({"type": "reliability", "signal": "frequent_ollama_retries", "count": retry_count})
        if summary.get("writer", {}).get("dropped", 0):
            hotspots.append({"type": "observability", "signal": "telemetry_queue_drops", "count": summary["writer"]["dropped"]})
        return hotspots

    def report(
        self, days: int = 30, *, recent_errors: int = 25, _error_offset: int = 0,
        error_cursor: str | None = None, scope: str = "window", _flush: bool = True,
        _repair_only: bool = False,
    ) -> dict[str, Any]:
        """Produce a prompt/source-free diagnostic report suitable for sharing."""
        if getattr(self, "storage_unavailable", False):
            return {"enabled": False, "status": "unavailable", "reason": "telemetry_storage_unavailable"}
        if not self.enabled:
            return {"enabled": False}
        if getattr(self, "mode", "full") == "minimal":
            days = max(1, min(int(days), self.rollup_retention_days))
            _, scope = self._scope_cutoff(days, scope)
            return {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "window_days": days,
                "scope": scope,
                "status": "unavailable",
                "reason": "telemetry_mode_minimal",
                "privacy": {
                    "mode": "metadata_only", "payloads": "not_stored",
                    "labels": "bounded and sanitized",
                    "error_messages": "sanitized paths/tokens; max 500 chars",
                },
                "summary": self.summary(days, scope=scope, _flush=False),
                "by_agent": [],
                "by_model": [],
                "auxiliary_by_model": [],
                "auxiliary_attempts_status": "unavailable",
                "provider_token_usage": [],
                "by_operation": [],
                "laya_decisions": {
                    "available": False, "reason": "telemetry_mode_minimal", "scope": scope,
                },
            }
        flush_complete = True
        if _flush:
            flush_complete = self.flush(1.0)
        days = max(1, min(int(days), self.rollup_retention_days))
        cutoff, scope = self._scope_cutoff(days, scope)
        error_limit = max(1, min(int(recent_errors), 100))
        error_offset = max(0, min(int(_error_offset), 100_000))
        # The repair view needs no model, token, Laya or rollup breakdowns.
        # Keep its evidence identical to the full report, including pagination.
        if _repair_only:
            with closing(self._connect()) as con:
                error_page = self._report_error_page(con, cutoff, error_limit, error_offset, error_cursor)
                sample = self._report_http_sample(con, cutoff)
                evaluations = self._report_evaluations(con, cutoff)
                summary = self._inference_signals(self._inference_totals(con, cutoff))
            summary["writer"] = self._writer_snapshot()
            return _bound_telemetry_report({
                **error_page,
                "http_tail_latency": {
                    "by_action": _tail_latency([(r[0], r[3], r[4], r[5], r[6]) for r in sample], "action"),
                },
                "hotspots": self._report_hotspots(summary),
                "evaluation": self._evaluation_summary(evaluations),
                "flush_complete": flush_complete,
            })
        with closing(self._connect()) as con:
            by_model_total = int(con.execute(
                """SELECT COUNT(DISTINCT model)
                   FROM events
                   WHERE created_at>=? AND model<>''
                     AND (event_type='inference' OR (event_type='stage' AND stage='inference_attempt' AND COALESCE(error_type,'')<>'http_redirect'
                          AND action NOT LIKE 'auxiliary.%'))""",
                (cutoff,),
            ).fetchone()[0] or 0)
            by_agent = con.execute(
                """SELECT CASE WHEN agent='' THEN 'unknown' ELSE agent END,
                          COALESCE(SUM(CASE WHEN event_type='http' THEN 1 ELSE 0 END),0),
                          COUNT(CASE WHEN event_type='http' AND duration_measured=1 THEN 1 END),
                          COUNT(CASE WHEN event_type='http' AND duration_measured=0 THEN 1 END),
                          AVG(CASE WHEN event_type='http' AND duration_measured=1 THEN duration_ms END),
                          COALESCE(SUM(CASE WHEN event_type='http' AND success_measured=1 AND success=0 THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='inference' THEN avoided_cloud_tokens ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='inference' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='tool_accounting' THEN net_cloud_token_delta ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='tool_accounting' THEN gross_avoided_cloud_tokens ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='tool_accounting' THEN agent_protocol_tokens ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='tool_accounting' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='http' AND success_measured=1 THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN event_type='http' AND success_measured=0 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? GROUP BY agent ORDER BY COUNT(*) DESC, agent LIMIT ?""",
                (cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            by_model = con.execute(
                """WITH inference AS (
                       SELECT model,COUNT(*) AS calls,
                              COUNT(CASE WHEN duration_measured=1 THEN 1 END) AS duration_observed_events,
                              COUNT(CASE WHEN duration_measured=0 THEN 1 END) AS duration_unknown_events,
                              AVG(CASE WHEN duration_measured=1 THEN duration_ms END) AS avg_ms,
                              AVG(CASE WHEN load_duration_measured=1 THEN load_duration_ms END) AS avg_load_ms,
                              COUNT(CASE WHEN load_duration_measured=1 THEN 1 END) AS load_duration_observed_events,
                              COUNT(CASE WHEN load_duration_measured=0 THEN 1 END) AS load_duration_unknown_events,
                              COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0) AS failures,
                              MAX(created_at) AS last_used_at,
                              COALESCE(SUM(CASE WHEN coalesced=1 OR (cache_hit=1 AND COALESCE(cache_layer,'')<>'stale-on-error') THEN 1 ELSE 0 END),0) AS no_dispatch_calls,
                              COALESCE(SUM(CASE WHEN cache_hit=1 OR coalesced=1 THEN 1 ELSE 0 END),0) AS cache_or_coalesced_calls,
                              COALESCE(SUM(CASE WHEN success_measured=1 THEN 1 ELSE 0 END),0) AS outcomes_observed
                       FROM events WHERE created_at>=? AND event_type='inference' AND model<>''
                       GROUP BY model
                   ), ranked_attempts AS (
                       SELECT model,created_at,CASE WHEN success_measured=1 THEN success END AS success,error_type,
                              ROW_NUMBER() OVER (PARTITION BY model ORDER BY created_at DESC,id DESC) AS position
                       FROM events WHERE created_at>=? AND event_type='stage' AND stage='inference_attempt' AND COALESCE(error_type,'')<>'http_redirect'
                         AND action NOT LIKE 'auxiliary.%' AND model<>''
                   ), attempts AS (
                       SELECT model,COUNT(*) AS inference_attempts
                       FROM events WHERE created_at>=? AND event_type='stage' AND stage='inference_attempt' AND COALESCE(error_type,'')<>'http_redirect'
                         AND action NOT LIKE 'auxiliary.%' AND model<>''
                       GROUP BY model
                   ), models AS (
                       SELECT model FROM inference
                       UNION
                       SELECT model FROM attempts
                   )
                   SELECT models.model,COALESCE(inference.calls,0),
                          COALESCE(inference.duration_observed_events,0),
                          COALESCE(inference.duration_unknown_events,0),inference.avg_ms,
                          inference.avg_load_ms,
                          COALESCE(inference.load_duration_observed_events,0),
                          COALESCE(inference.load_duration_unknown_events,0),
                          COALESCE(inference.failures,0),inference.last_used_at,
                          COALESCE(attempts.inference_attempts,0),
                          ranked_attempts.created_at,ranked_attempts.success,ranked_attempts.error_type,
                          COALESCE(inference.no_dispatch_calls,0),COALESCE(inference.outcomes_observed,0),
                          COALESCE(inference.cache_or_coalesced_calls,0)
                   FROM models
                   LEFT JOIN inference ON inference.model=models.model
                   LEFT JOIN attempts ON attempts.model=models.model
                   LEFT JOIN ranked_attempts ON ranked_attempts.model=models.model AND ranked_attempts.position=1
                   ORDER BY COALESCE(inference.calls,0) DESC,models.model LIMIT ?""",
                (cutoff, cutoff, cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            auxiliary_by_model = con.execute(
                """WITH ranked AS (
                       SELECT action,model,created_at,CASE WHEN success_measured=1 THEN success END AS success,error_type,
                              ROW_NUMBER() OVER (PARTITION BY action,model ORDER BY created_at DESC,id DESC) AS position
                       FROM events WHERE created_at>=? AND event_type='stage'
                         AND stage='auxiliary_inference_attempt' AND model<>''
                   ), attempts AS (
                       SELECT action,model,COUNT(*) AS attempts
                       FROM events WHERE created_at>=? AND event_type='stage'
                         AND stage='auxiliary_inference_attempt' AND model<>''
                       GROUP BY action,model
                   )
                   SELECT attempts.action,attempts.model,attempts.attempts,ranked.created_at,
                          ranked.success,ranked.error_type
                   FROM attempts JOIN ranked ON ranked.action=attempts.action AND ranked.model=attempts.model
                     AND ranked.position=1
                   ORDER BY attempts.attempts DESC,attempts.action,attempts.model LIMIT ?""",
                (cutoff, cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            auxiliary_by_model_total = int(con.execute(
                """SELECT COUNT(*) FROM (
                       SELECT action,model FROM events WHERE created_at>=? AND event_type='stage'
                         AND stage='auxiliary_inference_attempt' AND model<>'' GROUP BY action,model
                   )""",
                (cutoff,),
            ).fetchone()[0] or 0)
            safe_routes = tuple(sorted(services_module._SAFE_HTTP_ROUTE_LABELS))
            safe_route_placeholders = ",".join("?" for _ in safe_routes)
            exact_inference_request_id = """(
                (length(i.request_id)=32 AND i.request_id NOT GLOB '*[^A-Fa-f0-9]*')
                OR (length(i.request_id)=36 AND substr(i.request_id,9,1)='-' AND substr(i.request_id,14,1)='-'
                    AND substr(i.request_id,19,1)='-' AND substr(i.request_id,24,1)='-'
                    AND length(replace(i.request_id,'-',''))=32
                    AND replace(i.request_id,'-','') NOT GLOB '*[^A-Fa-f0-9]*')
                OR (length(i.request_id)=16 AND substr(i.request_id,1,4)='req_'
                    AND substr(i.request_id,5) NOT GLOB '*[^A-Fa-f0-9]*')
            )"""
            provider_usage = con.execute(
                f"""WITH http_routes AS (
                       SELECT request_id,COUNT(*) AS http_count,
                              COUNT(DISTINCT CASE WHEN action IN ({safe_route_placeholders}) THEN action END) AS safe_route_count,
                              MIN(CASE WHEN action IN ({safe_route_placeholders}) THEN action END) AS safe_route
                       FROM events WHERE created_at>=? AND event_type='http' AND request_id<>'' GROUP BY request_id
                   ), provider_rows AS (
                       SELECT i.action,i.task_type,i.model,i.input_tokens,CASE WHEN i.cache_read_tokens_measured=1 THEN i.cache_read_tokens END AS cache_read_tokens,i.output_tokens,
                              CASE
                                WHEN {exact_inference_request_id}
                                  AND h.http_count=1 AND h.safe_route_count=1 THEN h.safe_route
                                ELSE ''
                              END AS caller_route,
                              CASE
                                WHEN {exact_inference_request_id}
                                  AND h.http_count=1 AND h.safe_route_count=1 THEN 'linked'
                                WHEN {exact_inference_request_id}
                                  AND h.http_count=1 THEN 'redacted'
                                WHEN {exact_inference_request_id}
                                  AND h.http_count>1 THEN 'ambiguous'
                                ELSE 'unavailable'
                              END AS caller_route_status
                       FROM events AS i LEFT JOIN http_routes AS h
                         ON h.request_id=i.request_id AND {exact_inference_request_id}
                       WHERE i.created_at>=? AND i.event_type='inference'
                   )
                   SELECT action,task_type,model,caller_route,caller_route_status,
                          COALESCE(SUM(input_tokens),0),SUM(cache_read_tokens),COALESCE(SUM(output_tokens),0)
                   FROM provider_rows GROUP BY action,task_type,model,caller_route,caller_route_status
                   ORDER BY COUNT(*) DESC,action,task_type,model,caller_route_status LIMIT 50""",
                (*safe_routes, *safe_routes, cutoff, cutoff),
            ).fetchall()
            actions = con.execute(
                """SELECT action,event_type,COUNT(*),
                          COUNT(CASE WHEN duration_measured=1 THEN 1 END),
                          COUNT(CASE WHEN duration_measured=0 THEN 1 END),
                          AVG(CASE WHEN duration_measured=1 THEN duration_ms END),
                          COUNT(CASE WHEN queue_wait_measured=1 THEN 1 END),
                          COUNT(CASE WHEN queue_wait_measured=0 THEN 1 END),
                          AVG(CASE WHEN queue_wait_measured=1 THEN queue_wait_ms END),
                          COALESCE(SUM(CASE WHEN (success_measured=1 AND success=0)
                                                OR (event_type='tool_accounting' AND stage='mcp_result_failed')
                                           THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(cache_hit),0),COALESCE(SUM(fallback_used),0),
                          COALESCE(SUM(CASE WHEN retry_count_measured=1 THEN retry_count ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN stage='mcp_result_used' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN stage='mcp_result_fallback_used' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN stage='mcp_result_failed' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN stage='mcp_result_blocked' THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN stage='mcp_result_in_progress' THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=?
                   GROUP BY action,event_type ORDER BY COUNT(*) DESC,action,event_type LIMIT 50""",
                (cutoff,),
            ).fetchall()
            laya_capture_stages = con.execute(
                """SELECT stage,COUNT(*),COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type='stage' AND action='laya_capture'
                   GROUP BY stage ORDER BY stage LIMIT 10""",
                (cutoff,),
            ).fetchall()
            laya_capture_reasons = con.execute(
                """SELECT stage,COALESCE(NULLIF(bypass_reason,''),'unspecified'),COALESCE(error_type,''),COUNT(*),
                          COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type='stage' AND action='laya_capture'
                   GROUP BY stage,COALESCE(NULLIF(bypass_reason,''),'unspecified'),COALESCE(error_type,'')
                   ORDER BY COUNT(*) DESC,stage,bypass_reason,error_type LIMIT 32""",
                (cutoff,),
            ).fetchall()
            routes = con.execute(
                """SELECT route,task_type,complexity,COUNT(*),
                          COUNT(CASE WHEN duration_measured=1 THEN 1 END),
                          COUNT(CASE WHEN duration_measured=0 THEN 1 END),
                          AVG(CASE WHEN duration_measured=1 THEN duration_ms END),
                          COALESCE(SUM(CASE WHEN success_measured=1 AND success=0 THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN success_measured=1 THEN 1 ELSE 0 END),0),
                          COALESCE(SUM(CASE WHEN success_measured=0 THEN 1 ELSE 0 END),0)
                   FROM events WHERE created_at>=? AND event_type='http' AND route<>''
                   GROUP BY route,task_type,complexity ORDER BY COUNT(*) DESC LIMIT 40""", (cutoff,)
            ).fetchall()
            error_page = self._report_error_page(con, cutoff, error_limit, error_offset, error_cursor)
            daily = con.execute(
                """SELECT day,event_type,SUM(events),SUM(duration_ms),SUM(queue_wait_ms),
                          SUM(cache_hits),SUM(fallback_count),SUM(degraded_count),SUM(failures_observed),
                          SUM(gross_avoided_cloud_tokens),SUM(gross_input_tokens_avoided),SUM(gross_output_tokens_avoided),
                          SUM(agent_protocol_tokens),SUM(tool_schema_tokens),SUM(local_compute_tokens_avoided),
                          SUM(tool_request_tokens),SUM(tool_response_tokens),SUM(net_cloud_token_delta),SUM(cloud_token_overhead),
                          SUM(net_after_schema_token_delta),SUM(schema_adjusted_overhead),
                          SUM(outcomes_observed),SUM(outcomes_unknown)
                   FROM daily_rollups WHERE day>=? AND event_type IN ('inference','tool_accounting')
                   GROUP BY day,event_type ORDER BY day,event_type""",
                (datetime.fromtimestamp(cutoff, tz=timezone.utc).strftime("%Y-%m-%d"),),
            ).fetchall()
            cache = con.execute(
                """SELECT CASE WHEN cache_layer='' THEN 'uncategorized' ELSE cache_layer END,COUNT(*),
                          COUNT(CASE WHEN duration_measured=1 THEN 1 END),
                          COUNT(CASE WHEN duration_measured=0 THEN 1 END),
                          AVG(CASE WHEN duration_measured=1 THEN duration_ms END),
                          COALESCE(SUM(avoided_cloud_tokens),0)
                   FROM events WHERE created_at>=? AND event_type='inference' GROUP BY cache_layer ORDER BY COUNT(*) DESC, cache_layer LIMIT ?""", (cutoff, _REPORT_GROUP_LIMIT)
            ).fetchall()
            cache_decisions = con.execute(
                """SELECT error_type,COUNT(*) FROM events
                   WHERE created_at>=? AND event_type='stage' AND stage='cache_decision'
                   GROUP BY error_type ORDER BY COUNT(*) DESC, error_type LIMIT ?""",
                (cutoff, _REPORT_GROUP_LIMIT),
            ).fetchall()
            # Tail diagnostics are a recent distribution, not an accounting total.
            # Read one bounded sample once instead of scanning the same raw HTTP
            # population three times on every status or summary refresh.
            http_tail_sample = self._report_http_sample(con, cutoff)
            http_tail_rows = [(r[0], r[3], r[4], r[5], r[6]) for r in http_tail_sample]
            http_cache_tail_rows = [(r[1], r[3], r[4], r[5], r[6]) for r in http_tail_sample]
            agent_tail_rows = [(r[2], r[3], r[4], r[5], r[6]) for r in http_tail_sample]
            snapshots = con.execute(
                "SELECT created_at,name,metrics_json FROM snapshots WHERE created_at>=? ORDER BY created_at DESC LIMIT 20", (cutoff,)
            ).fetchall()
            runtime_work_rows = con.execute(
                "SELECT created_at,metrics_json FROM snapshots WHERE created_at>=? AND name='runtime' ORDER BY created_at DESC LIMIT 20",
                (cutoff,),
            ).fetchall()
            laya_snapshot_rows = (
                con.execute(
                    "SELECT metrics_json FROM snapshots WHERE created_at>=? AND name='laya_decision' "
                    "ORDER BY id DESC LIMIT 1001",
                    (cutoff,),
                ).fetchall()
            )
            laya_eligible_rows = (
                con.execute(
                    "SELECT metrics_json FROM snapshots WHERE created_at>=? AND name='laya_decision_eligible' "
                    "ORDER BY id DESC LIMIT 1001",
                    (cutoff,),
                ).fetchall()
            )
            laya_usage_rows = con.execute(
                "SELECT metrics_json FROM snapshots WHERE created_at>=? AND name='laya_advisory_usage' ORDER BY id DESC LIMIT 1001",
                (cutoff,),
            ).fetchall()
            evaluations = self._report_evaluations(con, cutoff)
        summary = self.summary(days, scope=scope, _flush=False)
        daily_selected: list[tuple[Any, ...]] = []
        daily_by_day: dict[str, list[tuple[Any, ...]]] = {}
        for row_daily in daily:
            daily_by_day.setdefault(str(row_daily[0]), []).append(row_daily)
        for day in sorted(daily_by_day):
            candidates = daily_by_day[day]
            selected = next((row_daily for row_daily in candidates if str(row_daily[1]) == "tool_accounting"), None)
            if selected is not None:
                daily_selected.append(selected)
        evaluation = self._evaluation_summary(evaluations)
        if scope == "process" and self._current_session_id is None:
            laya_decisions = {
                "available": False,
                "reason": "process_identity_not_recorded",
                "scope": scope,
            }
        else:
            laya_decisions = _laya_decision_report(
                laya_snapshot_rows, laya_eligible_rows, scope=scope,
            )
            from .laya_usage import summarize_laya_usage
            laya_decisions["application_usage"] = summarize_laya_usage(laya_usage_rows)
        hotspots = self._report_hotspots(summary)
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "window_days": days,
            "scope": scope,
            "process_started_at": self.process_started_at if scope == "process" else None,
            "privacy": {
                "mode": "metadata_only", "payloads": "not_stored",
                "labels": "bounded and sanitized", "error_messages": "sanitized paths/tokens; max 500 chars",
            },
            "summary": summary,
            "token_efficiency": {
                key: summary.get(key, 0) for key in (
                    "gross_cloud_tokens_avoided_est", "gross_input_cloud_tokens_avoided_est",
                    "gross_output_cloud_tokens_avoided_est", "agent_protocol_tokens_est",
                    "agent_tool_request_tokens_est", "agent_tool_response_tokens_est",
                    "tool_schema_tokens_exposure_est", "net_cloud_token_delta_est",
                    "cloud_token_overhead_est", "net_after_schema_token_delta_est",
                    "schema_adjusted_overhead_est", "local_compute_tokens_avoided_est",
                    "token_savings_breakdown", "tool_accounting_events",
                )
            },
            "by_agent": [
                {
                    "agent": r[0], "requests": int(r[1]),
                    "duration_observed_events": int(r[2]), "duration_unknown_events": int(r[3]),
                    "avg_ms": round(float(r[4]), 1) if r[4] is not None else None, "failures": int(r[5]),
                    "net_cloud_token_delta_est": int(r[8]),
                    "gross_cloud_tokens_avoided_est": int(r[9]),
                    "agent_protocol_tokens_est": int(r[10]),
                    "local_inference_calls": int(r[7]), "tool_accounting_calls": int(r[11]),
                    "outcomes_observed": int(r[12]), "outcomes_unknown": int(r[13]),
                }
                for r in by_agent
            ],
            "by_model": [
                {
                    "model": r[0], "calls": int(r[1]),
                    "duration_observed_events": int(r[2]), "duration_unknown_events": int(r[3]),
                    "avg_ms": round(float(r[4]), 1) if r[4] is not None else None,
                    "avg_load_ms": round(float(r[5]), 1) if r[5] is not None else None,
                    "load_duration_observed_events": int(r[6]),
                    "load_duration_unknown_events": int(r[7]), "failures": int(r[8]),
                    "outcomes_observed": int(r[15]),
                    "outcomes_unknown": max(0, int(r[1]) - int(r[15])),
                    "failure_rate": round(int(r[8]) / int(r[15]), 4) if int(r[15]) else None,
                    "last_used_at": float(r[9]) if r[9] is not None else None,
                    "inference_attempts": int(r[10]),
                    "cache_or_coalesced_calls": int(r[16]),
                    "confirmed_no_dispatch_calls": int(r[14]),
                    "inference_attempts_status": inference_attempt_count_status(int(r[1]), int(r[14]), int(r[10])),
                    "last_attempt_at": float(r[11]) if r[11] is not None else None,
                    "last_attempt_status": inference_attempt_status(r[12], r[13]),
                    "last_attempt_error_type": inference_attempt_error_type(r[12], r[13]),
                    "last_attempt_success": (
                        True if inference_attempt_status(r[12], r[13]) == "success"
                        else False if inference_attempt_status(r[12], r[13]) == "failure"
                        else None
                    ),
                }
                for r in by_model
            ],
            "by_model_page": {
                "limit": _REPORT_GROUP_LIMIT,
                "returned_count": len(by_model),
                "total": by_model_total,
                "truncated": by_model_total > len(by_model),
            },
            "auxiliary_by_model": [
                {
                    "operation": r[0], "model": r[1], "attempts": int(r[2]),
                    "last_attempt_at": float(r[3]) if r[3] is not None else None,
                    "last_attempt_status": inference_attempt_status(r[4], r[5]),
                    "last_attempt_error_type": inference_attempt_error_type(r[4], r[5]),
                }
                for r in auxiliary_by_model
            ],
            "auxiliary_attempts_status": "observed" if auxiliary_by_model_total else "unknown",
            "auxiliary_by_model_page": {
                "limit": _REPORT_GROUP_LIMIT,
                "returned_count": len(auxiliary_by_model),
                "total": auxiliary_by_model_total,
                "truncated": auxiliary_by_model_total > len(auxiliary_by_model),
            },
            "provider_token_usage": [
                {"action": r[0], "task_type": r[1], "model": r[2], "caller_route": r[3],
                 "caller_route_status": r[4], "input_tokens": int(r[5]),
                 "cache_read_tokens": int(r[6]) if r[6] is not None else None, "output_tokens": int(r[7])}
                for r in provider_usage
            ],
            "by_operation": [
                {"action": r[0], "event_type": r[1], "calls": int(r[2]),
                 "duration_observed_events": int(r[3]), "duration_unknown_events": int(r[4]),
                 "avg_ms": round(float(r[5]), 1) if r[5] is not None else None,
                 "queue_wait_observed_events": int(r[6]), "queue_wait_unknown_events": int(r[7]),
                 "avg_queue_wait_ms": round(float(r[8]), 1) if r[8] is not None else None,
                 "failures": int(r[9]), "cache_hits": int(r[10]), "fallbacks": int(r[11]), "retries": int(r[12]),
                 **({"outcomes": {"used": int(r[13]), "fallback_used": int(r[14]),
                                  "failed": int(r[15]), "blocked": int(r[16]),
                                  "in_progress": int(r[17]),
                                  "outcome_unknown": max(0, int(r[2]) - sum(int(v) for v in r[13:18]))}}
                    if r[1] == "tool_accounting" else {})}
                for r in actions
            ],
            "laya_capture_stages": [
                {"stage": r[0], "calls": int(r[1]), "failures": int(r[2])}
                for r in laya_capture_stages
            ],
            "laya_capture_reasons": [
                {"stage": r[0], "reason": r[1], "error_type": r[2], "calls": int(r[3]), "failures": int(r[4])}
                for r in laya_capture_reasons
            ],
            "execution_routes": [
                {"route": r[0], "task_type": r[1], "complexity": r[2], "calls": int(r[3]),
                 "duration_observed_events": int(r[4]), "duration_unknown_events": int(r[5]),
                 "avg_ms": round(float(r[6]), 1) if r[6] is not None else None, "failures": int(r[7]),
                 "outcomes_observed": int(r[8]), "outcomes_unknown": int(r[9])}
                for r in routes
            ],
            "cache_layers": [
                {"layer": r[0], "calls": int(r[1]),
                 "duration_observed_events": int(r[2]), "duration_unknown_events": int(r[3]),
                 "avg_ms": round(float(r[4]), 1) if r[4] is not None else None,
                 "context_tokens_avoided_est": int(r[5])}
                for r in cache
            ],
            "cache_decisions": {str(r[0]): int(r[1]) for r in cache_decisions},
            "http_tail_latency": {
                "by_action": _tail_latency(http_tail_rows, "action"),
                "by_cache_layer": _tail_latency(http_cache_tail_rows, "cache_layer"),
            },
            "agent_slo": _tail_latency(agent_tail_rows, "agent"),
            **error_page,
            "daily": [
                {
                    "day": r[0], "accounting": r[1], "events": int(r[2]),
                    "duration_ms": round(float(r[3]), 1), "queue_wait_ms": round(float(r[4]), 1),
                    "cache_hits": int(r[5]), "fallbacks": int(r[6]), "degraded": int(r[7]), "failures": int(r[8]),
                    "outcomes_observed": int(r[21]), "outcomes_unknown": int(r[22]),
                    "gross_cloud_tokens_avoided_est": int(r[9]),
                    "gross_input_cloud_tokens_avoided_est": int(r[10]), "gross_output_cloud_tokens_avoided_est": int(r[11]),
                    "agent_protocol_tokens_est": int(r[12]), "tool_schema_tokens_exposure_est": int(r[13]),
                    "local_compute_tokens_avoided_est": int(r[14]),
                    "agent_tool_request_tokens_est": int(r[15]), "agent_tool_response_tokens_est": int(r[16]),
                    "net_cloud_token_delta_est": int(r[17]), "cloud_token_overhead_est": int(r[18]),
                    "net_after_schema_token_delta_est": int(r[19]), "schema_adjusted_overhead_est": int(r[20]),
                }
                for r in daily_selected
            ],
            "runtime_snapshots": [
                {"created_at": float(r[0]), "name": r[1], "metrics": json.loads(r[2]) if r[2] else {}} for r in snapshots
            ],
            "runtime_work_snapshots": [
                {
                    "created_at": float(created_at),
                    **{
                        name: metrics[name]
                        for name in ("queued", "inflight")
                        if isinstance(metrics, dict)
                        and isinstance(metrics.get(name), int)
                        and not isinstance(metrics.get(name), bool)
                        and metrics[name] >= 0
                    },
                }
                for created_at, raw_metrics in runtime_work_rows
                for metrics in [json.loads(raw_metrics) if raw_metrics else {}]
            ],
            "laya_decisions": laya_decisions,
            "evaluation": evaluation,
            "hotspots": hotspots,
            "window": summary.get("window", {"days": days, "scope": scope}),
            "counts": summary.get("counts", {}),
            "routes": summary.get("routes", []),
            "cache": summary.get("cache", []),
            "bypass": summary.get("bypass", []),
            "errors": summary.get("errors", {}),
            "queue": summary.get("queue", {}),
            "summary_cache_stale": bool(summary.get("summary_cache_stale", False)),
            "detail": self._detail_status(
                truncated=bool(summary.get("detail", {}).get("truncated", False)),
                flush_complete=flush_complete,
                writer=summary.get("writer", {}),
                summary_cache_stale=bool(summary.get("summary_cache_stale", False)),
            ),
            "decision_grade": summary.get("decision_grade", {}),
        }
        return _bound_telemetry_report(report)
