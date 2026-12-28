"""Reviewed dashboard and activity operation selectors.

Markers are exact string constants in the selected tests. Claims describe
the behavior exercised by each test and retain its fixture limitations.
"""

REVIEWED = {
    "HTTP GET::/health": (
        "tests/test_home_health_surface_behavior.py::test_health_and_readiness_distinguish_online_from_ready",
        "/health",
        "Reports the Hub online even when readiness fails.",
    ),
    "HTTP GET::/ready": (
        "tests/test_home_health_surface_behavior.py::test_health_and_readiness_distinguish_online_from_ready",
        "/ready",
        "Reports readiness and a non-retryable unavailable recovery journal.",
    ),
    "HTTP GET::/api/live": (
        "tests/test_home_health_surface_behavior.py::test_live_activity_returns_recorded_event_and_rejects_conflicting_cursors",
        "/api/live?limit=10&compact=0",
        "Returns a recorded activity event and rejects conflicting cursors.",
    ),
    "HTTP GET::/api/doctor": (
        "tests/test_home_health_surface_behavior.py::test_doctor_returns_service_checks",
        "/api/doctor",
        "Returns the supplied doctor service checks through the authorized GET route.",
    ),
    "HTTP GET::/api/status": (
        "tests/test_http_status_diagnostics_t18.py::test_status_route_preserves_dependency_diagnostics",
        "/api/status?scope=process",
        "Preserves degraded dependency diagnostics in the status response.",
    ),
    "HTTP GET::/api/live/status": (
        "tests/test_hub_064_home_activity_acceptance.py::test_mcp_status_projects_http_degraded_health_without_false_offline",
        "/api/live/status?light=1",
        "Returns the supplied degraded health and online state over HTTP.",
    ),
    "MCP tool::local_ai_status": (
        "tests/test_hub_064_home_activity_acceptance.py::test_mcp_status_projects_http_degraded_health_without_false_offline",
        "local_ai_status",
        "Preserves degraded health and online state from loopback HTTP.",
    ),
    "MCP detail local_ai_status::brief": (
        "tests/test_hub_064_home_activity_acceptance.py::test_mcp_status_projects_http_degraded_health_without_false_offline",
        "brief",
        "Preserves degraded health and online state in the brief projection.",
    ),
    "HTTP GET::/api/adoption": (
        "tests/test_adoption_metrics.py::test_http_adoption_endpoint_preserves_7d_and_adds_bounded_30d_summary",
        "/api/adoption?include_activity=false",
        "Returns seven- and thirty-day counts and suppresses activity when diagnostics are disabled.",
    ),
    "HTTP GET::/api/telemetry/endpoint-stats": (
        "tests/test_endpoint_stats_integration.py::test_http_endpoint_stats_selector_and_reset_isolate_same_named_roots",
        "/api/telemetry/endpoint-stats?",
        "Returns distinct statistics for distinct roots with the same basename.",
    ),
    "HTTP GET::/api/audit/tail": (
        "tests/test_http_route_operation_acceptance.py::test_http_get_audit_tail_forwards_limit",
        "/api/audit/tail?limit=3",
        "Forwards the requested limit and distinguishes unavailable storage.",
    ),
    "HTTP GET::/api/repair-priorities": (
        "tests/test_http_repair_priorities.py::test_repair_priorities_hides_detailed_telemetry_when_toggle_is_off",
        "/api/repair-priorities",
        "Returns component priorities while withholding disabled diagnostic details.",
    ),
    "HTTP GET::/api/mode": (
        "tests/test_http_operational_mode_t18.py::test_mode_get_is_loopback_only_auth_exception_and_returns_snapshot",
        "/api/mode",
        "Returns the loopback mode revision and rejects a remote peer.",
    ),
    "HTTP GET::/api/logs/sources": (
        "tests/test_http_operational_logs_live.py::test_log_catalog_tail_and_snapshot_over_http",
        "/api/logs/sources",
        "Lists the available supervisor log with diagnostics enabled and denies access otherwise.",
    ),
    "HTTP GET::/api/logs/tail": (
        "tests/test_http_operational_logs_live.py::test_log_catalog_tail_and_snapshot_over_http",
        "/api/logs/tail",
        "Returns bounded log pages and rejects stale cursors and path traversal.",
    ),
}
