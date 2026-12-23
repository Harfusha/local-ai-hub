from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_accounting import _ProtocolAccountingReporter
from local_ai_hub.client import CURRENT_REQUEST_ATTEMPTS
from local_ai_hub.mcp_instrumentation import _instrumented_tool, _mcp_http_request_id
from local_ai_hub.telemetry import TelemetryStore


def test_mcp_http_request_id_is_exact_and_requires_detailed_diagnostics() -> None:
    response = {"success": True, "request_id": "req_123456abcdef"}

    assert _mcp_http_request_id(
        "local_ai_repo", "solve", response, diagnostics_enabled=True,
        attempts=[("req_123456abcdef", 1)],
    ) == "req_123456abcdef"
    assert _mcp_http_request_id(
        "local_ai_task", "reason", response, diagnostics_enabled=True,
        attempts=[("req_123456abcdef", 1)],
    ) == "req_123456abcdef"
    assert _mcp_http_request_id(
        "local_ai_repo", "solve", response, diagnostics_enabled=False,
    ) == ""
    assert _mcp_http_request_id(
        "local_ai_repo", "search", response, diagnostics_enabled=True,
        attempts=[("req_123456abcdef", 1)],
    ) == ""
    assert _mcp_http_request_id(
        "local_ai_repo", "solve", response, diagnostics_enabled=True,
        attempts=[("req_fedcba654321", 1)],
    ) == ""
    assert _mcp_http_request_id(
        "local_ai_repo", "solve", {"request_id": "caller supplied"}, diagnostics_enabled=True,
        attempts=[("req_123456abcdef", 1)],
    ) == ""


@pytest.mark.parametrize("diagnostics_enabled", [False, True])
def test_instrumented_solve_persists_only_the_matching_http_attempt(
    monkeypatch, tmp_path, diagnostics_enabled: bool,
) -> None:
    recorded = []
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_args, **_kwargs: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _path: SimpleNamespace(mode="active"))
    monkeypatch.setattr(mcp_server, "_classify_mcp_operation", lambda *_args: ("repo", False))
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: diagnostics_enabled)
    monkeypatch.setattr(mcp_server, "diagnostic_mcp_operation", lambda *_args: False)
    monkeypatch.setattr(mcp_server, "_agent_output", lambda value, *_args, **_kwargs: value)
    monkeypatch.setattr(mcp_server, "validate_operation_output", lambda *_args: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kwargs: recorded.append(kwargs))
    monkeypatch.setattr(
        mcp_server,
        "CONTEXT_LEDGER",
        SimpleNamespace(record=lambda **_kwargs: None, adaptive_profile=lambda profile: profile),
    )

    @_instrumented_tool(mcp_server)
    def local_ai_repo(action):
        attempts = CURRENT_REQUEST_ATTEMPTS.get()
        request_id = "req_123456abcdef"
        if attempts is not None:
            attempts.append((request_id, 1))
        return {"success": True, "request_id": request_id}

    assert local_ai_repo(action="solve")["success"] is True
    assert len(recorded) == 1
    assert recorded[0]["include_request_id"] is diagnostics_enabled
    assert recorded[0]["attribution_request_id"] == (
        "req_123456abcdef" if diagnostics_enabled else ""
    )


def test_tool_outcome_and_provider_attempt_share_request_id_without_payload(tmp_path) -> None:
    request_id = "req_123456abcdef"
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_tool_accounting({
            "tool": "local_ai_repo",
            "operation": "solve",
            "operation_outcome": "used",
            "request_id": request_id,
        })
        store.record_http(
            request_id=request_id,
            trace_id=request_id,
            action="/api/solve/repo",
            status_code=200,
            success=True,
        )
        store.record_stage(
            request_id=request_id,
            trace_id=request_id,
            action="solve",
            model="safe-model",
            stage="inference_attempt",
            success=True,
        )
        assert store.flush(10)
        rows = [
            row for row in store.get_timeline_page(limit=20)["timeline"]
            if row["request_id"] == request_id
        ]
    finally:
        store.close()

    tool = next(row for row in rows if row["event_type"] == "tool_accounting")
    http = next(row for row in rows if row["event_type"] == "http")
    attempt = next(row for row in rows if row["stage"] == "inference_attempt")
    assert tool["action"] == "local_ai_repo"
    assert tool["task_type"] == "solve"
    assert tool["stage"] == "mcp_result_used"
    assert tool["success"] is True  # Accounting-write success keeps its existing meaning.
    assert http["request_id"] == attempt["request_id"] == request_id
    assert http["trace_id"] == attempt["trace_id"] == tool["trace_id"] == request_id
    assert tool["trace_id"] == request_id
    assert attempt["model"] == "safe-model"
    assert attempt["attempt_status"] == "success"
    assert all("prompt" not in row and "response" not in row for row in rows)


def test_failed_operation_outcome_does_not_change_accounting_success_semantics(tmp_path) -> None:
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_tool_accounting({
            "tool": "local_ai_task",
            "operation": "reason",
            "operation_outcome": "failed",
            "request_id": "req_654321fedcba",
        })
        assert store.flush(10)
        row = next(
            row for row in store.get_timeline_page(limit=5)["timeline"]
            if row["event_type"] == "tool_accounting"
        )
    finally:
        store.close()

    assert row["task_type"] == "reason"
    assert row["stage"] == "mcp_result_failed"
    assert row["success"] is True


def test_cached_logical_inference_does_not_create_provider_attempt_evidence(tmp_path) -> None:
    request_id = "req_abcdef123456"
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record(
            event_type="inference",
            request_id=request_id,
            action="reason",
            model="safe-model",
            cache_hit=True,
            coalesced=True,
            success=True,
        )
        assert store.flush(10)
        rows = [
            row for row in store.get_timeline_page(limit=10)["timeline"]
            if row["request_id"] == request_id
        ]
    finally:
        store.close()

    logical = [row for row in rows if row["event_type"] == "inference"]
    attempts = [row for row in rows if row["stage"] == "inference_attempt"]
    assert len(logical) == 1
    assert logical[0]["cache_hit"] is True
    assert logical[0]["coalesced"] is True
    assert attempts == []


@pytest.mark.parametrize("diagnostics_enabled", [False, True])
def test_queued_accounting_drops_request_id_if_diagnostics_were_disabled(
    monkeypatch, tmp_path, diagnostics_enabled: bool,
) -> None:
    captured = []

    class Client:
        def post(self, path, payload, **kwargs):
            captured.append((path, payload, kwargs))
            return {"success": True}

    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: diagnostics_enabled)
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda _cfg, create=False: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _path: SimpleNamespace(mode="active"))
    monkeypatch.setattr(mcp_server, "CLIENT", Client())

    _ProtocolAccountingReporter()._send([{
        "tool": "local_ai_repo",
        "operation": "solve",
        "operation_outcome": "used",
        "request_id": "req_123456abcdef",
    }])

    event = captured[0][1]["events"][0]
    assert ("request_id" in event) is diagnostics_enabled
