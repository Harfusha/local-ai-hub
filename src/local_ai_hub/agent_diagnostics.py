"""Shared agent response policy; detailed observations require explicit diagnostic opt-in."""
from __future__ import annotations

import tomllib
import copy
from pathlib import Path
from typing import Any


_DETAIL_FIELDS = frozenset({
    # Telemetry, debug, diagnostic traces and raw outputs
    "telemetry", "debug", "diagnostic_artifacts", "raw", "stdout", "stderr",
    "phase_timings_ms", "token_efficiency", "retrieval", "routing",
    "request_id", "response_budget", "reused", "original_tokens",
    "model_trace", "trace", "prompt_budget", "net_cloud_token_delta_est", "cache_hits",
    "last_attempt_at", "last_attempt_status", "last_attempt_success", "last_attempt_error_type",
    "attempt_status", "attempt_error_type",
    "coalesced_waiters", "context_budget_factor", "path_hint_usage",
    "model_debug", "raw_model_output", "raw_output", "model_response", "full_trace",
    "raw_model_response", "model_output", "response_raw", "prompt",
    "traceback", "stacktrace", "stack_trace", "runtime", "capture_status", "capture_error_type",

    # Search, indexing & candidates internal state
    "candidate_count", "candidate_count_exact", "count_exact", "index_state", "index_coverage",
    "candidate_freshness", "stale_candidate_count", "index_revision",
    "lexical_total_matches", "lexical_count_exact", "lexical_priority",
    "lexical_candidate_source", "lexical_preprocessed_candidate_count", "query_expansion_applied",
    "source_validation", "stale_candidate_reasons",
    "rag_candidate_count", "rag_candidate_count_exact",
    "truncation_reasons", "confidence_basis",
    "admission", "review_consistency", "semantic_quality",
    "final_response_produced", "final_response_status", "advisory_only",
    "query_cache_hit", "requires_synthesis",

    # OS, low-level process, filesystem & durability internals
    "atime_ns", "mtime_ns", "windows_dacl", "xattrs", "directory_fsync_supported",
    "durability_warning", "process_tree_stopped", "registry_persisted", "tree_control_capability",
    "uptime_seconds", "log_chunks_dropped", "discarded_output_chars", "output_capture_unconfirmed",
    "whitespace_fallback_used",

    # Low-level cache states and hit/miss counters
    "failure_cache", "success_cache", "suppression_cache", "profile_cache",
    "coalesced_wait_timeouts", "coalesced_timeouts", "cache_decisions", "cache_domains",
    "fact_blob_hits", "parse_blob_hits", "preprocessed_hit", "preprocessed_query_hit_rate",
    "preprocessed_query_hits", "generation_cache_hit_rate", "generation_cache_hits",
    "l1_hits", "l2_hits", "persistent_hits", "runtime_hits", "runtime_misses",
    "cache_stats", "cache_outcomes", "cache_layer", "cache_layers", "cache_reuse_breakdown",
    "cache_hit_rate", "_lah_cache_origin", "cached_bytes",

    # Non-essential internal hashes
    "diff_sha256", "inventory_sha256", "current_sha256", "content_sha256",
    "payload_sha256", "reference_sha256", "target_sha256",

    # Scan, inventory, coverage & progress details
    "analysis_coverage", "scanned_paths", "scanned_bytes", "scanned_git_history",
    "eligible_files", "eligible_files_total", "eligible_trigrams", "orphan_trigrams_available",
    "metadata_scanned_files", "modules_scanned", "packages_scanned", "roots_scanned", "commits_scanned",
    "unscanned_file_count", "untracked_inventory_complete",
    "paths_complete", "parse_complete", "advisory_complete", "database_search_complete",
    "selection_complete", "stats_complete", "stat_summary", "triage_complete",
    "test_findings_count", "untriaged_high_severity_count", "coverage_scope",
    "matched_strategy", "index_available", "polyglot", "engine", "result_source", "search_mode",
    "syntax_error_count_truncated", "near_duplicates_skipped", "stop_reason",
    "git_history_status",

    # Token economics & financial estimations (unneeded by coding agents)
    "token_count_provenance", "token_savings_percent", "token_savings_breakdown", "savings_ratio",
    "savings_source", "input_savings_source", "output_savings_source",
    "compression_achievable_ratio", "original_chars", "skeleton_chars", "slice_chars",
    "outline_chars", "reduction_pct", "outline_verified",
    "slice_recommendations_estimated", "candidate_context_tokens_est", "original_estimated_tokens",
    "agent_protocol_tokens", "agent_protocol_tokens_est", "agent_tool_request_tokens_est", "agent_tool_response_tokens_est",
    "avoided_cloud_tokens", "gross_avoided_cloud_tokens", "gross_cloud_tokens_avoided_est",
    "gross_input_cloud_tokens_avoided_est", "gross_input_tokens_avoided", "gross_input_tokens_avoided_est",
    "gross_output_cloud_tokens_avoided_est", "gross_output_tokens_avoided", "gross_output_tokens_avoided_est",
    "cloud_cache_read_token_cost_usd_per_million", "cloud_cache_write_token_cost_usd_per_million",
    "cloud_input_token_cost_usd_per_million", "cloud_output_token_cost_usd_per_million",
    "cloud_token_overhead", "cloud_token_overhead_est",
    "estimated_input_savings_usd", "estimated_output_savings_usd", "estimated_savings_pricing_mode", "estimated_savings_usd",
    "tool_request_tokens", "tool_response_tokens", "tool_schema_tokens", "tool_schema_tokens_exposure_est",
    # Retain this explicitly modeled aggregate through the telemetry report only.
    "cloud_usage_scenario",
    "local_compute_tokens_avoided", "local_compute_tokens_avoided_est",
    "effective_context_tokens", "effective_prompt_budget_tokens",
    "largest_review_chunk_tokens", "review_chunk_token_budget",
    "tokens_per_second", "tokens_generated", "used_tokens", "total_tokens",
    "schema_token_reduction_verified",
    "net_after_schema_token_delta", "net_after_schema_token_delta_est",

    # Microsecond timings and hardware metrics
    "ttft_ms", "call_latency_ms", "db_wait_ms", "eval_duration_ns", "exec_ms", "fairness_wait_ms",
    "histogram_bucket_ceiling_ms", "latency_ms", "load_duration_ms", "load_duration_ns",
    "p50_duration_ms", "p95_duration_ms", "p99_duration_ms", "prompt_eval_duration_ns",
    "job_age_ms", "queue_age_ms", "queue_wait_ms", "avg_queue_wait_ms", "avg_ms", "serialization_ms", "service_ms",
    "throughput_per_second", "total_duration_ns", "wait_duration_ms", "wait_ms", "wall_ms",
    "foreground_idle_seconds", "idle_seconds", "idle_timeout_seconds", "idle_unload_seconds", "last_foreground_activity_ms",
    "cpu_utilization_pct", "gpu_utilization_pct", "igpu_utilization_pct", "npu_utilization_pct", "vram_used_pct",
    "vram_admission", "vram_admission_phase", "gpu_admission_state",

    # Candidate rejection and omitted lists
    "rejected_candidates", "rejected_candidates_truncated", "omitted_evidence", "omitted_files",
    "ingestion_reuse_rate", "scheduler_background_allowed",

    # Internal algorithm/heuristic formula explanations & analysis details
    "algorithm", "recency_half_life_days", "recency_weighting", "analysis",
    "bytes_read", "elapsed_seconds", "max_entries", "max_file_bytes",
    "excluded_dirs", "limits_hit", "indexed", "cache",
    "inventory_omissions_unknown", "scan_complete_within_scope", "dead_symbols",
    "max_files", "max_findings", "max_seconds", "max_total_bytes", "visited_entries", "max_depth",
    "trace_id",
})
# These fields are caller-owned documents, not Hub response metadata. Their keys
# can legitimately have names such as "debug" or "telemetry".
_DOCUMENT_FIELDS = frozenset({
    "value", "state_data", "metadata", "settings", "config", "schema", "inputSchema", "plan",
    "arguments", "receipt", "contract",
})

_STATUS_DETAIL_FIELDS = frozenset({
    "commands", "generation_cache", "semantic_cache", "repo_cache", "repo_snapshots",
    "code_index", "deterministic", "evidence_store", "lossless_router", "autotune",
    "circuit_breakers", "runtime_stats", "headless", "subagents", "learning", "recovery",
    "token_saving", "tool_agent", "http_concurrency", "hub_pid", "ollama_version",
    "global_diagnostic", "vram_telemetry", "vram_pressure", "context_budget_factor",
    "status_age_ms", "snapshot_cached", "snapshot_warming",
})


def configured_diagnostics_enabled() -> bool:
    """Resolve the dashboard setting for standalone hooks without probing hardware."""
    try:
        from .config import _configuration_paths
        config_path, defaults_path, runtime_path, _ = _configuration_paths()
        return detailed_diagnostics_enabled({
            "_config_path": str(config_path),
            "_defaults_path": str(defaults_path),
            "_runtime_override_path": str(runtime_path),
        })
    except (OSError, ValueError):
        return False


def detailed_diagnostics_enabled(config: dict[str, Any], *, store: Any = None) -> bool:
    """Use live server state, or re-read persisted settings in a separate MCP process.

    No cached true value survives a toggle/reset or unreadable settings file.
    This does not probe hardware, start a model or issue another HTTP request.
    """
    if store is not None:
        return getattr(store, "enabled", False) is True
    paths = [config.get(key) for key in ("_defaults_path", "_config_path", "_runtime_override_path")]
    telemetry_cfg = config.get("telemetry", {}) if isinstance(config, dict) else {}
    telemetry_mode = str(telemetry_cfg.get("mode") or "").strip().lower()
    enabled = telemetry_mode == "full"
    if not any(paths):
        return enabled
    # With a base config, reconstruct the boolean from the same overlay order
    # as load_config. A runtime-only fixture may use its supplied base value.
    if paths[0] or paths[1]:
        enabled = False
    try:
        for filename in paths:
            if not filename:
                continue
            try:
                with Path(filename).open("rb") as stream:
                    settings = tomllib.load(stream)
            except FileNotFoundError:
                continue
            telemetry = settings.get("telemetry", {})
            if isinstance(telemetry, dict) and "mode" in telemetry:
                mode = str(telemetry.get("mode") or "").strip().lower()
                enabled = mode == "full"
    except (OSError, ValueError, TypeError):
        return False
    return enabled


def agent_diagnostics_enabled(config: dict[str, Any], arguments: dict[str, Any] | None = None) -> bool:
    """Determine whether an agent response should include internal observations.

    By default, agent MCP responses are strictly sanitized to protect agent context.
    Background debug tracing operates independently under full telemetry mode
    and does not flood agent wire contexts.
    Detail is only emitted if explicitly requested via response_profile='debug'
    while full telemetry is active, or explicitly configured via
    [agent_output] detailed_diagnostics = true.
    """
    is_debug_profile = isinstance(arguments, dict) and str(arguments.get("response_profile") or "").strip().lower() == "debug"
    if isinstance(config, dict):
        if is_debug_profile and detailed_diagnostics_enabled(config):
            return True
        telemetry_cfg = config.get("telemetry", {})
        if (
            isinstance(telemetry_cfg, dict)
            and telemetry_cfg.get("agent_diagnostics") is True
            and detailed_diagnostics_enabled(config)
        ):
            return True
        agent_cfg = config.get("agent_output", {})
        if isinstance(agent_cfg, dict) and agent_cfg.get("detailed_diagnostics") is True:
            return True
    return False


def agent_response_budget_enabled(arguments: dict[str, Any] | None, diagnostics_enabled: bool) -> bool:
    if not diagnostics_enabled or not isinstance(arguments, dict):
        return False
    if str(arguments.get("response_profile") or "").strip().lower() == "debug":
        return True
    action = str(arguments.get("action") or "").strip().lower()
    extra_fields = arguments.get("extra_fields")
    return (
        action.startswith("task_")
        or action == "plan_list"
        or action == "context" and isinstance(extra_fields, (list, tuple, set))
        and "response_budget" in extra_fields
    )


def _relation_page(value: dict[str, Any]) -> bool:
    """Recognize a bounded, single-direction relation result, not a call graph."""
    keys = [(name, count) for name, count in (
        ("callers", "caller_count"), ("callees", "callee_count"),
        ("implementations", "implementations_count"),
    ) if isinstance(value.get(name), list)]
    if value.get("success") is not True or len(keys) != 1:
        return False
    list_key, count_key = keys[0]
    returned = len(value[list_key])
    return (all(type(value.get(field)) is int and value[field] == returned
                for field in (count_key, "count", "returned_count"))
            and type(value.get("offset")) is int and value["offset"] >= 0
            and type(value.get("limit")) is int and 1 <= value["limit"] <= 200
            and returned <= value["limit"])


def _relation_coverage(coverage: dict[str, Any]) -> dict[str, Any]:
    """Public relation provenance only; internal observations remain private."""
    result = {}
    for key in ("complete", "scan_complete", "index_available", "reindex_queued"):
        if key in coverage and (type(coverage[key]) is bool or key == "index_available" and coverage[key] is None):
            result[key] = coverage[key]
    for key in ("returned", "offset", "limit", "scanned_files", "skipped_files", "scanned_bytes"):
        if type(coverage.get(key)) is int and coverage[key] >= 0:
            result[key] = coverage[key]
    def label(value: Any) -> bool:
        return (isinstance(value, str) and 0 < len(value) <= 80 and value.isascii()
                and all(char.isalnum() or char == "_" for char in value))
    for key in ("scope", "resolution", "reason"):
        if label(coverage.get(key)):
            result[key] = coverage[key]
    for key in ("incomplete_reasons", "unsupported_languages"):
        values = coverage.get(key)
        if isinstance(values, list) and len(values) <= 32 and all(label(item) for item in values):
            result[key] = values
    return result


def project_agent_response(
    value: Any, *, enabled: bool, _aggregate: bool = False,
    extra_fields: Any = None, _top_level: bool = True, include_response_budget: bool | None = None,
    authorized_opencode_goal_binding: tuple[str, str, str, str, str] | None = None,
    _authorized_opencode_goal_task: dict[str, Any] | None = None,
    _coverage_payload: bool = False,
) -> Any:
    """Remove internal observations without changing outcomes or caller documents."""
    if isinstance(value, list):
        return [project_agent_response(item, enabled=enabled, _aggregate=_aggregate,
                                       extra_fields=extra_fields, _top_level=False,
                                       include_response_budget=include_response_budget,
                                       _coverage_payload=_coverage_payload) for item in value]
    if not isinstance(value, dict):
        return value
    if (
        _top_level and not enabled and not _aggregate
        and type(authorized_opencode_goal_binding) is tuple
        and len(authorized_opencode_goal_binding) == 5
    ):
        action, root, task_id, session_id, actor = authorized_opencode_goal_binding
        task = value.get("task")
        context = task.get("context") if isinstance(task, dict) else None
        if (
            isinstance(action, str) and action in {"get", "checkpoint"}
            and all(isinstance(part, str) and part and part == part.strip() and "\x00" not in part
                    for part in (root, task_id, session_id, actor))
            and value.get("success") is True
            and isinstance(task, dict)
            and task.get("task_id") == task_id
            and task.get("repo_root") == root
            and task.get("owner") == actor
            and isinstance(context, dict)
            and context.get("session_id") == session_id
        ):
            _authorized_opencode_goal_task = task
    budget = value.get("response_budget")
    if isinstance(budget, dict) and budget.get("truncated") is True and value.get("truncated") is not True:
        value = {**value, "truncated": True}
    recovery_metadata = (
        value.get("outcome_unknown") is True
        or value.get("cleanup_unconfirmed") is True
        or value.get("in_progress") is True
        or value.get("_lah_partial_response") is True
        or value.get("partial") is True
        or value.get("timed_out") is True
        or value.get("operation_not_started") is True
        or value.get("error_code") == "response_budget_too_small"
        or (isinstance(budget, dict) and budget.get("rejected") is True)
        or bool(value.get("task_context_artifact_id"))
    )
    requested_extra = set(extra_fields) if isinstance(extra_fields, (set, list, tuple)) else set()
    projected = {}
    for key, item in value.items():
        if (_top_level and key == "response_budget"
                and not (enabled if include_response_budget is None else include_response_budget)):
            if isinstance(item, dict):
                if item.get("truncated") is True:
                    projected.setdefault("truncated", True)
                required_tokens = item.get("required_tokens")
                if type(required_tokens) is int and required_tokens >= 0 and (
                    item.get("truncated") is True or item.get("rejected") is True
                    or value.get("error_code") == "response_budget_too_small"
                ):
                    projected.setdefault("required_tokens", required_tokens)
            continue
        if key == "request_id" and (
            type(item) is not str or not item or len(item) > 256
            or any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in item)
        ):
            continue
        # Private accounting is consumed by telemetry, never part of the wire.
        if key == "_token_accounting":
            continue
        if not enabled and key == "routing":
            if "routing" not in requested_extra or not isinstance(item, dict):
                continue
            handoff = item.get("semantic_handoff")
            if (
                not isinstance(handoff, dict)
                or handoff.get("required") is not False
                or handoff.get("advisory") is not True
                or handoff.get("tool") != "local_ai_task"
                or not isinstance(handoff.get("actions"), list)
                or any(action not in {"delegate", "explore", "reason", "review", "second_opinion", "compress"} for action in handoff["actions"])
            ):
                continue
            safe_handoff = {
                name: handoff[name]
                for name in ("required", "advisory", "tool", "actions", "bypass_tool", "bypass_action", "purpose")
                if name in handoff and isinstance(handoff[name], (bool, str, list))
            }
            item = {"semantic_handoff": safe_handoff}
        aggregate_metric = _aggregate and key in {
            "cache_hits", "cache_layers", "coalesced_waiters", "net_cloud_token_delta_est", "token_efficiency",
            "p50_duration_ms", "p95_duration_ms", "p99_duration_ms", "cloud_usage_scenario",
        }
        if not enabled and ((key in _DETAIL_FIELDS and not aggregate_metric and key not in {"routing", "response_budget"}
                             and not (_coverage_payload and key in {"scan_complete_within_scope", "inventory_omissions_unknown"}))
                            or (str(key).startswith("_") and key not in _DOCUMENT_FIELDS)
                            or (key == "diagnostics" and isinstance(item, dict))):
            if (_top_level and ((key == "total_tokens" and type(item) is int and item >= 0)
                    or (key == "token_count_provenance" and isinstance(item, dict))
                    or (key == "slice_recommendations_estimated" and type(item) is bool))
                    and isinstance(value.get("file_breakdown"), list)
                    and isinstance(value.get("token_count_provenance"), dict)
                    and value["token_count_provenance"].get("scope") == "sum_of_decoded_file_counts"):
                # Context-budget totals are requested results, not diagnostic accounting.
                pass
            elif (_top_level and key in requested_extra
                  and key in {"diff_sha256", "stats_complete", "paths_complete"}):
                # Git diff identity and completeness are part of the requested result.
                pass
            elif key == "request_id" and (recovery_metadata or key in requested_extra):
                pass
            elif key == "selection_complete" and item is False:
                pass
            elif key in {"review_scope_complete", "untracked_inventory_complete", "untracked_files_excluded"} and value.get("review_scope_complete") is False:
                if key == "untracked_inventory_complete" and type(item) is not bool:
                    continue
                if key == "untracked_files_excluded" and (
                    not isinstance(item, list) or any(not isinstance(path, str) for path in item)
                ):
                    continue
            elif key == "stop_reason" and bool(item):
                pass
            elif key in {"review_consistency", "semantic_quality"} and isinstance(item, dict) and item.get("usable") is False:
                pass
            elif key == "advisory_only" and bool(item):
                pass
            elif key == "untracked_files_excluded" and value.get("review_scope_complete") is False:
                pass
            else:
                continue
        if not enabled and key in {"bypass_reason", "quality_warning"} and item is None:
            continue
        if not enabled and key in {"skipped_files", "skipped_directories", "parse_error_count", "read_error_count", "syntax_error_count"} and (item == 0 or not item):
            continue
        if not enabled and key == "read_errors" and (item == 0 or not item):
            continue
        if not enabled and key in {"degradation_reason", "fallback_from"} and not item:
            continue
        if (not enabled and _top_level and key == "coverage" and isinstance(item, dict)
                and value.get("success") is True and type(value.get("total_endpoints")) is int
                and isinstance(value.get("endpoints"), list)
                and type(value.get("coverage_complete")) is bool
                and item.get("complete") is value["coverage_complete"]
                and item.get("scope") in {"authoritative_registry", "supported_static_route_sources"}):
            # Static API extraction coverage is a bounded public observation,
            # including known zero skipped files/directories, not telemetry.
            public = {"scope": item["scope"], "complete": item["complete"]}
            for field in ("files_read", "skipped_files", "skipped_directories"):
                if type(item.get(field)) is int and item[field] >= 0:
                    public[field] = item[field]
            reasons = item.get("incomplete_reasons")
            if isinstance(reasons, list) and len(reasons) <= 16 and all(
                isinstance(reason, str) and reason in {
                    "source_outside_scope", "repository_identity_changed", "linked_source_skipped",
                    "non_directory_source_component", "non_regular_source_skipped", "source_identity_unavailable",
                    "source_byte_limit", "source_identity_changed", "binary_source_skipped", "source_unavailable",
                    "static_spec_missing_or_invalid_paths", "source_parse_error", "directory_unavailable",
                    "linked_or_non_directory_skipped",
                } for reason in reasons
            ):
                public["incomplete_reasons"] = reasons
            projected[key] = public
            continue
        if not enabled and key == "coverage" and isinstance(item, dict) and "limit" in value and "returned_count" in value and "matched_terms" not in item:
            if _top_level and _relation_page(value):
                # Scope and incomplete scan provenance qualify the returned
                # relation rows. They are not optional debugging details.
                projected[key] = _relation_coverage(item)
            continue
        if not enabled and key == "truncation" and isinstance(item, dict) and "truncated" in value and "candidate_cap" not in item:
            continue
        if not enabled and key == "freshness" and isinstance(item, dict) and item.get("status") in {"not_checked", "fresh"} and not item.get("stale_paths") and not item.get("unknown_paths") and value.get("error_code") != "declaration_not_found":
            continue
        if not enabled and key == "diagnostics" and isinstance(item, list):
            item = [entry for entry in item if isinstance(entry, dict) and entry.get("message")
                    and any(field in entry for field in ("path", "file", "field", "severity", "range", "uri", "code", "source"))]
            if not item:
                continue
        if not enabled and key == "pipeline" and isinstance(item, dict) and "stages" in item:
            # Retrieval stages are observations; failure/degradation flags still
            # inform the agent. A user-requested pipeline's results stay intact.
            item = {name: field for name, field in item.items()
                    if name not in {"stages", "ollama_calls", "mode"}}
            if not item:
                continue
        if not enabled and key == "results" and isinstance(item, list):
            clean_results = []
            for entry in item:
                if isinstance(entry, dict):
                    res = {k: v for k, v in entry.items() if k not in {"sources", "result_source", "score"}}
                    # Result text is caller evidence. Leave clipping to the response
                    # budget so multiline snippets survive repeated diagnostic filters.
                    clean_results.append(res)
                else:
                    clean_results.append(entry)
            item = clean_results
        if not enabled and key == "symbols" and isinstance(item, list):
            item = [
                {k: v for k, v in entry.items() if k != "score"}
                if isinstance(entry, dict) else entry
                for entry in item
            ]
        if not enabled and key == "evidence" and isinstance(item, list):
            item = [
                {k: v for k, v in entry.items() if k != "file_sha256" and not (k == "source_verified" and v is False)}
                if isinstance(entry, dict) else entry
                for entry in item
            ]
        if not enabled and key == "records" and isinstance(item, list):
            clean_records = []
            for entry in item:
                if isinstance(entry, dict):
                    clean = {k: v for k, v in entry.items() if k not in {
                        "created_at", "updated_at", "expires_at", "sensitivity"
                    }}
                    prov = clean.get("provenance")
                    if prov == {} or (isinstance(prov, dict) and not prov.get("evidence_ids")):
                        clean.pop("provenance", None)
                    if isinstance(clean.get("evidence_ids"), list) and not clean["evidence_ids"]:
                        clean.pop("evidence_ids", None)
                    clean_records.append(clean)
                else:
                    clean_records.append(entry)
            item = clean_records
        if not enabled and key == "heartbeat_expires_at":
            continue
        if not enabled and key == "lease_id" and (item == "" or item is None):
            continue
        if not enabled and key == "instruction" and isinstance(item, str) and item.startswith("Memory is advisory"):
            continue
        if not enabled and key == "warnings" and isinstance(item, list) and not item:
            continue
        if not enabled and key == "context" and isinstance(item, dict):
            clean_ctx = {k: v for k, v in item.items() if v not in ("", None, {}, [])}
            if not clean_ctx:
                continue
            item = clean_ctx
        if not enabled and key == "items" and isinstance(item, list):
            item = [
                {k: v for k, v in entry.items() if k not in {"origin", "version", "validity"} and not (k == "volatile" and v is False) and not (k == "provenance" and v == {})}
                if isinstance(entry, dict) else entry
                for entry in item
            ]
        if not enabled and key == "total_matches" and (item is None or item == 0) and ("has_more" in value or "returned_count" in value):
            continue
        if not enabled and key == "context_pack" and "adaptive_context_pack" in value:
            continue
        if not enabled and key == "deterministic" and isinstance(item, dict) and "context" in value and isinstance(value["context"], str):
            continue
        if not enabled and key == "warnings" and isinstance(item, list):
            clean_warnings = []
            for entry in item:
                if isinstance(entry, dict):
                    w = dict(entry)
                    if isinstance(w.get("affected_paths"), list):
                        w["affected_paths"] = list(dict.fromkeys(w["affected_paths"]))
                    clean_warnings.append(w)
                else:
                    clean_warnings.append(entry)
            item = clean_warnings
        if not enabled and key == "state_data" and isinstance(item, dict):
            # Scope and portable ancestry are server-managed task identities,
            # required by scoped reads and handoff re-export without diagnostics.
            record = item.get("_opencode_goal")
            item = {k: v for k, v in item.items()
                    if not str(k).startswith("_") or k in {"_agent_task_scope", "_portable_attempt"}}
            if (
                _authorized_opencode_goal_task is not None
                and value is _authorized_opencode_goal_task.get("checkpoint")
            ):
                state = record.get("state") if isinstance(record, dict) else None
                contract = _authorized_opencode_goal_task.get("contract")
                criteria = contract.get("acceptance_criteria") if isinstance(contract, dict) else None
                if (
                    isinstance(record, dict)
                    and type(record.get("version")) is int
                    and record["version"] == 1
                    and type(record.get("revision")) is int
                    and record["revision"] >= 0
                    and isinstance(state, dict)
                    and isinstance(contract, dict)
                    and state.get("taskId") == _authorized_opencode_goal_task.get("task_id")
                    and state.get("root") == _authorized_opencode_goal_task.get("repo_root")
                    and state.get("goal") == contract.get("goal")
                    and isinstance(criteria, list)
                    and state.get("criteria") == criteria
                ):
                    item["_opencode_goal"] = copy.deepcopy(record)
            # Memory snapshots are canonical task inputs. Their instruction,
            # provenance and empty fields are part of the contract and must
            # survive response projection unchanged.
        projected[key] = (
            item if key in _DOCUMENT_FIELDS else project_agent_response(
                item, enabled=enabled, _aggregate=_aggregate, _top_level=False,
                extra_fields=extra_fields if key == "requests" else None,
                _coverage_payload=_coverage_payload or key == "coverage",
                _authorized_opencode_goal_task=(
                    _authorized_opencode_goal_task
                    if not _top_level or key == "task" and item is _authorized_opencode_goal_task
                    else None
                ),
            )
        )
    if (
        _top_level and not enabled and not _aggregate
        and type(value.get("success")) is bool
        and value.get("search_mode") in ("lexical", "rag", "hybrid")
        and isinstance(value.get("results"), list)
    ):
        # Search source and count certainty qualify the results. Preserve these
        # bounded protocol fields through repeated HTTP response projection.
        sources = {"lexical", "rag", "hybrid", "lexical_fallback", "rag_fallback"}
        projected["search_mode"] = value["search_mode"]
        if isinstance(value.get("result_source"), str) and value["result_source"] in sources:
            projected["result_source"] = value["result_source"]
        if "count_exact" in value and type(value["count_exact"]) is bool:
            projected["count_exact"] = value["count_exact"]
        if "total_matches" in value and (
            value["total_matches"] is None or type(value["total_matches"]) is int and value["total_matches"] >= 0
        ):
            projected["total_matches"] = value["total_matches"]
        shown = projected.get("results")
        if isinstance(shown, list) and len(shown) == len(value["results"]):
            for original, result in zip(value["results"], shown):
                if not isinstance(original, dict) or not isinstance(result, dict):
                    continue
                source = original.get("result_source")
                if isinstance(source, str) and source in sources:
                    result["result_source"] = source
                source_list = original.get("sources")
                if isinstance(source_list, list) and len(source_list) <= 2 and all(
                    isinstance(source, str) and source in {"lexical", "rag"} for source in source_list
                ):
                    result["sources"] = list(source_list)
    return projected


def project_wait_event_response(value: Any, *, enabled: bool, **kwargs: Any) -> Any:
    """Preserve the caller's event payload independently of diagnostic keys."""
    projected = project_agent_response(value, enabled=enabled, **kwargs)
    if isinstance(value, dict) and isinstance(projected, dict) and value.get("success") is True:
        if "message" in value:
            projected["message"] = copy.deepcopy(value["message"])
        event, shown = value.get("event"), projected.get("event")
        if isinstance(event, dict) and isinstance(shown, dict):
            for field in ("payload", "message"):
                if field in event:
                    shown[field] = copy.deepcopy(event[field])
    return projected


def project_pubsub_poll_response(value: Any, *, enabled: bool, **kwargs: Any) -> Any:
    """Keep caller-authored message payloads while filtering envelope diagnostics."""
    projected = project_agent_response(value, enabled=enabled, **kwargs)
    if not isinstance(value, dict) or not isinstance(projected, dict) or value.get("success") is not True:
        return projected
    source, result = value.get("messages"), projected.get("messages")
    if not isinstance(source, list) or not isinstance(result, list) or len(source) != len(result):
        return projected
    for original, shown in zip(source, result):
        if isinstance(original, dict) and isinstance(shown, dict) and "payload" in original:
            shown["payload"] = copy.deepcopy(original["payload"])
    return projected


def project_aggregate_response(value: Any, *, enabled: bool, **kwargs: Any) -> Any:
    """Aggregate counts stay available; report detail has no filter exemption."""
    if not enabled and isinstance(value, dict):
        value = {key: item for key, item in value.items() if key not in {
            "runtime_snapshots", "error_messages", "error_fingerprints", "error_fingerprints_page",
            "payloads", "hotspots", "evaluation",
        }}
        # Report envelopes are explicit, so caller-owned documents in other
        # endpoints are never treated as operator reports.
        for key in ("report", "metrics"):
            if isinstance(value.get(key), dict):
                value[key] = project_aggregate_response(value[key], enabled=False)
    return project_agent_response(value, enabled=enabled, _aggregate=True, **kwargs)


def scheduler_activity_stale(snapshot: dict[str, Any]) -> bool:
    """Check original provenance before compact projection removes probe details."""
    scheduler = snapshot.get("scheduler")
    dependencies = snapshot.get("dependency_status")
    probe = dependencies.get("scheduler") if isinstance(dependencies, dict) else None
    return (
        snapshot.get("snapshot_stale") is True or snapshot.get("hub_online") is False
        or (isinstance(probe, dict) and (probe.get("stale") is True or probe.get("degraded") is True))
        or (isinstance(scheduler, dict) and (
            scheduler.get("stale") is True or scheduler.get("degraded") is True
            or scheduler.get("success") is False or scheduler.get("enabled") is False
        ))
    )


def mark_stale_gpu_admission(snapshot: dict[str, Any]) -> None:
    """Clear stale admission claims without mutating a shared scheduler probe."""
    if not scheduler_activity_stale(snapshot):
        return
    if "gpu_admission_state" in snapshot:
        snapshot["gpu_admission_state"] = "unknown"


def project_status_response(value: Any, *, enabled: bool, **kwargs: Any) -> Any:
    """Keep operational health; component internals are opt-in detail."""
    if isinstance(value, dict):
        value = dict(value)
        mark_stale_gpu_admission(value)
        if scheduler_activity_stale(value):
            # Keep raw cached probes as last-known observations; only their
            # public projection must not describe stale admission as current.
            scheduler = value.get("scheduler")
            if isinstance(scheduler, dict) and scheduler:
                scheduler = {**scheduler, "stale": True}
                if "gpu_admission_state" in scheduler:
                    scheduler["gpu_admission_state"] = "unknown"
                scheduler.pop("capacity_sharing_active", None)
                value["scheduler"] = scheduler
            value.pop("capacity_sharing_active", None)
            value.pop("gpu_capacity_hint", None)
    projected = project_agent_response(value, enabled=enabled, **kwargs)
    if not isinstance(projected, dict):
        return projected
    if not enabled and isinstance(projected.get("dependency_status"), dict):
        def compact_dependency_status(item: dict[str, Any]) -> dict[str, Any]:
            safe: dict[str, Any] = {}
            for name, status in item.items():
                if not isinstance(status, dict):
                    continue
                degraded = status.get("degraded")
                if type(degraded) is bool:
                    safe[name] = {"degraded": degraded}
                    continue
                nested = compact_dependency_status(status)
                if nested:
                    safe[name] = nested
            return safe

        projected["dependency_status"] = compact_dependency_status(projected["dependency_status"])
    if isinstance(value, dict):
        raw_observability = value.get("observability")
        safe_observability = projected.get("observability")
        if isinstance(raw_observability, dict) and isinstance(safe_observability, dict):
            for name in ("active_requests", "recent_http"):
                raw_rows = raw_observability.get(name)
                safe_rows = safe_observability.get(name)
                if not isinstance(raw_rows, list) or not isinstance(safe_rows, list) or len(raw_rows) != len(safe_rows):
                    continue
                for raw, safe in zip(raw_rows, safe_rows):
                    request_id = raw.get("request_id") if isinstance(raw, dict) else None
                    if not isinstance(safe, dict):
                        continue
                    # A full-length ID is safe only when live telemetry proves it was unchanged.
                    valid = (isinstance(request_id, str) and bool(request_id)
                             and len(request_id) <= 96
                             and (len(request_id) < 96 or (name == "active_requests" and raw.get("request_id_exact") is True))
                             and (name != "active_requests" or raw.get("request_id_exact") is True)
                             and not any(marker in request_id.casefold() for marker in ("<token>", "<path>", "<redacted>", "[redacted]"))
                             and not any(ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F for c in request_id))
                    if name == "recent_http":
                        from .trace_references import valid_debug_trace_id

                        trace_ref = raw.get("debug_trace_id") if isinstance(raw, dict) else None
                        safe["debug_trace_id"] = trace_ref if valid_debug_trace_id(trace_ref) else None
                    if valid and not enabled and name == "active_requests":
                        safe["request_id"] = request_id
                    elif not valid:
                        safe.pop("request_id", None)
    if enabled:
        return projected
    for field in _STATUS_DETAIL_FIELDS:
        projected.pop(field, None)
    if isinstance(value, dict):
        # Snapshot provenance is operational evidence even on healthy responses.
        for field in ("snapshot_cached", "snapshot_stale"):
            if field in value and (type(value[field]) is bool or value[field] is None):
                projected[field] = value[field]
        if "status_age_ms" in value:
            age = value["status_age_ms"]
            if age is None or (type(age) is int and age >= 0):
                projected["status_age_ms"] = age
        # These compact values are already sanitized by local_ai_status and are
        # operational health, even though their names are also used by internal
        # diagnostic payloads elsewhere.
        gpu_state = value.get("gpu_admission_state")
        if "gpu_admission_state" not in value and isinstance(value.get("scheduler"), dict):
            gpu_state = value["scheduler"].get("gpu_admission_state")
        if scheduler_activity_stale(value):
            gpu_state = "unknown"
        if isinstance(gpu_state, str) and gpu_state in {
            "available", "external_reservation", "background_lease",
            "preparing_model", "inference_active", "outcome_unknown", "unknown",
        }:
            projected["gpu_admission_state"] = gpu_state
        pressure = value.get("vram_pressure")
        if isinstance(pressure, str) and pressure in {"nominal", "moderate", "high", "critical", "unknown"}:
            projected["vram_pressure"] = pressure
        telemetry = value.get("vram_telemetry")
        if isinstance(telemetry, dict):
            error = telemetry.get("error")
            projected["vram_telemetry"] = {
                "available": telemetry.get("available") if type(telemetry.get("available")) is bool else None,
                "error": error if isinstance(error, str) and error in {
                    "sample_failed", "sample_wait_timeout", "sample_pending",
                    "sample_start_failed", "sample_invalid", "sample_unavailable",
                } else None,
                **{
                    key: telemetry.get(key) if type(telemetry.get(key)) is bool else None
                    for key in ("sampling", "stale", "wait_timed_out")
                },
            }
    dependencies = projected.get("dependency_status")
    if isinstance(dependencies, dict):
        operational = {"degraded", "status", "error", "error_type", "stale", "retryable", "available"}
        def _filter_dep(status: dict[str, Any]) -> dict[str, Any]:
            res = {key: item for key, item in status.items() if key in operational}
            if status.get("status") == "timeout" or status.get("error") == "timeout":
                if "deadline_ms" in status:
                    res["deadline_ms"] = status["deadline_ms"]
            return res

        projected["dependency_status"] = {
            name: _filter_dep(status) if isinstance(status, dict) else status
            for name, status in dependencies.items()
        }
    capabilities = projected.get("capabilities")
    if isinstance(capabilities, dict):
        projected["capabilities"] = {
            name: {
                k: v for k, v in cap.items()
                if not (k == "reason" and v is None)
                and not (k == "provider_readiness" and v == "not_checked")
                and k != "feature_gate"
                and not (k == "minimum_profile" and cap.get("available") is True)
            } if isinstance(cap, dict) else cap
            for name, cap in capabilities.items()
        }
    return projected
