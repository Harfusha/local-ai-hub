from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .search_page_metadata import exact_search_metadata


def _shorter_business_pages(draft: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Reduce an already paged HTTP draft without rebasing its absolute cursor."""
    page = draft.get("claim_page")
    groups = ("rules", "processes", "entities", "relationships")
    if (not isinstance(page, dict) or not page.get("revision")
            or type(page.get("offset")) is not int
            or not all(isinstance(draft.get(key), list) for key in (*groups, "evidence"))):
        return

    graph_kinds = [kind for kind in ("sql", "python", "javascript", "csharp", "rust", "go", "php")
                   if isinstance(draft.get(f"{kind}_graph"), dict)]
    graph_kind = (graph_kinds[0] if len(graph_kinds) == 1
                  and draft.get("status") == "source_candidates"
                  and draft.get("generation_method") == "source_candidates"
                  and draft.get("epistemic_class") == "source_observation" else None)

    def next_query(offset: int) -> str:
        if type(page.get("source_page")) is int and isinstance(page.get("catalog_revision"), str):
            return (f"business logic source claims {page['source_page']} {offset} "
                    f"{page['catalog_revision']} {page['revision']}")
        if graph_kind is not None:
            action = "graph" if graph_kind == "sql" else "calls"
            return f"business logic {graph_kind} {action} page {offset} {page['revision']}"
        return f"business logic draft page {offset} {page['revision']}"

    if page.get("kind") == "observations" and not any(draft[key] for key in groups):
        evidence = draft["evidence"]
        if len(evidence) == page.get("count"):
            for count in range(len(evidence) - 1, 0, -1):
                omitted = dict(draft.get("omitted_counts", {}))
                omitted["evidence"] = omitted.get("evidence", 0) + len(evidence) - count
                yield {**draft, "evidence": evidence[:count], "response_truncated": True,
                       "omitted_counts": omitted, "claim_page": {**page, "count": count},
                       "next_query": next_query(page['offset'] + count)}
        return
    claims = [(group, item) for group in groups for item in draft[group]]
    if not claims or len(claims) != page.get("count") or any(
        not isinstance(item, dict) or not isinstance(item.get("evidence_ids"), list)
        for _, item in claims
    ):
        return
    reduced = {**draft, "response_truncated": True}
    omitted = dict(draft.get("omitted_counts", {}))
    for count in range(len(claims), 0, -1):
        if count == len(claims):
            if not (draft.get("summary") or draft.get("summary_evidence_ids")):
                continue
            reduced.update(summary="", summary_omitted=True, summary_evidence_ids=[])
        else:
            group = claims[count][0]
            reduced[group] = reduced[group][:-1]
            omitted[group] = omitted.get(group, 0) + 1
            reduced["omitted_counts"] = omitted.copy()
            reduced["claim_page"] = {**page, "count": count}
            reduced["next_query"] = next_query(page['offset'] + count)
        ids = {ref for _, item in claims[:count] for ref in item["evidence_ids"] if isinstance(ref, str)}
        reduced["evidence"] = [item for item in draft["evidence"] if isinstance(item, dict) and item.get("id") in ids]
        yield reduced.copy()


def _scoped_preprocess_summary(status: dict[str, Any]) -> dict[str, Any]:
    """Retain the public state and recovery decision without including raw project stats."""
    fields = (
        "root", "workspace", "root_available", "status", "index_status", "phase",
        "paused", "waiting", "error_class", "error_code", "failure_details", "recovery_action",
        "retry_in_seconds", "waiting_reason", "updated_at", "content_state",
        "content_ready", "files", "hashed_files", "file_cards", "rag_files",
        "rag_coverage_state", "rag_vector_coverage_state", "overall_progress_pct",
        "phase_progress_measured", "status_read_complete", "inventory_size_gap",
    )
    summary = {k: status[k] for k in (
        "success", "enabled", "paused", "request_id", "snapshot_at", "degraded",
        "stale", "status_read_complete", "rag_coverage_deferred",
    ) if k in status}
    summary.update(partial=True, truncated=True, complete=False)
    summary["projects"] = [{k: row[k] for k in fields if k in row} for row in status["projects"]]
    return summary


def _compact(
    value: Any, task_kind: str = "general", extra_fields: list[str] | None = None,
    *, page_key: str | None = None, identity: dict[str, Any] | None = None,
) -> Any:
    # Capture measured savings before the projector intentionally removes internal
    # token_saving/runtime fields. Private accounting metadata is stripped by the
    # instrumented MCP boundary and never enters agent context.
    from . import mcp_server as services_module
    if extra_fields is None:
        extra_fields = services_module._CURRENT_EXTRA_FIELDS.get()
    options = services_module._CURRENT_RESPONSE_OPTIONS.get()
    if options.get("tool") == "local_ai_repo" and options.get("action") == "generate_mocks":
        extra_fields = list(dict.fromkeys([*(extra_fields or ()), "mock_code", "fixture_code", "kind", "language", "methods"]))
    if options.get("tool") == "local_ai_repo" and options.get("action") == "generate_tests_for_diff":
        extra_fields = list(dict.fromkeys([*(extra_fields or ()), "test_skeleton", "framework",
                                           "complete", "requires_review", "source_truncated", "test_code_format"]))
    if options.get("tool") == "local_ai_repo" and options.get("action") == "generate_tests":
        extra_fields = list(dict.fromkeys([*(extra_fields or ()), "test_code", "framework",
                                           "complete", "requires_review", "method"]))
    if task_kind == "command":
        extra_fields = list(dict.fromkeys([
            *(extra_fields or ()), "cache_hit", "coalesced", "output_recovery",
            *(("classification",) if options.get("action") == "classify" else ()),
        ]))
    memory_projection = (
        services_module._task_memory_projection(value) if task_kind == "task_memory" else None
    )
    if (memory_projection is None and task_kind == "task_memory"
            and isinstance(value, dict) and value.get("success") is True
            and (isinstance(value.get("task"), dict) or isinstance(value.get("tasks"), list))):
        # Generic compaction removes meaningful empty checkpoint fields. Keep
        # task responses intact and sanitized even when no memory is attached;
        # the MCP boundary still enforces the full wire budget.
        memory_projection = services_module._task_private_state_projection(value)
    if memory_projection is not None:
        # The MCP boundary below owns the *wire* budget, including both text
        # and structuredContent. Generic status/pointer clipping loses memory.
        _requested, profile, reuse_key, enabled = services_module._response_budget(task_kind, options)
        if enabled:
            repeated, previous = services_module._reuse_state(reuse_key, memory_projection, task_kind=task_kind)
            if profile == "delta" and previous is not None and not repeated:
                current = memory_projection
                memory_projection = services_module.delta_response(previous, current, result_id=services_module.result_id(current))
                for key in ("task", "task_id", "context_id", "request_id", "attempt_fence"):
                    if key in current:
                        memory_projection[key] = current[key]
                # Carry the authoritative task once, also when memory did not
                # change; a delta must not require a separate memory_find.
                for section in ("changed", "added"):
                    memory_projection["delta"][section].pop("task", None)
            elif repeated:
                memory_projection["reused"] = True
                if profile == "delta":
                    memory_projection["unchanged"] = True
                    if isinstance(value.get("task"), dict):
                        memory_projection["task"] = services_module._task_private_state_projection(
                            {"task": value["task"]}
                        )["task"]
                        memory_projection.setdefault(
                            "task_id", memory_projection["task"].get("task_id")
                        )
        projected_memory = services_module.account_projection(value, memory_projection)
        services_module._restore_checkpoint_projection_fields(value, projected_memory)
        return services_module._normalize_task_memory_response(projected_memory)
    raw_value = value
    tool, action = options.get("tool"), options.get("action")
    arguments = options.get("arguments")
    scoped_git_status = (tool == "local_ai_repo" and action == "git_status"
                         and isinstance(arguments, dict) and bool(arguments.get("path")))
    if tool == "local_ai_task" and action == "vision" and isinstance(raw_value, dict):
        # HTTP vision normalizes its own error envelope, but MCP can be hosted
        # against another compatible server. Keep optional detail from turning
        # a successful result into an output-contract failure at this boundary.
        from .vision_contracts import normalize_vision_error_envelope
        raw_value = normalize_vision_error_envelope(raw_value)
        value = raw_value
    # Some successful HTTP handlers encode an empty optional error field as
    # JSON null. The public MCP envelope makes `error` optional and string-only;
    # omit that empty success field instead of rejecting an otherwise valid
    # result. Malformed non-null errors and all failure envelopes remain
    # subject to strict output validation.
    if isinstance(raw_value, dict) and raw_value.get("success") is True and raw_value.get("error") is None:
        raw_value = {key: item for key, item in raw_value.items() if key != "error"}
        value = raw_value
    # Reject malformed envelopes before compaction can discard correlation data.
    if tool == "local_ai_repo" and action == "code_index" and isinstance(raw_value, dict):
        error = services_module.validate_operation_output(tool, action, raw_value)
        if error is not None:
            failure = {"success": False, "status_code": 502, "terminal": True, "retryable": False,
                       "error": f"MCP output contract failed: {error}", "failure_kind": "output_contract_violation"}
            if isinstance(raw_value, dict) and isinstance(raw_value.get("request_id"), str):
                failure["request_id"] = raw_value["request_id"][:160]
            return failure
    from .mcp_response_budget import EVIDENCE_PAGE_FIELDS, is_evidence_page
    from .structural_page_contract import (
        STRUCTURAL_PAGE_FIELDS, invalid_structural_page, is_structural_page, valid_structural_page,
    )
    if is_structural_page(raw_value, tool, action):
        # No client-side truncation: only the scanner knows which file/match
        # offsets correspond to every returned result.
        if not valid_structural_page(raw_value):
            return invalid_structural_page()
        page = {key: raw_value[key] for key in STRUCTURAL_PAGE_FIELDS}
        if isinstance(raw_value.get("request_id"), str):
            page["request_id"] = raw_value["request_id"]
        return services_module._normalize_deterministic(services_module.account_projection(raw_value, page))
    if task_kind == "artifact" and is_evidence_page(raw_value, tool, action):
        # The outer MCP wire fitter owns the dual-channel quota. Do not lose
        # provenance or silently shorten individual requested slices here.
        page = {key: raw_value[key] for key in EVIDENCE_PAGE_FIELDS if key in raw_value}
        if isinstance(raw_value.get("request_id"), str):
            page["request_id"] = raw_value["request_id"]
        return services_module._normalize_deterministic(services_module.account_projection(raw_value, page))
    exact_artifact_text = None
    exact_artifact_slices = None
    exact_source_page = None
    exact_source_text = None
    if (
        task_kind == "artifact" and isinstance(raw_value, dict)
        and raw_value.get("action") == "source" and isinstance(raw_value.get("text"), str)
    ):
        from .source_slice import source_page_char_limit, source_page_prefix

        exact_source_page = raw_value
        exact_source_text = raw_value["text"]
        requested, _profile, _reuse_key, _enabled = services_module._response_budget(task_kind, options)
        page_limit = source_page_char_limit(requested, services_module.MAX_TEXT)
        if len(raw_value["text"]) > page_limit:
            raw_value = {**raw_value, **source_page_prefix(exact_source_page, page_limit), "partial": True}
    artifact_page = (
        task_kind == "artifact"
        and isinstance(raw_value, dict)
        and raw_value.get("success") is True
        and isinstance(raw_value.get("artifact_id"), str)
        and isinstance(raw_value.get("offset"), int)
        and isinstance(raw_value.get("text"), str)
    )
    if task_kind == "artifact" and isinstance(raw_value, dict) and isinstance(raw_value.get("slices"), list):
        requested, _profile, _reuse_key, _enabled = services_module._response_budget(task_kind, options)
        if len(raw_value["slices"]) > 1 and requested < 1024:
            char_limit = max(1, requested // (8 * len(raw_value["slices"])))
            raw_value = dict(raw_value)
            raw_value["slices"] = [
                {**{key: part for key, part in item.items() if key != "text"},
                 "text": item["text"][:char_limit]}
                for item in raw_value["slices"]
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            ]
            raw_value.update(partial=True, truncated=True, budget_limited=True)
    if artifact_page:
        requested, _profile, _reuse_key, _enabled = services_module._response_budget(task_kind, options)
        page_limit = min(services_module.MAX_TEXT, max(1, requested // 4))
        if len(raw_value["text"]) > page_limit:
            raw_value = dict(raw_value)
            raw_value["text"] = raw_value["text"][:page_limit]
            raw_value["next_offset"] = raw_value["offset"] + page_limit
            if "has_more" in raw_value:
                raw_value["has_more"] = True
            raw_value["partial"] = True
            raw_value["truncated"] = True
            raw_value["complete"] = False
        exact_artifact_text = raw_value["text"]
    if task_kind == "artifact" and isinstance(raw_value, dict) and isinstance(raw_value.get("slices"), list):
        exact_artifact_slices = raw_value["slices"]
    projected_value = raw_value if raw_value is not value else value
    value = services_module.attach_accounting(projected_value)
    projected = services_module.PROJECTOR.project(value, services_module.AGENT_NAME, task_kind, extra_fields=extra_fields)
    async_ack_tool = tool == "local_ai_task" or (
        tool == "local_ai_rag" and action == "index"
    )
    if (async_ack_tool and isinstance(raw_value, dict)
            and raw_value.get("success") is True
            and isinstance(raw_value.get("job_id"), str) and raw_value["job_id"]
            and isinstance(raw_value.get("state"), str) and isinstance(projected, dict)):
        # An asynchronous acknowledgement must retain the handle needed for
        # status and recovery, including project RAG index acknowledgements.
        projected = dict(projected)
        for key in ("job_id", "state", "trace_id", "task_id", "coalesced", "durability"):
            if key in raw_value:
                projected[key] = raw_value[key]
    if (
        task_kind == "coord"
        and options.get("action") == "plan_get"
        and isinstance(raw_value, dict)
        and raw_value.get("success") is True
        and isinstance(raw_value.get("plan"), dict)
        and isinstance(projected, dict)
        and projected.get("success") is True
    ):
        # Empty plan fields (for example tasks/spec_refs) are meaningful state.
        projected["plan"] = services_module.copy.deepcopy(raw_value["plan"])
    if exact_artifact_text is not None and isinstance(projected, dict):
        projected = dict(projected)
        projected["text"] = exact_artifact_text
    if exact_artifact_slices is not None and isinstance(projected, dict):
        projected = dict(projected)
        projected["slices"] = exact_artifact_slices
    compact_extra_fields = extra_fields
    if task_kind == "status":
        compact_extra_fields = list(dict.fromkeys([*(extra_fields or ()), "job_id"]))
    compact_max_items = 50
    if options.get("tool") == "local_ai_repo" and options.get("action") == "reachability_dead_code":
        arguments = options.get("arguments")
        result_limit = arguments.get("limit") if isinstance(arguments, dict) else None
        if type(result_limit) is int and 1 <= result_limit <= 200:
            # The service result is already bounded by this action-specific
            # limit. Preserve its count/truncation relationship in MCP output.
            compact_max_items = result_limit
    security_limit = (
        options.get("arguments", {}).get("limit")
        if task_kind == "security" and isinstance(options.get("arguments"), dict)
        else None
    )
    if type(security_limit) is int and 1 <= security_limit <= services_module.MAX_PAGE_SIZE:
        compact_max_items = security_limit
    if (
        task_kind == "coord"
        and options.get("action") == "plan_board_view"
        and isinstance(raw_value, dict)
        and type(raw_value.get("limit")) is int
        and 1 <= raw_value["limit"] <= 100
    ):
        compact_max_items = raw_value["limit"]
    elif task_kind == "coord" and options.get("action") == "plan_board_view" and isinstance(raw_value, dict):
        columns = raw_value.get("columns")
        if isinstance(columns, dict):
            compact_max_items = max(
                compact_max_items,
                min(100, sum(len(items) for items in columns.values() if isinstance(items, list))),
            )
    if (
        task_kind == "coord"
        and options.get("action") == "plan_list"
        and isinstance(raw_value, dict)
        and isinstance(raw_value.get("plans"), list)
    ):
        compact_max_items = max(compact_max_items, len(raw_value["plans"]))
    compacted = services_module.compact_result(
        projected,
        max_text_chars=services_module.MAX_TEXT,
        max_evidence=services_module.MAX_EVIDENCE,
        max_items=(
            max(1, min(raw_value["limit"], services_module.MAX_PAGE_SIZE))
            if (task_kind in {"search", "code_index"} or page_key in {"callers", "callees", "implementations"}
                or task_kind == "coord" and options.get("action") == "plan_board_view") and isinstance(raw_value, dict)
            and isinstance(raw_value.get("limit"), int)
            and not isinstance(raw_value.get("limit"), bool)
            else compact_max_items
        ),
        extra_fields=compact_extra_fields,
    )
    compacted = services_module._preserve_contract_state(raw_value, compacted)
    if task_kind == "search" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        if isinstance(raw_value.get("search_revision"), str):
            for field in ("search_revision", "continuation_unavailable"):
                if field in raw_value:
                    compacted[field] = raw_value[field]
        for field in ("count_unit", "matching_lines", "retained_matches", "truncation_reasons"):
            compacted.pop(field, None)
        compacted.update(exact_search_metadata(raw_value))
    if (
        tool == "local_ai_rag"
        and action == "list"
        and isinstance(raw_value, dict)
        and isinstance(raw_value.get("workspaces"), list)
        and not raw_value["workspaces"]
        and isinstance(compacted, dict)
    ):
        # An empty workspace page is still a page. Keep the list and cursor
        # fields so callers can distinguish an empty page from a missing
        # projection while retaining the authoritative total.
        compacted["workspaces"] = []
        for key in ("limit", "offset", "total"):
            if key in raw_value:
                compacted[key] = raw_value[key]
    # Business claims and their citations form one evidence graph. Generic list
    # compaction can otherwise drop a cited source while retaining its claim.
    business_payloads = (
        {key: services_module.copy.deepcopy(raw_value[key])
         for key in ("business_logic_draft", "business_logic_search", "business_logic_source_page", "business_logic_record_page")
         if isinstance(raw_value.get(key), dict)}
        if isinstance(raw_value, dict) and isinstance(compacted, dict) else {}
    )
    if (isinstance(raw_value, dict) and ("business_logic_record_page" in business_payloads
            or raw_value.get("query_mode") == "business_logic_record_page")
            and isinstance(raw_value.get("records"), list) and isinstance(compacted, dict)):
        # A clipped record page would advance the cursor past omitted records.
        business_payloads["records"] = services_module.copy.deepcopy(raw_value["records"])
    if business_payloads:
        compacted.update(business_payloads)
    pubsub_messages = (
        services_module.copy.deepcopy(raw_value["messages"])
        if options.get("action") == "pubsub_poll" and isinstance(raw_value, dict)
        and raw_value.get("success") is True and isinstance(raw_value.get("messages"), list)
        else None
    )
    if pubsub_messages is not None and isinstance(compacted, dict):
        # Empty/null JSON payloads carry meaning and must survive projection.
        compacted["messages"] = pubsub_messages
    wait_event = (services_module.project_wait_event_response(raw_value, enabled=services_module.detailed_diagnostics_enabled(services_module.CFG))
                  if options.get("action") == "wait_for_event" and isinstance(raw_value, dict)
                  and raw_value.get("success") is True else None)
    if wait_event is not None and isinstance(compacted, dict):
        for key in ("message", "event"):
            if key in wait_event:
                compacted[key] = services_module.copy.deepcopy(wait_event[key])
    if (options.get("action") == "context_budget" and isinstance(raw_value, dict)
            and raw_value.get("success") is True and isinstance(compacted, dict)):
        # Budget totals and file breakdown are the result, not optional diagnostics.
        for key in ("max_tokens", "total_files", "total_tokens", "token_count_provenance",
                    "omitted_files", "complete", "budget_exceeded", "file_breakdown",
                    "slice_recommendations_estimated", "recommended_slices",
                    "compressible_regions", "compression_achievable_ratio"):
            if key in raw_value:
                compacted[key] = services_module.copy.deepcopy(raw_value[key])
    if task_kind == "status" and isinstance(projected, dict) and isinstance(compacted, dict):
        path_fields = ("modified", "staged", "untracked", "deleted", "unmerged", "changed_paths", "files")
        if scoped_git_status:
            path_fields += ("conflicts", "renames")
        for key in path_fields:
            original, shown = projected.get(key), compacted.get(key)
            if isinstance(original, list) and isinstance(shown, list) and len(original) > len(shown):
                compacted["truncated"] = True
    if task_kind == "coord" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        if "checkpoint_sync" in raw_value:
            compacted["checkpoint_sync"] = raw_value["checkpoint_sync"]
    if isinstance(raw_value, dict) and isinstance(compacted, dict):
        compacted.update({
            key: raw_value[key] for key in ("request_id", "context_id") if key in raw_value
        })
    if task_kind == "status" and isinstance(projected, dict) and isinstance(compacted, dict):
        # Status contract fields are already sanitized; generic compaction must not drop them.
        compacted.update({key: projected[key] for key in services_module._STATUS_PROTECTED_KEYS if key in projected})
    if task_kind == "command" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        if isinstance(raw_value.get("test_summary"), dict):
            compacted["test_summary"] = raw_value["test_summary"]
    if task_kind == "security" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        compacted.update({key: raw_value[key] for key in services_module._SECURITY_PROTECTED_KEYS if key in raw_value})
        raw_findings = raw_value.get("findings")
        compact_findings = compacted.get("findings")
        if isinstance(raw_findings, list):
            if not isinstance(compact_findings, list):
                compact_findings = []
                compacted["findings"] = compact_findings
            compacted["findings_returned"] = min(len(raw_findings), len(compact_findings))
            compacted["findings_truncated"] = (
                raw_value.get("findings_truncated") is True
                or len(compact_findings) < len(raw_findings)
            )
    if task_kind == "complexity" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        compacted.update({key: raw_value[key] for key in services_module._COMPLEXITY_PROTECTED_KEYS if key in raw_value})
    if task_kind == "topology" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        compacted.update({key: raw_value[key] for key in services_module._TOPOLOGY_PROTECTED_KEYS if key in raw_value})
    if task_kind == "hardware_benchmark" and isinstance(raw_value, dict) and isinstance(compacted, dict):
        compacted.update({
            key: raw_value[key]
            for key in services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS
            if key in raw_value
        })
    source_slice = task_kind == "artifact" and isinstance(raw_value, dict) and raw_value.get("action") == "source"
    if source_slice and isinstance(compacted, dict) and raw_value.get("success") is True:
        from .source_slice import SOURCE_SLICE_FIELDS
        compacted.update({key: raw_value[key] for key in SOURCE_SLICE_FIELDS if key in raw_value})
    if exact_artifact_slices is not None and isinstance(compacted, dict):
        compacted["slices"] = exact_artifact_slices
        for field in ("truncated", "budget_limited"):
            if field in raw_value:
                compacted[field] = raw_value[field]
    requested, profile, reuse_key, enabled = services_module._response_budget(task_kind, options)
    if enabled:
        arguments = options.get("arguments") or {}
        project_status = (
            task_kind == "status" and tool == "local_ai_repo" and action == "preprocess_status"
            and isinstance(arguments, dict) and arguments.get("root")
            and arguments.get("mode") != "all_projects"
        )
        # An explicit empty lookup differs from an omitted or unavailable result.
        if (project_status and isinstance(raw_value, dict) and raw_value.get("success") is True
                and raw_value.get("projects") == [] and isinstance(compacted, dict)):
            compacted["projects"] = []
        scoped_status = (
            project_status
            and isinstance(projected, dict) and projected.get("success") is True
            and isinstance(projected.get("projects"), list) and len(projected["projects"]) <= 1
            and all(isinstance(row, dict) for row in projected["projects"])
        )
        if scoped_status and (profile == "minimal" or services_module.json_tokens(
                services_module._mcp_wire_view(compacted, structured=True)) > requested):
            compacted = _scoped_preprocess_summary(projected)
            if services_module.json_tokens(services_module._mcp_wire_view(compacted, structured=True)) > requested:
                essential = ("root", "workspace", "root_available", "status", "phase", "paused",
                              "error_code", "failure_details", "recovery_action", "retry_in_seconds", "status_read_complete",
                             "inventory_size_gap")
                compacted["projects"] = [
                    {k: row[k] for k in essential if k in row} for row in compacted["projects"]
                ]
        expected_context_delta = None
        repeated, previous = services_module._reuse_state(reuse_key, compacted, task_kind=task_kind)
        if profile == "delta" and previous is not None:
            if repeated and isinstance(compacted, dict):
                if task_kind == "context":
                    current = compacted
                    compacted = {
                        key: current[key]
                        for key in (*services_module._RELIABILITY_PROTECTED_KEYS, *services_module._CONTEXT_PROTECTED_KEYS, "request_id", "root")
                        if key in current
                    }
                    compacted["result_id"] = services_module.result_id({key: value for key, value in current.items() if key != "request_id"})
                    compacted["delta"] = {"changed": {}, "added": {}, "removed": []}
                compacted["unchanged"] = True
            elif not repeated:
                if task_kind == "context" and isinstance(previous, dict) and isinstance(compacted, dict):
                    current = compacted
                    previous_content = {key: value for key, value in previous.items() if key != "request_id"}
                    current_content = {key: value for key, value in current.items() if key != "request_id"}
                    compacted = services_module.delta_response(previous_content, current_content, result_id=services_module.result_id(current_content))
                    if "request_id" in current:
                        compacted["request_id"] = current["request_id"]
                else:
                    compacted = services_module.delta_response(previous, compacted, result_id=services_module.result_id(compacted))
            if task_kind == "context" and isinstance(compacted, dict) and isinstance(compacted.get("delta"), dict):
                expected_context_delta = services_module.copy.deepcopy(compacted["delta"])
                from .mcp_response_budget import _remember_wire_context_delta
                _remember_wire_context_delta(expected_context_delta, unchanged=compacted.get("unchanged") is True)
        if task_kind == "coord" and isinstance(raw_value, dict) and isinstance(compacted, dict):
            if "checkpoint_sync" in raw_value:
                compacted["checkpoint_sync"] = raw_value["checkpoint_sync"]
        scoped_git_keys = ()
        if scoped_git_status:
            from .mcp_tools_repo import GIT_STATUS_SCOPE_PROTECTED_KEYS
            scoped_git_keys = GIT_STATUS_SCOPE_PROTECTED_KEYS
        protected_keys = tuple(dict.fromkeys((
            *scoped_git_keys,
            *services_module._RELIABILITY_PROTECTED_KEYS,
            *business_payloads,
            *(("query_mode", "answer_status") if business_payloads else ()),
            "cursor", "next_cursor", "continuation_token", "continuation_state",
            "has_more", "next_offset", "partial", "truncated", "complete",
            "budget_limited", "next_action",
            *(services_module._COORD_PROTECTED_KEYS if task_kind in {"task_memory", "coord", "verify"} else ()),
            *(
                ("truncated", "next_action")
                if task_kind == "coord" and options.get("action") in {"plan_get", "plan_list", "plan_board_view"}
                else ()
            ),
            *(services_module._SECURITY_PROTECTED_KEYS if task_kind == "security" else ()),
            *(services_module._COMPLEXITY_PROTECTED_KEYS if task_kind == "complexity" else ()),
            *(services_module._TOPOLOGY_PROTECTED_KEYS if task_kind == "topology" else ()),
            *(('offset', 'limit', 'total_matches', 'has_more') if task_kind in {"search", "code_index"} or page_key in {"callers", "callees", "implementations"} else ()),
            *(('count_unit', 'matching_lines', 'retained_matches', 'truncation_reasons',
               'search_mode', 'result_source', 'count_exact', 'coverage_complete', 'index_state', 'index_coverage',
               'candidate_freshness', 'stale_candidate_count', 'index_revision',
               'lexical_total_matches', 'lexical_count_exact', 'lexical_priority', 'candidate_count', 'candidate_count_exact',
               'rag_candidate_count', 'rag_candidate_count_exact', 'degraded', 'degradation_reason',
               'sources') if task_kind == "search" else ()),
            *(('slices', 'truncated', 'budget_limited', 'kind', 'text', 'offset', 'next_offset', 'total_chars', 'sections',
               'section', 'requested_max_chars', 'effective_max_chars')
              if artifact_page else (('slices', 'truncated', 'budget_limited') if task_kind == "artifact" else ())),
            *(SOURCE_SLICE_FIELDS if source_slice and raw_value.get("success") is True else ()),
            *(services_module._CONTEXT_PROTECTED_KEYS if task_kind in {"context", "context_compile"} else ()),
            *(services_module._STATUS_PROTECTED_KEYS if task_kind == "status" else ()),
            *(("projects",) if scoped_status else ()),
            *(("messages",) if pubsub_messages is not None else ()),
            *(("message", "event") if wait_event is not None else ()),
            *(services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS if task_kind == "hardware_benchmark" else ()),
            *(services_module._VERIFY_PROTECTED_KEYS if task_kind == "verify" else ()),
            *(('coverage',) if task_kind == "architecture" and options.get("action") == "test_matrix" else ()),
        )))
        pubsub_source = (
            services_module.copy.deepcopy(compacted)
            if pubsub_messages is not None and isinstance(compacted, dict)
            else None
        )
        has_continuation = isinstance(compacted, dict) and (
            any(
                key in compacted and compacted[key] is not None and compacted[key] != ""
                for key in (
                    "cursor", "next_cursor", "continuation_token", "continuation_state", "next_offset",
                )
            )
            or compacted.get("has_more") is True
        )
        draft_source = compacted.copy() if (
            "business_logic_draft" in business_payloads and isinstance(compacted, dict)
            and "business_logic_draft" in compacted and compacted.get("success") is True
        ) else None
        compacted = services_module.budget_response(
            compacted,
            max_tokens=requested,
            profile=profile,
            # The caller already supplied this key. Avoid duplicating it in a
            # tight continuation envelope; preserve the opaque cursor instead.
            reuse_key="" if has_continuation else reuse_key,
            reuse_only=repeated and services_module.json_tokens(compacted) > requested // 2,
            protected_keys=protected_keys,
            token_metadata=services_module.efficiency_metadata(),
        )
        if task_kind == "security" and isinstance(raw_value, dict) and isinstance(compacted, dict):
            raw_findings = raw_value.get("findings")
            compact_findings = compacted.get("findings")
            if isinstance(raw_findings, list):
                if not isinstance(compact_findings, list):
                    compact_findings = []
                    compacted["findings"] = compact_findings
                compacted["findings_returned"] = min(len(raw_findings), len(compact_findings))
                compacted["findings_truncated"] = (
                    raw_value.get("findings_truncated") is True
                    or len(compact_findings) < len(raw_findings)
                )
        if draft_source and compacted.get("business_logic_draft") != business_payloads["business_logic_draft"]:
            for draft in _shorter_business_pages(business_payloads["business_logic_draft"]):
                candidate = services_module.budget_response(
                    {**draft_source, "business_logic_draft": draft, "truncated": True, "partial": True,
                     "complete": False}, max_tokens=requested, profile=profile, reuse_key=reuse_key,
                    protected_keys=protected_keys, token_metadata=services_module.efficiency_metadata(),
                )
                if candidate.get("success") is True and candidate.get("business_logic_draft") == draft:
                    business_payloads["business_logic_draft"] = draft
                    compacted = candidate
                    break
        if pubsub_messages is not None and (
            not isinstance(compacted, dict)
            or services_module.json.dumps(compacted.get("messages"), sort_keys=True, separators=(",", ":"))
            != services_module.json.dumps(pubsub_messages, sort_keys=True, separators=(",", ":"))
        ):
            source = pubsub_source
            after_seq = options.get("after_seq", 0)
            if after_seq is None:
                after_seq = 0
            if (isinstance(source, dict) and isinstance(source.get("messages"), list)
                    and len(source["messages"]) > 1 and type(after_seq) is int and after_seq >= 0):
                sequences = []
                for message in source["messages"]:
                    sequence = message.get("sequence", message.get("seq")) if isinstance(message, dict) else None
                    if type(sequence) is not int or sequence <= (sequences[-1] if sequences else after_seq):
                        sequences = []
                        break
                    sequences.append(sequence)
                low, high, best = 1, len(sequences) - 1, None
                while sequences and low <= high:
                    count = (low + high) // 2
                    prefix = source["messages"][:count]
                    candidate = services_module.copy.deepcopy(source)
                    candidate.update(
                        messages=prefix, count=count, cursor=sequences[count - 1],
                        has_more=True, partial=True, truncated=True, complete=False,
                        response_budget={
                            "requested_tokens": requested,
                            "original_tokens": services_module.json_tokens(source),
                            "returned_tokens": 0, "truncated": True,
                            "unit": "estimated_tokens",
                        },
                    )
                    prefix_budget = services_module.budget_response(
                        candidate, max_tokens=requested, profile=profile,
                        protected_keys=tuple(dict.fromkeys((
                            *protected_keys, "count", "cursor", "has_more", "partial", "truncated", "complete",
                        ))), token_metadata=services_module.efficiency_metadata(),
                    )
                    if (isinstance(prefix_budget, dict) and prefix_budget.get("success") is True
                            and prefix_budget.get("messages") == prefix
                            and prefix_budget.get("cursor") == sequences[count - 1]
                            and services_module.json_tokens(prefix_budget) <= requested):
                        best = prefix_budget
                        low = count + 1
                    else:
                        high = count - 1
                if best is None:
                    return {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                            "error": "The first complete pubsub message exceeds response budget; increase max_response_tokens"}
                compacted = best
            else:
                return {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                        "error": "The first complete pubsub message exceeds response budget; increase max_response_tokens"}
        if wait_event is not None and any(
            key in wait_event and (not isinstance(compacted, dict) or key not in compacted
                or services_module.json.dumps(compacted[key], sort_keys=True, separators=(",", ":"))
                != services_module.json.dumps(wait_event[key], sort_keys=True, separators=(",", ":")))
            for key in ("message", "event")
        ):
            return {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                    "error": "Event exceeds response budget; increase max_response_tokens"}
        if (
            options.get("action") == "plan_list"
            and isinstance(raw_value, dict)
            and raw_value.get("success") is True
            and isinstance(raw_value.get("plans"), list)
        ):
            expected_plans = services_module.json.dumps(raw_value["plans"], sort_keys=True, separators=(",", ":"))
            if isinstance(compacted, dict) and compacted.get("success") is True and services_module.json_tokens(compacted) <= requested:
                if services_module.json.dumps(compacted.get("plans"), sort_keys=True, separators=(",", ":")) != expected_plans:
                    compacted["partial"] = True
                    compacted["truncated"] = True
                    compacted["returned_count"] = len(compacted.get("plans", [])) if isinstance(compacted.get("plans"), list) else 0
                    if compacted["returned_count"] < len(raw_value["plans"]):
                        compacted["has_more"] = True
                        if type(raw_value.get("offset")) is int:
                            compacted["next_offset"] = raw_value["offset"] + compacted["returned_count"]
            else:
                summaries = []
                for plan in raw_value["plans"]:
                    if isinstance(plan, dict):
                        summary = {
                            key: plan[key] for key in ("id", "plan_id", "title", "lifecycle", "rel_path", "task_count", "updated_at")
                            if key in plan
                        }
                        if isinstance(summary.get("title"), str):
                            summary["title"] = summary["title"][:160]
                        summaries.append(summary)
                compacted = {
                    key: raw_value[key] for key in (
                        "root", "query", "lifecycle", "offset", "limit", "total_count", "total_matches", "request_id",
                    ) if key in raw_value
                }
                compacted.update(success=True, plans=summaries, partial=True, truncated=True)
                start = raw_value.get("offset", 0)
                compacted["returned_count"] = len(summaries)
                compacted["count"] = len(summaries)
                compacted["has_more"] = bool(raw_value.get("has_more")) or len(summaries) < len(raw_value["plans"])
                if type(start) is int and compacted["has_more"]:
                    compacted["next_offset"] = start + len(summaries)
                while summaries and services_module.json_tokens(
                    services_module._mcp_wire_view(compacted, structured=True)
                ) > requested:
                    summaries.pop()
                    compacted["plans"] = summaries
                    compacted["count"] = compacted["returned_count"] = len(summaries)
                    if type(start) is int:
                        compacted["next_offset"] = start + len(summaries)
                if raw_value["plans"] and not summaries:
                    return {
                        "success": False, "status_code": 413, "terminal": True, "retryable": False,
                        "error": "Plan summaries cannot fit the safe response envelope.",
                        "root": raw_value.get("root"), "offset": start, "limit": raw_value.get("limit"),
                    }
        if expected_context_delta is not None and (
            not isinstance(compacted, dict) or compacted.get("delta") != expected_context_delta
        ):
            return services_module._context_delta_budget_error(raw_value, requested, reuse_key)
    if artifact_page and exact_artifact_text is not None:
        returned_text = compacted.get("text") if isinstance(compacted, dict) else None
        marker = " […truncated…]"
        if (isinstance(returned_text, str) and returned_text.endswith(marker)
                and not exact_artifact_text.startswith(returned_text)):
            returned_text = returned_text[:-len(marker)]
        if (
            not isinstance(compacted, dict)
            or compacted.get("offset") != raw_value.get("offset")
            or not isinstance(returned_text, str)
            or not exact_artifact_text.startswith(returned_text)
        ):
            compacted = {key: raw_value[key] for key in (
                "success", "artifact_id", "offset", "kind", "total_chars", "sections",
                "sections_truncated", "response_budget", "section", "requested_max_chars", "effective_max_chars",
            ) if key in raw_value}
            returned_text = exact_artifact_text[:max(1, requested // 16)]
            compacted["text"] = returned_text
            compacted["budget_limited"] = True
        else:
            compacted["text"] = returned_text
        next_offset = raw_value["offset"] + len(returned_text)
        raw_next_offset = raw_value.get("next_offset")
        end_offset = raw_value.get("total_chars")
        if type(end_offset) is not int:
            end_offset = raw_next_offset
        has_more = bool(raw_value.get("has_more")) or raw_next_offset is not None or (
            type(end_offset) is int and next_offset < end_offset
        )
        shortened = len(returned_text) < len(exact_artifact_text)
        if shortened:
            compacted["next_offset"] = next_offset
        else:
            compacted["next_offset"] = raw_next_offset
        if has_more and compacted["next_offset"] is None:
            compacted["next_offset"] = next_offset
        truncated = bool(raw_value.get("truncated") or shortened or has_more)
        compacted["partial"] = bool(raw_value.get("partial") or truncated)
        compacted["truncated"] = truncated
        compacted["complete"] = bool(raw_value.get("complete", not has_more)) and not truncated
        compacted["has_more"] = has_more
    if source_slice and raw_value.get("success") is True and exact_source_page is not None:
        identity_fields = tuple(
            key for key in SOURCE_SLICE_FIELDS
            if key not in {"text", "line_end", "truncated", "complete", "next_offset"}
        )
        returned_text = compacted.get("text") if isinstance(compacted, dict) else None
        marker = " […truncated…]"
        if (isinstance(returned_text, str) and returned_text.endswith(marker)
                and not exact_source_text.startswith(returned_text)):
            returned_text = returned_text[:-len(marker)]
        if (
            not isinstance(compacted, dict)
            or compacted.get("success") is not True
            or any(compacted.get(key) != raw_value.get(key) for key in identity_fields)
            or not isinstance(returned_text, str)
            or (exact_source_text and not returned_text)
            or not raw_value["text"].startswith(returned_text)
        ):
            requested, _profile, _reuse_key, _enabled = services_module._response_budget(task_kind, options)
            returned_text = raw_value["text"][:max(1, requested // 16)]
            compacted = {"success": True}
            if isinstance(value, dict) and isinstance(value.get("response_budget"), dict):
                compacted["response_budget"] = value["response_budget"]
        # Reconstruct the receipt from the original verified source snapshot,
        # not from a clipped text or a Unicode-aware splitlines() count.
        prefix = source_page_prefix(exact_source_page, len(returned_text))
        compacted.update(prefix)
        if compacted["truncated"]:
            compacted["partial"] = True
    if (
        task_kind == "code_index"
        and isinstance(raw_value, dict)
        and raw_value.get("success") is True
        and isinstance(raw_value.get("symbols"), list)
    ):
        requested, _profile, _reuse_key, enabled = services_module._response_budget(task_kind, options)
        if enabled:
            fitted = services_module._code_index_prefix_fitting(
                compacted if isinstance(compacted, dict) else {},
                raw_value,
                raw_value["symbols"],
                requested,
                wire_budget=True,
                identity=identity,
            )
            if fitted is None or (raw_value["symbols"] and not fitted.get("symbols")):
                compacted = {
                    "success": False, "status_code": 413, "terminal": True,
                    "retryable": False,
                    "error": (
                        "The first complete code-index symbol exceeds the configured response budget."
                        if raw_value["symbols"] else
                        "The code-index response exceeds the configured response budget."
                    ),
                    "root": raw_value.get("root"), "offset": raw_value.get("offset", 0),
                    "limit": raw_value.get("limit", 24),
                    "total_matches": raw_value.get("total_matches", 0),
                    "has_more": raw_value.get("has_more", False), "symbols": [],
                }
            else:
                compacted = fitted
    if (
        page_key in {"callers", "callees", "implementations"}
        and isinstance(raw_value, dict)
        and raw_value.get("success") is True
        and isinstance(raw_value.get(page_key), list)
    ):
        requested, _profile, _reuse_key, enabled = services_module._response_budget(task_kind, options)
        if enabled:
            raw_items = raw_value[page_key]
            fitted = services_module._relation_prefix_fitting(compacted if isinstance(compacted, dict) else {}, raw_value, page_key, raw_items, requested)
            if fitted is None or (raw_items and not fitted.get(page_key)):
                compacted = {
                    "success": False, "status_code": 413, "terminal": True,
                    "retryable": False,
                    "error": f"The first complete {page_key[:-1] if page_key.endswith('s') else page_key} result exceeds the configured response budget.",
                    "offset": raw_value.get("offset", 0), "limit": raw_value.get("limit"),
                    page_key: [], "count": 0, "returned_count": 0,
                }
            else:
                compacted = fitted
    if (
        task_kind == "search"
        and isinstance(raw_value, dict)
        and raw_value.get("success") is True
        and isinstance(raw_value.get("results"), list)
        and not raw_value.get("artifact_id")
    ):
        page_key = "results"
        requested, _profile, _reuse_key, enabled = services_module._response_budget(task_kind, options)
        if enabled:
            raw_items = raw_value[page_key]
            fitted = services_module._search_prefix_fitting(
                compacted if isinstance(compacted, dict) else {},
                raw_value,
                raw_items,
                requested,
                wire_budget=True,
                extra_fields=extra_fields,
            )
            if fitted is None or (raw_items and not fitted.get(page_key)):
                requested_limit = raw_value.get("limit", 24)
                recovery = (
                    "reduce limit or omit max_response_tokens/use a larger cap"
                    if isinstance(requested_limit, int) and not isinstance(requested_limit, bool) and requested_limit > 1
                    else "omit max_response_tokens or use a larger cap"
                )
                compacted = {
                    "success": False,
                    "status_code": 413,
                    "terminal": True,
                    "retryable": False,
                    "error": f"The requested {task_kind} page exceeds the configured MCP response budget; {recovery}.",
                    "root": raw_value.get("root"),
                    "offset": raw_value.get("offset", 0),
                    "limit": raw_value.get("limit", 24),
                    "total_matches": raw_value.get("total_matches", 0),
                    "has_more": raw_value.get("has_more", False),
                    page_key: [],
                }
            else:
                compacted = fitted
    if (options.get("tool") == "local_ai_task" and options.get("action") == "compress"
            and isinstance(raw_value, dict) and raw_value.get("success") is True
            and isinstance(raw_value.get("text"), str) and isinstance(compacted, dict)):
        # The compressed text is the product, not a preview. The wire boundary
        # checks whether the complete text fits the requested envelope.
        compacted["text"] = raw_value["text"]
    code_field = {"complete_code": "completion", "scaffold": "code", "speculative_draft": "draft",
                  "generate_tests": "test_code", "generate_tests_for_diff": "test_skeleton"}.get(options.get("action"))
    code_fields = ("mock_code", "fixture_code") if options.get("tool") == "local_ai_repo" and options.get("action") == "generate_mocks" else ((code_field,) if code_field else ())
    if isinstance(raw_value, dict) and raw_value.get("test_code_format") == "fenced_multiple_languages":
        code_fields = (*code_fields, "test_code_format")
    if (
        code_fields and isinstance(raw_value, dict) and raw_value.get("success") is True
        and any(isinstance(raw_value.get(field), str) and
                (not isinstance(compacted, dict) or compacted.get(field) != raw_value[field]) for field in code_fields)
    ):
        # An insertion cannot be applied safely after projection changes or
        # removes its text. The model already ran; report the delivery failure.
        return {
            "success": False, "status_code": 413, "terminal": True, "retryable": False,
            "error_code": "response_budget_exceeded", "response_truncated": True,
            "operation_completed": True,
            "error": "Operation completed, but the output exceeds the MCP response envelope.",
            "next_action": "Use a larger max_response_tokens for future completions.",
        }
    if business_payloads and (not isinstance(compacted, dict) or any(
        compacted.get(key) != payload for key, payload in business_payloads.items()
    )):
        compacted = {
            "success": False, "status_code": 413, "terminal": True, "retryable": False,
            "error": "Business logic and its citations exceed the response budget. "
                     "Use a smaller knowledge query limit or a narrower source page.",
        }
    if profile == "dense" and isinstance(compacted, dict) and compacted.get("success") is True:
        for key in ("path_hint_usage", "token_efficiency", "workspace_cache", "engine", "scanned_files", "terms"):
            compacted.pop(key, None)
    projected = services_module.account_projection(raw_value, compacted)
    if task_kind in {"coord", "task_memory"}:
        services_module._restore_checkpoint_projection_fields(raw_value, projected)
    projected = services_module._normalize_deterministic(projected)
    if (task_kind == "status" and isinstance(raw_value, dict)
            and isinstance(raw_value.get("job_id"), str) and isinstance(projected, dict)):
        # Job control needs the state and identity even when a minimal
        # projection drops fields whose names overlap ordinary status data.
        for key in ("job_id", "state", "outcome_unknown", "operation_not_started",
                    "in_progress", "retryable", "terminal", "error_code", "trace_id"):
            if key in raw_value:
                projected[key] = raw_value[key]
    return projected
