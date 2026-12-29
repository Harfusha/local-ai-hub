"""Reviewed diagnostic and telemetry behavior selectors."""

REVIEWED = {
    "HTTP GET::/api/debug-traces": (
        "tests/test_debug_traces.py::test_debug_trace_list_route_filters_request_id",
        "/api/debug-traces?request_id=req-match",
        "Returns only traces matching the requested ID.",
    ),
    "HTTP GET::/api/debug-traces/": (
        "tests/test_debug_traces.py::test_debug_trace_export_http_is_bounded_and_redacted",
        "/api/debug-traces/",
        "Returns bounded trace export with credentials and paths redacted.",
    ),
    "HTTP POST::/api/debug-traces/purge": (
        "tests/test_debug_traces.py::test_debug_trace_purge_http_requires_explicit_confirm_and_admin",
        "/api/debug-traces/purge",
        "Purges the isolated trace store after explicit confirmation.",
    ),
    "HTTP POST::/api/diagnostics/export": (
        "tests/test_http_route_operation_acceptance.py::test_http_diagnostics_export_download_restores_sqlite_snapshot",
        "/api/diagnostics/export",
        "Returns an encrypted support archive containing a consistent SQLite snapshot.",
    ),
    "HTTP POST::/api/doctor": (
        "tests/test_http_route_operation_acceptance.py::test_http_post_doctor_requires_detailed_diagnostics",
        "/api/doctor",
        "Rejects doctor requests while detailed diagnostics are disabled.",
    ),
    "HTTP POST::/api/bundle/export": (
        "tests/test_http_route_operation_acceptance.py::test_http_bundle_export_finishes_trace_with_binary_response_metadata",
        "/api/bundle/export",
        "Returns a valid project bundle and records binary response metadata.",
    ),
    "HTTP POST::/api/telemetry/endpoint-stats/reset": (
        "tests/test_endpoint_stats_integration.py::test_http_endpoint_stats_selector_and_reset_isolate_same_named_roots",
        "/api/telemetry/endpoint-stats/reset",
        "Resets the selected root's statistics without resetting another root.",
    ),
    "HTTP POST::/api/telemetry/tool-accounting": (
        "tests/test_http_route_operation_acceptance.py::test_http_tool_accounting_preserves_unknown_endpoint_success",
        "/api/telemetry/tool-accounting",
        "Preserves unknown, failed, and successful accounting outcomes.",
    ),
    "HTTP POST::/api/telemetry/timeline": (
        "tests/test_diagnostics_surface_behavior.py::test_http_timeline_post_filters_persisted_events",
        "/api/telemetry/timeline",
        "Returns the requested persisted event through the filtered POST timeline.",
    ),
    "HTTP POST::/api/recovery-journal": (
        "tests/test_diagnostics_surface_behavior.py::test_http_recovery_inventory_filters_without_exposing_response",
        "/api/recovery-journal",
        "Returns filtered durable recovery inventory without exposing request or response payloads.",
    ),
    "MCP action local_ai_coord::operations_inventory": (
        "tests/test_registered_catalog_wire.py::test_registered_summaries_through_http_and_desktop_bridge",
        "operations_inventory",
        "Returns registered work and rejects stale inventory revisions over MCP.",
    ),
    "MCP action local_ai_coord::plan_catalog": (
        "tests/test_registered_catalog_wire.py::test_registered_summaries_through_http_and_desktop_bridge",
        "plan_catalog",
        "Pages registered plans without exposing private fields over MCP.",
    ),
    "MCP action local_ai_coord::incident_decision": (
        "tests/test_agentos_behavioral_bindings.py::test_mcp_incident_preview_and_record",
        "incident_decision",
        "Returns the verified fix for the recorded incident fingerprint over HTTP.",
    ),
    "MCP action local_ai_coord::verify_receipt": (
        "tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_verify_receipt_forwards_criterion_and_pass_state",
        "verify_receipt",
        "Forwards the explicit criterion, pass state and evidence identity.",
    ),
    "MCP action local_ai_coord::verify_export": (
        "tests/unit/test_verification_export.py::test_local_ai_coord_verify_export_mcp",
        "verify_export",
        "Requests the task's verification export in the specified format.",
    ),
    "MCP action local_ai_coord::record_native_receipt": (
        "tests/test_diagnostics_surface_behavior.py::test_native_receipt_rejects_untrusted_summary_without_command_identity",
        "record_native_receipt",
        "Rejects a native receipt without a command identity before dispatch.",
    ),
}
