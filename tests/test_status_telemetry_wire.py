from __future__ import annotations

import asyncio
import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.token_accounting import json_tokens


REQUIRED_TELEMETRY_FIELDS = {
    "success",
    "window",
    "summary",
    "queue",
    "hotspots",
    "by_operation",
    "error_fingerprints",
    "detail",
    "decision_grade",
}


def _telemetry_report() -> dict:
    return {
        "success": True,
        "window": {"days": 30, "scope": "process"},
        "summary": {
            "events": 120,
            "cache_hits": 30,
            "coalesced": 4,
            "input_tokens": 8000,
            "output_tokens": 2200,
            "avoided_cloud_tokens": 700,
            "avg_duration_ms": 42.5,
            "failure_rate": 0.01,
            "avg_queue_wait_ms": 3.5,
            "fallback_count": 2,
            "degraded_count": 1,
            "retry_count": 3,
            "cache_hit_rate": 0.25,
            "net_cloud_token_delta_est": 680.5,
        },
        "queue": {"depth": 2, "dropped": 0},
        "hotspots": [
            {"type": "latency", "signal": "queue_wait", "count": 2},
            {"type": "efficiency", "signal": "low_cache_hit_rate", "count": 1},
        ],
        "by_operation": [
            {"action": "context", "events": 80, "avg_duration_ms": 38.0},
            {"action": "search", "events": 40, "avg_duration_ms": 51.0},
        ],
        "error_fingerprints": [
            {"component": "repository", "error_type": "TimeoutError", "operation": "search"},
        ],
        "detail": {"status": "complete", "omitted_sections": []},
        "decision_grade": {"counts": {"events": 120, "failures": 1}},
    }


def test_status_projection_preserves_retry_measurement_state() -> None:
    result = mcp_server._telemetry_status_projection({
        "success": True,
        "report": {"success": True, "summary": {
            "retry_count": None,
            "retry_count_observed_events": 0,
            "retry_count_unknown_events": 3,
        }},
    })

    assert result["summary"]["retry_count"] is None
    assert result["summary"]["retry_count_observed_events"] == 0
    assert result["summary"]["retry_count_unknown_events"] == 3


def test_status_projection_preserves_unknown_preprocessed_query_rate() -> None:
    result = mcp_server._telemetry_status_projection({
        "success": True,
        "report": {"success": True, "summary": {
            "preprocessed_query_hits": 0,
            "preprocessed_query_events": 0,
            "preprocessed_query_hit_rate": None,
        }},
    })

    assert result["summary"]["preprocessed_query_hits"] == 0
    assert result["summary"]["preprocessed_query_events"] == 0
    assert result["summary"]["preprocessed_query_hit_rate"] is None


def test_status_projection_preserves_duration_observation_counts() -> None:
    result = mcp_server._telemetry_status_projection({
        "success": True,
        "report": {"success": True, "by_operation": [{
            "action": "/api/reason", "event_type": "http", "duration_observed_events": 2,
            "duration_unknown_events": 1, "avg_ms": 40.0,
        }], "summary": {
            "avg_duration_ms": 40.0, "duration_observed_events": 2, "duration_unknown_events": 1,
            "avg_queue_wait_ms": 5.0, "queue_wait_observed_events": 2, "queue_wait_unknown_events": 1,
            "avg_model_load_duration_ms": 8.0, "model_load_duration_observed_events": 1,
            "model_load_duration_unknown_events": 1,
        }, "decision_grade": {"cache": [{
            "layer": "uncategorized", "events": 2, "hits": 1, "coalesced": 1,
            "cache_hit_observed_events": 1, "cache_hit_unknown_events": 1,
            "coalesced_observed_events": 1, "coalesced_unknown_events": 1,
            "hit_rate": 1.0,
        }]}, "queue": {
            "events": 1, "observed_events": 1, "unknown_events": 2,
            "sampled_events": 1, "sample_limit": 1000, "sample_truncated": False,
            "avg_age_ms": 0.0, "p95_age_ms": 0.0, "max_age_ms": 0.0,
        }},
    })

    operation = result["by_operation"][0]
    assert operation["duration_observed_events"] == 2
    assert operation["duration_unknown_events"] == 1
    assert operation["avg_ms"] == 40.0
    assert result["summary"]["duration_observed_events"] == 2
    assert result["summary"]["duration_unknown_events"] == 1
    assert result["summary"]["queue_wait_observed_events"] == 2
    assert result["summary"]["queue_wait_unknown_events"] == 1
    assert result["summary"]["model_load_duration_observed_events"] == 1
    assert result["summary"]["model_load_duration_unknown_events"] == 1
    assert result["decision_grade"]["cache"][0]["cache_hit_unknown_events"] == 1
    assert result["decision_grade"]["cache"][0]["coalesced_observed_events"] == 1
    assert result["queue"]["observed_events"] == 1
    assert result["queue"]["unknown_events"] == 2
    assert result["queue"]["avg_age_ms"] == 0.0
    assert result["queue"]["sample_truncated"] is False


def _wire_measure(result: object) -> tuple[int, dict, dict | None]:
    assert isinstance(result, tuple)
    contents, structured = result
    text = contents[0].text
    wire = {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": False,
    }
    return json_tokens(wire), json.loads(text), structured


@pytest.mark.parametrize("profile", ["", "compact", "minimal"])
def test_readiness_wire_omits_backend_telemetry_and_respects_budget(
    monkeypatch: pytest.MonkeyPatch, profile: str
) -> None:
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda _state_dir: OperationalModeSnapshot("active", 0, None),
    )
    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda _path, timeout=None: {
        "hub_online": True, "version": "test", "ollama_online": True, "scheduler": {},
        "report": _telemetry_report()})
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **_kwargs: None)

    arguments = {
        "detail": "brief",
        "max_response_tokens": 1800,
        "reuse_key": f"status-telemetry-wire:detail:{profile or 'default'}",
    }
    if profile:
        arguments["response_profile"] = profile
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", arguments))

    wire_tokens, decoded_text, structured = _wire_measure(result)
    assert structured is not None
    assert decoded_text == structured
    assert wire_tokens <= 1800

    for payload in (decoded_text, structured):
        assert payload["success"] is True
        assert {"success", "version", "ollama_online", "active_model", "degraded"} <= payload.keys()
        assert validate_operation_output("local_ai_status", "brief", payload) is None
        assert not {"report", "summary", "hotspots", "error_fingerprints"}.intersection(payload)


def test_degraded_health_wire_keeps_http_success_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda _state_dir: OperationalModeSnapshot("active", 0, None),
    )
    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    monkeypatch.setattr(
        mcp_server.CLIENT,
        "get",
        lambda _path, timeout=None: {
            "hub_online": True,
            "version": "test",
            "ollama_online": True,
            "success": False,
            "degraded": True,
            "journal_available": False,
            "error": "private backend detail",
        },
    )
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **_kwargs: None)

    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {
        "detail": "brief",
        "response_profile": "minimal",
        "max_response_tokens": 1800,
    }))
    wire_tokens, decoded_text, structured = _wire_measure(result)

    assert structured is not None
    assert decoded_text == structured
    assert wire_tokens < 1800
    assert structured["success"] is False
    assert structured["degraded"] is True
    assert structured["status_code"] == 200
    assert "private backend detail" not in decoded_text
    assert validate_operation_output("local_ai_status", "brief", structured) is None


def test_http_aggregate_wire_preserves_metric_types_without_private_detail(monkeypatch):
    import io
    from types import SimpleNamespace
    from local_ai_hub import http_server
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, debug_traces=SimpleNamespace(enabled=False)))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path, handler.headers, handler.wfile = "/api/telemetry/report", {}, io.BytesIO()
    handler._telemetry_finished = handler._debug_trace_finished = True
    handler.send_response = handler.send_header = lambda *args: None
    handler.end_headers = handler._common_headers = lambda: None
    handler._finish_debug_trace = lambda *args: None
    handler._send(200, {"success": True, "report": _telemetry_report()})
    report = json.loads(handler.wfile.getvalue())["report"]
    assert isinstance(report["summary"]["events"], int)
    assert isinstance(report["summary"]["avg_duration_ms"], float)
    assert isinstance(report["summary"]["net_cloud_token_delta_est"], float)
    assert report["summary"]["cache_hits"] == 30
    assert "hotspots" not in report
    assert "error_fingerprints" not in report


@pytest.mark.parametrize("diagnostics_enabled", [False, True])
def test_live_status_wire_gates_last_attempt_detail_but_preserves_counts(monkeypatch, diagnostics_enabled):
    import io
    from types import SimpleNamespace
    from local_ai_hub import http_server

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={}, debug_traces=SimpleNamespace(enabled=diagnostics_enabled),
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/live/status?scope=process"
    handler.headers = {}
    handler.wfile = io.BytesIO()
    handler._telemetry_finished = handler._debug_trace_finished = True
    handler.send_response = handler.send_header = lambda *args: None
    handler.end_headers = handler._common_headers = lambda: None
    handler._finish_debug_trace = lambda *args: None

    payload = {
        "success": True,
        "observability": {
            "by_model_page": {"limit": 100, "returned_count": 1, "total": 101, "truncated": True},
            "auxiliary_by_model_page": {"limit": 100, "returned_count": 1, "total": 1, "truncated": False},
            "auxiliary_attempts_status": "observed",
            "auxiliary_by_model": [{
                "operation": "auxiliary.embedding",
                "model": "synthetic-embedding",
                "attempts": 3,
                "last_attempt_at": 124.0,
                "last_attempt_status": "success",
                "last_attempt_error_type": None,
            }],
            "by_model": [{
            "model": "synthetic-model",
            "calls": 4,
            "inference_attempts": 2,
            "cache_or_coalesced_calls": 1,
            "inference_attempts_status": "observed",
            "last_attempt_at": 123.0,
            "last_attempt_status": "failure",
            "last_attempt_success": False,
            "last_attempt_error_type": "http_503",
            }],
        },
    }
    handler._send(200, payload)

    response = json.loads(handler.wfile.getvalue())
    assert response["observability"]["by_model_page"] == payload["observability"]["by_model_page"]
    assert response["observability"]["auxiliary_by_model_page"] == payload["observability"]["auxiliary_by_model_page"]
    assert response["observability"]["auxiliary_attempts_status"] == "observed"
    auxiliary_row = response["observability"]["auxiliary_by_model"][0]
    assert auxiliary_row["operation"] == "auxiliary.embedding"
    assert auxiliary_row["attempts"] == 3
    row = response["observability"]["by_model"][0]
    assert row["calls"] == 4
    assert row["inference_attempts"] == 2
    assert row["cache_or_coalesced_calls"] == 1
    assert row["inference_attempts_status"] == "observed"
    detail_fields = {
        "last_attempt_at", "last_attempt_status", "last_attempt_success", "last_attempt_error_type",
    }
    if diagnostics_enabled:
        assert auxiliary_row["last_attempt_status"] == "success"
        assert auxiliary_row["last_attempt_error_type"] is None
        assert {field: payload["observability"]["by_model"][0][field] for field in detail_fields} == {
            field: row[field] for field in detail_fields
        }
    else:
        assert not {"last_attempt_at", "last_attempt_status", "last_attempt_error_type"}.intersection(auxiliary_row)
        assert not detail_fields.intersection(row)


@pytest.mark.parametrize("profile", ["", "compact", "minimal"])
def test_status_telemetry_wire_rejects_retired_action_selector(
    monkeypatch: pytest.MonkeyPatch, profile: str,
) -> None:
    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda _state_dir: OperationalModeSnapshot("active", 0, None),
    )
    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **_kwargs: None)

    def forbidden_get(*_args, **_kwargs):
        raise AssertionError("invalid selector must reject before HTTP dispatch")

    monkeypatch.setattr(mcp_server.CLIENT, "get", forbidden_get)
    arguments = {"action": "telemetry", "max_response_tokens": 1800}
    if profile:
        arguments["response_profile"] = profile
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", arguments))
    wire_tokens, decoded_text, structured = _wire_measure(result)
    assert decoded_text == structured
    assert wire_tokens <= 1800
    assert structured["success"] is False
    assert structured["status_code"] == 400
    assert "action" in structured["error"]
    assert structured["terminal"] is True
    assert structured["retryable"] is False
