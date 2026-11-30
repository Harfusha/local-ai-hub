from __future__ import annotations

from local_ai_hub.http_server import _telemetry_http_outcome


def test_policy_block_is_a_successful_terminal_client_outcome():
    outcome = _telemetry_http_outcome(
        400,
        {"success": False, "policy_blocked": True, "terminal": True, "retryable": False},
    )

    assert outcome == (True, "policy_block", False)


def test_duplicate_in_progress_is_not_a_runtime_failure_or_retry():
    outcome = _telemetry_http_outcome(
        409,
        {"success": False, "in_progress": True, "retryable": True},
    )

    assert outcome == (True, "in_progress", False)


def test_service_failure_remains_a_runtime_failure():
    outcome = _telemetry_http_outcome(503, {"success": False, "error": "overloaded", "retryable": True})

    assert outcome == (False, "http_error", True)


<<<<<<< HEAD
def test_retired_v1_not_found_is_a_regular_http_failure():
=======
def test_retired_v1_route_404_is_an_http_failure():
>>>>>>> origin/feat/verified-execution-engine
    outcome = _telemetry_http_outcome(
        404,
        {"success": False, "error": "not found"},
        "/" + "v1/live/status",
    )

    assert outcome == (False, "http_error", True)
<<<<<<< HEAD
=======


def test_retired_compatibility_outcome_uses_generic_http_cohort():
    from local_ai_hub.telemetry_aggregates import TelemetryAggregateMixin

    assert TelemetryAggregateMixin._event_cohort("http", "compatibility_404") == "agent_http"
    assert "compatibility" not in TelemetryAggregateMixin._cohort_summary([])
>>>>>>> origin/feat/verified-execution-engine


def test_task_failure_with_http_200_is_an_application_error():
    outcome = _telemetry_http_outcome(
        200,
        {"success": False, "error": "task timed out after 120s", "timed_out": True},
        "/api/agent-state/tasks",
    )

    assert outcome == (False, "application_error", True)
