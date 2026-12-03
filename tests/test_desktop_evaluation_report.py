"""The readable evaluation result retains server evidence and its real scope."""
from unittest.mock import MagicMock

import pytest

from local_ai_hub.services import LocalAIServices


def evaluation_service(report):
    service = object.__new__(LocalAIServices)
    service.telemetry = MagicMock()
    service.telemetry.rollup_retention_days = 7
    service.telemetry.report.return_value = report
    return service


def test_evaluation_report_preserves_the_actual_capped_window_and_gate():
    report = {
        "evaluation": {"matched_tasks": 12, "gate": {"verdict": "hold", "reason": "missing_quality_or_test_evidence"}},
        "window": {"days": 7, "scope": "window", "events": 240, "inference_events": 12},
        "window_days": 7,
        "scope": "window",
        "generated_at": "2026-01-03T10:00:00+00:00",
        "summary_cache_stale": False,
        "detail": {"status": "complete", "incomplete": False},
        "summary": {"unrelated": "not needed by the evaluation view"},
    }
    service = evaluation_service(report)
    response = service.evaluation({"action": "report", "days": 365})

    service.telemetry.report.assert_called_once_with(7)
    assert response == {"success": True, **{key: value for key, value in report.items() if key != "summary"}}
    assert response["window"]["days"] != 365


@pytest.mark.parametrize("report", [
    {"enabled": False},
    {"status": "unavailable", "reason": "telemetry_mode_minimal", "window_days": 7, "scope": "window"},
    {"evaluation": {"matched_tasks": 0}, "summary_cache_stale": True,
     "detail": {"status": "incomplete", "omitted_sections": ["pending_events", "cached_summary_data"]}},
])
def test_unavailable_or_incomplete_evaluation_keeps_its_reported_state(report):
    service = evaluation_service(report)
    response = service.evaluation({"action": "report", "days": 7})

    for key, value in report.items():
        assert response[key] == value
    assert response["evaluation"] == report.get("evaluation", {})
    assert "window" not in response  # No fabricated coverage from the request.
