from types import SimpleNamespace

import pytest

from local_ai_hub.agent_diagnostics import (
    detailed_diagnostics_enabled,
    project_agent_response,
    project_status_response,
)
from local_ai_hub.agent_surface import diagnostics_disabled_response


def test_disabled_diagnostics_point_to_desktop_settings():
    message = diagnostics_disabled_response()["error"]
    guidance = message.casefold()
    assert all(term in guidance for term in ("desktop", "settings", "telemetry", "detailed telemetry"))
    assert "Local AI Hub Desktop Settings" in message
    assert "Telemetry > Detailed telemetry" in message


def test_job_age_and_queue_age_follow_the_same_diagnostic_setting():
    result = {"state": "queued", "job_age_ms": 55, "queue_age_ms": 55, "admission": {"queue_age_ms": 55}}
    assert project_agent_response(result, enabled=True) == result
    minimal = project_agent_response(result, enabled=False)
    assert minimal["state"] == "queued"
    assert "job_age_ms" not in minimal and "queue_age_ms" not in minimal
    assert "queue_age_ms" not in minimal.get("admission", {})


def test_normal_response_keeps_decisions_and_evidence_without_internal_metrics():
    result = {
        "success": False, "terminal": True, "retryable": False,
        "error": "invalid root", "request_id": "request-1", "root": "C:/repo",
        "evidence_ids": ["E123"], "next_action": "choose an authorized root",
        "has_more": True, "next_offset": 3, "stale": True,
        "duration_ms": 12.5,
        "response_budget": {"requested_tokens": 800, "returned_tokens": 200},
        "_token_accounting": {"raw_response_tokens_est": 123},
        "phase_timings_ms": {"retrieval": 20},
        "token_efficiency": {"protocol_tokens_est": 100},
        "pipeline": {"stages": ["lexical"]},
        "results": [{"path": "a.py", "line": 7, "model_debug": "hidden"}],
    }
    projected = project_agent_response(result, enabled=False)
    assert projected == {
        key: value for key, value in result.items()
        if key not in {"request_id", "response_budget", "_token_accounting", "phase_timings_ms", "token_efficiency", "pipeline", "results"}
    } | {"results": [{"path": "a.py", "line": 7}]}
    assert projected["duration_ms"] == 12.5
    assert result["results"][0]["model_debug"] == "hidden"


def test_checkpoint_projection_keeps_safe_empty_fields_and_hides_heartbeat():
    result = {
        "success": True,
        "task": {
            "heartbeat_expires_at": 123.0,
            "checkpoint": {"blockers": [], "state_data_omitted": ["private"]},
        },
    }
    assert project_agent_response(result, enabled=False) == {
        "success": True,
        "task": {"checkpoint": {"blockers": [], "state_data_omitted": ["private"]}},
    }


def test_budget_rejection_keeps_only_safe_required_token_counts():
    result = {
        "success": False,
        "error_code": "response_budget_too_small",
        "required_tokens": 24,
    }

    assert project_agent_response(result, enabled=False) == {
        "success": False,
        "error_code": "response_budget_too_small",
        "required_tokens": 24,
    }


def test_coverage_contract_keeps_scope_completeness_without_exposing_other_diagnostics():
    result = {
        "success": True,
        "coverage": {
            "scan_complete_within_scope": True,
            "inventory_omissions_unknown": True,
            "max_depth": 12,
        },
    }

    assert project_agent_response(result, enabled=False) == {
        "success": True,
        "coverage": {
            "scan_complete_within_scope": True,
            "inventory_omissions_unknown": True,
        },
    }


def test_request_history_keeps_latency_when_detailed_diagnostics_are_disabled():
    result = {
        "observability": {"recent_http": [{
            "action": "/api/search", "status_code": 200, "duration_ms": 411.5,
        }]},
        "phase_timings_ms": {"retrieval": 400.0},
        "trace": {"request": {"body": "private"}},
    }

    projected = project_agent_response(result, enabled=False)

    assert projected["observability"]["recent_http"][0]["duration_ms"] == 411.5
    assert "phase_timings_ms" not in projected
    assert "trace" not in projected


def test_recovery_inventory_can_preserve_record_ids_through_agent_projection():
    result = {"requests": [{"request_id": "req-record-1", "action": "/api/status"}]}
    assert "request_id" not in project_agent_response(result, enabled=False)["requests"][0]
    projected = project_agent_response(result, enabled=False, extra_fields=["request_id"])
    assert projected["requests"][0]["request_id"] == "req-record-1"
def test_compact_search_keeps_incomplete_coverage_status_but_hides_hint_diagnostics():
    result = {
        "coverage_complete": False,
        "has_more": False,
        "path_hint_usage": {"used": 1, "paths": ["private.py"]},
    }

    projected = project_agent_response(result, enabled=False)

    assert projected["coverage_complete"] is False
    assert "path_hint_usage" not in projected


def test_diagnostic_mode_keeps_detail_but_never_exposes_private_accounting():
    result = {"success": True, "debug": {"trace": "complete"}, "_token_accounting": {"internal": 1}}
    assert project_agent_response(result, enabled=True) == {
        "success": True, "debug": {"trace": "complete"},
    }


def test_user_memory_settings_and_compiler_diagnostics_remain_intact():
    result = {
        "value": {"debug": True, "telemetry": {"example": 1}},
        "settings": {"telemetry.mode": "minimal"},
        "state_data": {"raw": "user data"},
        "diagnostics": [{"path": "a.py", "line": 4, "message": "undefined name"}],
    }
    assert project_agent_response(result, enabled=False) == result


def test_plan_documents_preserve_spec_revision_identity():
    result = {
        "success": True,
        "plan": {"spec_refs": [{"path": "docs/spec.md", "revision": {
            "kind": "working", "content_sha256": "a" * 64,
        }}]},
        "content_sha256": "b" * 64,
    }

    projected = project_agent_response(result, enabled=False)

    assert projected["plan"]["spec_refs"][0]["revision"]["content_sha256"] == "a" * 64
    assert "content_sha256" not in projected
def test_task_handoff_ancestry_survives_projection_without_other_private_state():
    lineage = {
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "handoff_id": "handoff-original", "handoff_revision": "a" * 64,
        "origin_task_id": "original-task", "attempt_id": "resumed-task",
        "preview_digest": "b" * 64,
    }
    state = {
        "_portable_attempt": lineage, "_agent_task_scope": {"version": 4},
        "contract_revision": 1, "_private_state": {"secret": "private-value"},
        "_pending_fenced_work": {"lease_id": "private-lease"},
    }
    source = {"success": True, "task": {"checkpoint": {"state_data": state}}}

    projected = project_agent_response(source, enabled=False)

    assert projected["task"]["checkpoint"]["state_data"] == {
        "_portable_attempt": lineage, "_agent_task_scope": {"version": 4}, "contract_revision": 1,
    }
    assert source["task"]["checkpoint"]["state_data"] == state
    assert "private-value" not in str(projected) and "private-lease" not in str(projected)


def test_pipeline_failure_and_requested_step_results_are_actionable():
    result = {"pipeline": {"stages": ["rag"], "ollama_calls": 1, "degraded": True,
                           "error": "index unavailable"}}
    assert project_agent_response(result, enabled=False) == {
        "pipeline": {"degraded": True, "error": "index unavailable"},
    }
    steps = {"pipeline": {"results": [{"success": True, "text": "done"}]}}
    assert project_agent_response(steps, enabled=False) == steps


def test_live_runtime_toggle_is_rechecked_without_restarting_mcp(tmp_path):
    runtime = tmp_path / "config.runtime.toml"
    config = {"telemetry": {"mode": "minimal"}, "_runtime_override_path": str(runtime)}
    assert detailed_diagnostics_enabled(config) is False
    runtime.write_text('[telemetry]\nmode = "full"\n', encoding="utf-8")
    assert detailed_diagnostics_enabled(config) is True
    runtime.write_text('[telemetry]\nmode = "minimal"\n', encoding="utf-8")
    assert detailed_diagnostics_enabled(config) is False
    runtime.write_text("malformed TOML!", encoding="utf-8")
    assert detailed_diagnostics_enabled(config) is False


def test_runtime_reset_does_not_restore_a_stale_startup_true(tmp_path):
    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    base.write_text('[telemetry]\nmode = "minimal"\n', encoding="utf-8")
    runtime.write_text('[telemetry]\nmode = "full"\n', encoding="utf-8")
    config = {"telemetry": {"mode": "full"}, "_config_path": str(base),
              "_runtime_override_path": str(runtime)}
    assert detailed_diagnostics_enabled(config) is True
    runtime.unlink()
    assert detailed_diagnostics_enabled(config) is False


@pytest.mark.parametrize("enabled", [False, None, "true", 1])
def test_diagnostics_gate_requires_explicit_boolean_true(enabled):
    assert detailed_diagnostics_enabled({}, store=SimpleNamespace(enabled=enabled)) is False


def test_live_store_is_authoritative_over_startup_config():
    assert detailed_diagnostics_enabled(
        {"telemetry": {"mode": "full"}}, store=SimpleNamespace(enabled=False),
    ) is False


def test_compact_status_keeps_dependency_health_but_hides_probe_details():
    value = {
        "dependency_status": {
            "preprocessing.status": {
                "degraded": True,
                "deadline_ms": 1000,
                "reason": "probe_timeout",
                "error_type": "TimeoutError",
            },
            "preprocessing": {
                "status": {
                    "degraded": False,
                    "deadline_ms": 1000,
                    "reason": "probe_error",
                    "error_type": "RuntimeError",
                },
                "stats": {"degraded": False, "dependency_cached": True},
            },
        },
    }

    assert project_status_response(value, enabled=False) == {
        "dependency_status": {
            "preprocessing.status": {"degraded": True},
            "preprocessing": {
                "status": {"degraded": False},
            },
        },
    }
    assert project_status_response(value, enabled=True) == value


@pytest.mark.parametrize("arguments", [
    {}, {"response_profile": "debug"}, {"extra_fields": ["telemetry", "raw_model_output"]},
    {"action": "diagnostics"},
])
def test_mcp_callers_cannot_override_disabled_diagnostics(monkeypatch, arguments):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "minimal"}})
    result = mcp_server._agent_output(
        {"success": True, "text": "answer", "telemetry": {"requests": 2}, "raw_model_output": "hidden"},
        "local_ai_repo", arguments,
    )
    assert result == {"success": True, "text": "answer"}


def test_agent_diagnostics_flag_cannot_override_minimal_telemetry(monkeypatch):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(
        mcp_server, "CFG", {"telemetry": {"mode": "minimal", "agent_diagnostics": True}},
    )
    result = mcp_server._agent_output(
        {"success": True, "text": "answer", "telemetry": {"requests": 2}},
        "local_ai_repo", {},
    )
    assert result == {"success": True, "text": "answer"}


def test_mcp_wire_filter_catches_accounting_added_by_pagination(monkeypatch):
    import json
    from local_ai_hub import mcp_server
    from local_ai_hub.token_accounting import json_tokens

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "minimal"}})
    contents, structured = mcp_server._mcp_budget_payload(
        "local_ai_repo", {"action": "code_index", "max_response_tokens": 1600},
        {"success": True, "root": "C:/repo", "query": "thing", "symbols": [
            {"name": "thing", "path": "a.py", "line": 3},
        ], "total_matches": 1, "returned_count": 1, "has_more": False,
         "_token_accounting": {"raw_response_tokens_est": 500}},
    )
    assert "_token_accounting" not in structured
    assert "token_efficiency" not in structured
    assert json.loads(contents[0].text) == structured
    assert structured["symbols"][0]["name"] == "thing"
    wire = {"content": [{"type": "text", "text": contents[0].text}],
            "structuredContent": structured, "isError": False}
    assert "response_budget" not in structured
    assert json_tokens(wire) <= 1600


def test_mcp_wire_filter_strips_accounting_from_text_mirror_with_request_id(monkeypatch):
    import json
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "minimal"}})
    contents, structured = mcp_server._mcp_budget_payload(
        "local_ai_repo",
        {"action": "search", "query": "ACCOUNTING_KEY", "response_profile": "minimal", "limit": 1},
        {
            "success": True,
            "request_id": "req_123",
            "results": [{"path": "a.py", "start_line": 1, "end_line": 2, "text": "x"}],
            "returned_count": 1,
            "count": 1,
            "has_more": False,
            "limit": 1,
            "offset": 0,
            "coverage": {"complete": False},
            "truncated": True,
            "truncation": {"results": True},
            "total_matches": None,
        },
    )
    assert "_token_accounting" not in structured
    assert structured["request_id"] == "req_123"
    assert "_token_accounting" not in json.loads(contents[0].text)
    assert json.loads(contents[0].text) == structured


def test_detailed_wire_accounting_uses_the_final_sanitized_response(monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.token_accounting import json_tokens, tool_request_tokens

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "full", "agent_diagnostics": True}})
    arguments = {"action": "code_index", "response_profile": "debug", "max_response_tokens": 2400}
    contents, structured = mcp_server._mcp_budget_payload("local_ai_repo", arguments, {
        "success": True, "root": "C:/repo", "query": "thing",
        "symbols": [{"name": "thing", "path": "a.py", "line": 3}],
        "total_matches": 1, "returned_count": 1, "has_more": False,
        "token_efficiency": {"protocol_tokens_est": 1},
    })
    wire = {"content": [{"type": "text", "text": contents[0].text}],
            "structuredContent": structured, "isError": False}
    returned = json_tokens(wire)
    assert "_token_accounting" not in structured
    assert structured["response_budget"]["returned_tokens"] == returned
    assert structured["token_efficiency"]["protocol_tokens_est"] == (
        tool_request_tokens("local_ai_repo", arguments) + returned
    )


def test_background_debug_traces_do_not_leak_into_agent_mcp_wire(monkeypatch):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "full"}})
    arguments = {"action": "code_index", "max_response_tokens": 2400}
    contents, structured = mcp_server._mcp_budget_payload("local_ai_repo", arguments, {
        "success": True, "root": "C:/repo", "query": "thing",
        "symbols": [{"name": "thing", "path": "a.py", "line": 3}],
        "total_matches": 1, "returned_count": 1, "has_more": False,
        "phase_timings_ms": {"retrieval": 10},
        "token_efficiency": {"protocol_tokens_est": 1},
    })
    assert "phase_timings_ms" not in structured
    assert "token_efficiency" not in structured


@pytest.mark.parametrize("enabled", [False, True])
def test_http_filters_wire_only_and_keeps_full_local_trace(monkeypatch, enabled):
    import io
    import json
    from local_ai_hub import http_server

    app = SimpleNamespace(
        config={"agent_output": {"detailed_diagnostics": enabled}},
        debug_traces=SimpleNamespace(enabled=enabled),
    )
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/repo/context"
    handler.headers = {}
    handler._agent_response_profile = "debug"
    handler._telemetry_finished = True
    handler._debug_trace_finished = True
    handler.wfile = io.BytesIO()
    handler.send_response = lambda _status: None
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda: None
    handler._close_trace_context = lambda: None
    recorded = []
    handler._finish_debug_trace = lambda _status, data: recorded.append(data)
    original = {"success": True, "text": "answer", "model_debug": "full detail",
                "phase_timings_ms": {"retrieval": 2},
                "response_budget": {"requested_tokens": 800, "returned_tokens": 0}}
    handler._send(200, original)
    wire = json.loads(handler.wfile.getvalue())
    assert ("model_debug" in wire) is enabled
    assert ("phase_timings_ms" in wire) is enabled
    assert wire["text"] == "answer"
    from local_ai_hub.token_accounting import json_tokens
    if enabled:
        assert wire["response_budget"]["returned_tokens"] == json_tokens(wire)
    else:
        assert "response_budget" not in wire
    assert recorded == [original]


@pytest.mark.parametrize("path", [
    "/api/debug-traces", "/api/debug-traces/old-trace", "/api/debug-traces/old-trace/metrics",
    "/api/telemetry/timeline", "/api/logs/sources", "/api/logs/tail",
])
def test_disabled_detail_routes_do_not_read_retained_payloads(monkeypatch, path):
    from local_ai_hub import http_server

    def forbidden(*_args, **_kwargs):
        pytest.fail("disabled diagnostics must not read retained payloads")

    store = SimpleNamespace(enabled=False, list=forbidden, detail=forbidden,
                            request_id_for_trace=forbidden)
    app = SimpleNamespace(config={}, debug_traces=store,
                          telemetry=SimpleNamespace(tail=forbidden, timeline=forbidden))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler.headers = {}
    handler._reject_identity_fields = lambda *_args: True
    handler._require_authorized = lambda *_args: True
    handler._begin_trace = lambda *_args: None
    responses = []
    handler._send = lambda status, data, **_kwargs: responses.append((status, data))
    handler.do_GET()
    assert len(responses) == 1
    status, data = responses[0]
    if path == "/api/debug-traces":
        assert status == 200
        assert data["enabled"] is False
        assert data["items"] == []
    else:
        assert status == 409
        assert data["error_code"] == "detailed_diagnostics_disabled"


def test_laya_runtime_output_history_is_not_gated_as_operator_diagnostics():
    from local_ai_hub.agent_surface import diagnostic_http_operation, diagnostic_mcp_operation

    payload = {
        "action": "curate_dataset",
        "root": "C:/repo",
        "laya_operation": {"action": "runtime_output_history", "candidate_id": "candidate-1"},
    }
    assert diagnostic_mcp_operation("local_ai_coord", payload) is False
    assert diagnostic_http_operation("POST", "/api/agent-state/tasks", payload) is False


def test_context_budget_totals_survive_repeated_projection_without_diagnostics():
    result = {
        "success": True, "max_tokens": 200, "total_tokens": 26,
        "file_breakdown": [{"path": "example.py", "est_tokens": 26}],
        "token_count_provenance": {"scope": "sum_of_decoded_file_counts", "exact": True},
        "slice_recommendations_estimated": True,
    }
    projected = project_agent_response(result, enabled=False)
    assert project_agent_response(projected, enabled=False)["total_tokens"] == 26
    assert projected["token_count_provenance"]["exact"] is True
    assert "total_tokens" not in project_agent_response({"total_tokens": 26}, enabled=False)
