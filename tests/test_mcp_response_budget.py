from __future__ import annotations

import asyncio
import json
import pytest

from local_ai_hub import mcp_server
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.token_accounting import json_tokens


@pytest.fixture(autouse=True)
def isolate_budget_tests_from_background_transport(monkeypatch):
    # CLIENT.post spies cover foreground dispatch, not asynchronous telemetry.
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda event: None)


def _options(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "max_response_tokens": 260,
        "response_profile": "compact",
        "reuse_key": "repo:search:test",
        "tool": "local_ai_repo",
    }
    value.update(overrides)
    return value


def test_existing_tools_expose_response_budget_options() -> None:
    for tool in (
        mcp_server.local_ai_status,
        mcp_server.local_ai_task,
        mcp_server.local_ai_repo,
        mcp_server.local_ai_rag,
        mcp_server.local_ai_coord,
        mcp_server.local_ai_artifact,
        mcp_server.local_ai_work,
    ):
        parameters = __import__("inspect").signature(tool).parameters
        names = set(parameters)
        assert {"max_response_tokens", "response_profile", "reuse_key"} <= names
        assert parameters["max_response_tokens"].default is None






def test_telemetry_status_projection_keeps_slow_paths_and_omits_bulk_report() -> None:
    report = {
        "success": True,
        "summary": {
            "events": 10, "avg_queue_wait_ms": 700, "failure_rate": 0.1, "raw": "drop",
            "scope": "process", "summary_cache_stale": True,
            "writer": {
                "scope": "current_process", "process_started_at": 1000.0,
                "snapshot_end_at": 1010.0, "interval_seconds": 10.0,
                "attempted": 8, "accepted": 7, "rejected_overflow": 1,
                "lost_after_acceptance": 0, "processed": 7, "written": 7,
                "pending": 0, "dropped": 1, "writer_errors": 0,
                "writer_error_attempts": 0, "writer_errors_unit": "raw explanation",
                "accounting_balanced": True, "activity_observed": True,
                "accepted_rate": 0.875, "overflow_rejection_rate": 0.125,
                "post_acceptance_loss_rate": 0.0, "written_rate": 1.0,
                "pending_rate": None, "writer_error_attempts_unit": "untrusted text",
            },
        },
        "queue": {"p95_queue_age_ms": 900},
        "hotspots": [{"signal": "queue_wait"}],
        "by_operation": [{"action": "context", "avg_ms": 1200}],
        "error_fingerprints": [{"error_type": "timeout"}],
        "detail": {"omitted_sections": [
            "writer_activity_unobserved", "writer_accounting_unbalanced", "cached_summary_data",
        ]},
        "daily": [{"day": "bulk"}] * 100,
        "provider_token_usage": [{"prompt": "must not pass"}] * 100,
    }

    result = mcp_server._telemetry_status_projection({"success": True, "report": report})

    assert result["summary"]["events"] == 10
    assert result["summary"]["avg_queue_wait_ms"] == 700
    assert result["summary"]["failure_rate"] == 0.1
    assert "raw" not in result["summary"]
    assert result["queue"]["p95_queue_age_ms"] == 900
    assert result["by_operation"][0]["action"] == "context"
    assert result["summary"]["scope"] == "process"
    assert result["summary"]["summary_cache_stale"] is True
    assert result["summary"]["writer"] == {
        "scope": "current_process", "process_started_at": 1000.0,
        "snapshot_end_at": 1010.0, "interval_seconds": 10.0,
        "attempted": 8, "accepted": 7, "rejected_overflow": 1,
        "lost_after_acceptance": 0, "processed": 7, "written": 7,
        "pending": 0, "dropped": 1, "writer_errors": 0,
        "writer_error_attempts": 0, "writer_error_attempts_unit": "attempts",
        "accounting_balanced": True, "activity_observed": True,
        "accepted_rate": 0.875, "overflow_rejection_rate": 0.125,
        "post_acceptance_loss_rate": 0.0, "written_rate": 1.0,
        "pending_rate": None,
    }
    assert "writer_errors_unit" not in result["summary"]["writer"]
    assert result["detail"]["omitted_sections"] == [
        "writer_activity_unobserved", "writer_accounting_unbalanced", "cached_summary_data",
    ]
    assert "daily" not in result
    assert "provider_token_usage" not in result


def test_telemetry_writer_projection_rejects_nonfinite_and_absent_rates() -> None:
    result = mcp_server._telemetry_status_projection({
        "success": True,
        "summary": {"writer": {
            "accepted_rate": float("nan"), "written_rate": float("inf"),
            "pending_rate": None, "attempted": -1,
        }},
    })

    assert result["summary"]["writer"] == {"pending_rate": None}


def test_context_projection_keeps_actual_context_text_after_budget() -> None:
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(
        {"max_response_tokens": 220, "response_profile": "compact", "reuse_key": "ctx-budget", "tool": "local_ai_repo"}
    )
    try:
        result = mcp_server._context_pack_projection(
            {
                "success": True,
                "guarded": True,
                "context": "deterministic facts about logs",
                "context_source": "deterministic-fast",
                "contract": {"goal": "inspect logs"},
                "context_pack": {"context_id": "ctx-1", "evidence": [{"evidence_id": "E1"}]},
                "evidence_ids": ["E1"],
                "repo_revision": "rev-1",
            }
        )
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["context"] == "deterministic facts about logs"
    assert result["contract"]["goal"] == "inspect logs"
    assert result["evidence_ids"] == ["E1"]
    assert json_tokens(result) <= 220


def test_context_projection_budget_rejection_keeps_bounded_identity_and_citation() -> None:
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(
        {"max_response_tokens": 220, "response_profile": "compact", "reuse_key": "ctx-citation",
         "tool": "local_ai_repo", "extra_fields": ["response_budget"]}
    )
    try:
        result = mcp_server._context_pack_projection(
            {
                "success": True,
                "guarded": True,
                "adaptive_context_pack": {
                    "context_id": "ctx-123",
                    "repo_revision": "rev-7",
                    "changed_paths": [f"src/components/context-budget/evidence-{index:02d}.py" for index in range(32)],
                    "evidence": [
                        {
                            "evidence_id": "E123",
                            "path": "src/main.py",
                            "start_line": 4,
                            "end_line": 6,
                            "source": "deterministic",
                            "content": "private detail " * 500,
                        }
                        for _ in range(12)
                    ],
                    "warnings": [
                        {"code": "scope_drift", "message": "large warning " * 500}
                        for _ in range(12)
                    ],
                },
            },
            extra_fields=["response_budget"],
        )
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert json_tokens(result) <= 220
    assert result["response_budget"]["original_tokens"] > 220
    assert result["response_budget"]["requested_tokens"] == 220
    assert result["response_budget"]["returned_tokens"] == json_tokens(result)
    assert result["context_id"] == "ctx-123"
    assert result["repo_revision"] == "rev-7"
    assert result["evidence_ids"] == ["E123"]
    assert result["adaptive_context_pack"]["evidence"][0] == {
        "evidence_id": "E123",
        "path": "src/main.py",
        "start_line": 4,
        "end_line": 6,
        "source": "deterministic",
    }
    assert "content" not in repr(result["adaptive_context_pack"])


def test_context_projection_preserves_incomplete_degraded_task_context() -> None:
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(
        {"max_response_tokens": 512, "response_profile": "compact", "reuse_key": "ctx-partial", "tool": "local_ai_repo"}
    )
    try:
        result = mcp_server._context_pack_projection({
            "success": False,
            "guarded": True,
            "status_code": 503,
            "terminal": False,
            "retryable": True,
            "stop_code": "context_task_context_incomplete",
            "degraded": True,
            "degraded_reason": "repository_context_unavailable",
            "task_context": {
                "success": False,
                "complete": False,
                "partial": True,
                "text": "Agent OS checkpoint remains available",
                "repository": {
                    "success": False,
                    "degraded": True,
                    "degraded_reason": "repository_context_unavailable",
                },
            },
        })
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["success"] is False
    assert result["status_code"] == 503
    assert result["retryable"] is True
    assert result["stop_code"] == "context_task_context_incomplete"
    assert result["task_context"]["complete"] is False
    assert "Agent OS checkpoint remains available" in result["task_context"]["text"]
    assert result["task_context"]["repository"]["degraded"] is True
    assert json_tokens(result) <= 512

def test_mcp_compact_applies_aggregate_budget(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    value = {
        "success": True,
        "summary": "summary",
        "artifact_id": "artifact-1",
        "results": [{"path": f"src/{i}.py", "text": "x" * 500} for i in range(30)],
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options())
    try:
        result = mcp_server._compact(value, "search")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert json_tokens(result) <= 300
    assert result["artifact_id"] == "artifact-1"
    assert result["response_budget"]["truncated"] is True


def test_async_job_status_compaction_preserves_lifecycle_fields(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    value = {
        "success": True,
        "job_id": "job-123",
        "state": "completed",
        "artifact_id": "artifact-123",
        "cancel_requested": False,
        "wait_timeout_seconds": 0.0,
        "results": [{"text": "x" * 2000} for _ in range(20)],
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        max_response_tokens=180, tool="local_ai_task", reuse_key="async-status-budget",
    ))
    try:
        result = mcp_server._compact(value, "status")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["job_id"] == "job-123"
    assert result["state"] == "completed"
    assert result["artifact_id"] == "artifact-123"
    assert result["cancel_requested"] is False
    assert result["wait_timeout_seconds"] == 0.0


def test_mcp_compact_reuses_unchanged_payload(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", mcp_server.OrderedDict())
    value = {
        "success": True,
        "summary": "summary",
        "artifact_id": "artifact-1",
        "results": [{"path": f"src/{i}.py", "text": "x" * 500} for i in range(30)],
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options())
    try:
        first = mcp_server._compact(value, "search")
        second = mcp_server._compact(value, "search")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert first["response_budget"]["truncated"] is True
    assert second["reused"] is True
    assert "results" not in second


def test_mcp_compact_delta_profile_returns_changed_payload_only(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", mcp_server.OrderedDict())
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(response_profile="delta"))
    try:
        mcp_server._compact({"success": True, "summary": "old", "items": ["a"]}, "search")
        result = mcp_server._compact({"success": True, "summary": "new", "items": ["b"]}, "search")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["success"] is True
    assert result["delta"]["changed"] == {"summary": "new", "items": ["b"]}
    assert result["result_id"]


def test_mcp_compact_respects_128_token_budget(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(max_response_tokens=128))
    try:
        result = mcp_server._compact({"success": True, "summary": "x" * 2000}, "search")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["response_budget"]["requested_tokens"] == 128
    assert result["response_budget"]["returned_tokens"] <= 128


@pytest.mark.parametrize("limit", [0, 64])
def test_public_explicit_subminimum_budget_is_rejected_before_dispatch(monkeypatch, limit) -> None:
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: calls.append((args, kwargs)))
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_artifact", {
        "action": "list", "max_response_tokens": limit,
    }))

    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["terminal"] is True and result["retryable"] is False
    assert result["error"] == "max_response_tokens must be >= 128 for action='list'"
    assert all(args[0] == "/api/telemetry/tool-accounting" for args, _ in calls)


@pytest.mark.parametrize("profile", [None, "minimal", "compact", "standard", "delta", "debug"])
def test_call_tool_response_budget_visibility_obeys_explicit_profile(profile, monkeypatch, mcp_diagnostics_enabled) -> None:
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kw: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *a, **kw: None)
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda config, arguments=None: True)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda path: {
        "success": True, "hub_online": True, "version": "test",
        "response_budget": {"requested_tokens": 640, "returned_tokens": 20},
    })
    arguments = {"detail": "brief", "max_response_tokens": 640, "extra_fields": ["response_budget"]}
    if profile is not None:
        arguments["response_profile"] = profile

    contents, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", arguments))

    text_value = json.loads(contents[0].text)
    assert isinstance(structured, dict)
    assert ("response_budget" in text_value) is (profile == "debug")
    assert ("response_budget" in structured) is (profile == "debug")
    assert text_value == structured


def test_call_tool_context_budget_visibility_with_explicit_debug_diagnostics(monkeypatch, tmp_path, mcp_diagnostics_enabled) -> None:
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kw: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *a, **kw: None)
    monkeypatch.setattr(
        mcp_server, "agent_diagnostics_enabled",
        lambda config, arguments=None: bool(arguments and arguments.get("response_profile") == "debug"),
    )
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda path, payload, **kwargs: {
            "success": True,
            "context": "bounded repository context",
            "evidence": [],
            "document": {"response_budget": {"owner": "user", "value": 7}},
            "response_budget": {"requested_tokens": 640, "returned_tokens": 24},
        })

    results = []
    for profile in (None, "debug"):
        arguments = {
            "action": "context", "root": str(tmp_path), "mode": "adaptive",
            "query": "Inspect this repository", "max_response_tokens": 640,
            "extra_fields": ["response_budget"],
        }
        if profile is not None:
            arguments["response_profile"] = profile
        contents, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", arguments))

        text_value = json.loads(contents[0].text)
        assert isinstance(structured, dict)
        assert text_value == structured
        assert json_tokens(text_value) <= 640
        assert ("response_budget" in text_value) is (profile == "debug")
        results.append(text_value)

    assert results[0]["context"] == "bounded repository context"
    assert results[1]["context"] == "bounded repository context"
    assert results[0]["document"]["response_budget"] == {"owner": "user", "value": 7}


def test_call_tool_paged_response_omits_response_budget_and_mirrors_structured_content(tmp_path) -> None:
    source = '{"document":{"response_budget":{"owner":"user"}}}\n' + "line payload\n" * 399
    path = tmp_path / "source.txt"
    path.write_bytes(source.encode("utf-8"))
    contents, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_artifact", {
        "action": "source", "root": str(tmp_path), "path": path.name,
        "line_start": 1, "line_end": 200, "max_chars": 2000,
        "max_response_tokens": 512, "response_profile": "compact",
    }))

    text_value = json.loads(contents[0].text)
    assert isinstance(structured, dict)
    assert text_value == structured
    assert "response_budget" not in text_value
    assert text_value["truncated"] is True
    assert text_value["next_offset"] == len(text_value["text"])
    assert source.startswith(text_value["text"])
    assert '"response_budget":{"owner":"user"}' in text_value["text"]


def test_call_tool_identity_rejection_keeps_retry_contract_without_budget_envelope(tmp_path) -> None:
    path = tmp_path / "source.txt"
    path.write_text("line payload\n" * 400, encoding="utf-8")
    contents, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_artifact", {
        "action": "source", "root": str(tmp_path), "path": path.name,
        "line_start": 1, "line_end": 200, "max_chars": 2000,
        "max_response_tokens": 128,
    }))

    assert isinstance(structured, dict)
    assert contents[0].text == "Required source identity exceeds response budget"
    assert structured["success"] is False
    assert structured["status_code"] == 413
    assert structured["terminal"] is True and structured["retryable"] is False
    assert structured["error"] == contents[0].text
    assert "response_budget" not in structured


def test_http_mcp_response_budget_visibility_obeys_explicit_profile(monkeypatch, mcp_diagnostics_enabled) -> None:
    import copy
    from starlette.testclient import TestClient
    from local_ai_hub.mcp_http import create_app

    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kw: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *a, **kw: None)
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda config, arguments=None: True)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda path: {
        "success": True, "hub_online": True, "version": "test",
        "response_budget": {"requested_tokens": 640, "returned_tokens": 20},
    })
    isolated_server = copy.copy(mcp_server.mcp)
    isolated_server._session_manager = None
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(create_app(server=isolated_server), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        initialized = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        })
        assert initialized.status_code == 200
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        results = []
        profiles = (None, "minimal", "compact", "standard", "delta", "debug")
        for request_id, profile in enumerate(profiles, start=2):
            arguments = {"detail": "brief", "max_response_tokens": 640, "extra_fields": ["response_budget"]}
            if profile is not None:
                arguments["response_profile"] = profile
            response = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                "params": {"name": "local_ai_status", "arguments": arguments},
            })
            assert response.status_code == 200
            result = response.json()["result"]
            text_value = json.loads(result["content"][0]["text"])
            structured = result["structuredContent"]
            assert ("response_budget" in text_value) is (profile == "debug")
            assert ("response_budget" in structured) is (profile == "debug")
            assert text_value == structured
            assert mcp_server.json_tokens({
                "content": result["content"],
                "structuredContent": structured,
                "isError": False,
            }) <= 640
            results.append(text_value)

    assert results[0]["hub_online"] is True
    assert results[1]["hub_online"] is True


def test_task_memory_delta_marks_unchanged_without_dropping_adoption_context(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    memory = {
        "schema_version": 2,
        "context": {"root": "C:/fixture", "coordination_id": "repo-1", "task_id": "task-1"},
        "instruction": "Use scoped memory.",
        "items": [{"id": "mem-1", "content": "fixture fact"}],
        "warnings": [],
        "estimated_tokens": 8,
    }
    response = {
        "success": True,
        "request_id": "request-1",
        "task_id": "task-1",
        "task": {"task_id": "task-1", "status": "active", "checkpoint": {"state_data": {"memory_context": memory}}},
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        tool="local_ai_coord", action="task_get", response_profile="delta",
        reuse_key="task-get-unchanged", max_response_tokens=2000,
    ))
    try:
        first = mcp_server._compact(response, "task_memory")
        second = mcp_server._compact({**response, "request_id": "request-2"}, "task_memory")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert first.get("unchanged") is not True
    assert second["unchanged"] is True
    assert second["request_id"] == "request-2"
    assert second["task_id"] == "task-1"
    assert second["task"]["checkpoint"]["state_data"]["memory_context"] == memory


def test_coord_delta_marks_unchanged_and_retains_request_identity(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        tool="local_ai_coord", action="task_get", response_profile="delta",
        reuse_key="coord-get-unchanged", max_response_tokens=2000,
    ))
    try:
        first = mcp_server._compact({"success": True, "task_id": "task-1", "status": "active", "request_id": "r1"}, "coord")
        second = mcp_server._compact({"success": True, "task_id": "task-1", "status": "active", "request_id": "r2"}, "coord")
        changed = mcp_server._compact({"success": True, "task_id": "task-1", "status": "done", "request_id": "r3"}, "coord")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert first.get("unchanged") is not True
    assert second["unchanged"] is True
    assert second["request_id"] == "r2"
    assert second["task_id"] == "task-1"
    assert changed.get("unchanged") is not True
    assert changed["status"] == "done"


def test_delta_pointer_keeps_unchanged_marker_with_tight_budget(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", mcp_server.OrderedDict())
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    value = {"success": True, "artifact_id": "artifact-1", "results": [
        {"path": f"src/{i}.py", "text": "x" * 500} for i in range(30)
    ]}
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(response_profile="delta"))
    try:
        mcp_server._compact(value, "search")
        repeated = mcp_server._compact(value, "search")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert repeated["unchanged"] is True
    assert repeated["artifact_id"] == "artifact-1"
    public = {key: value for key, value in repeated.items() if key != "_token_accounting"}
    assert json_tokens(public) <= 260


def test_search_budget_preserves_verified_advisory_summary(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        max_response_tokens=1024, reuse_key="search-summary-budget", tool="local_ai_repo",
    ))
    value = {
        "success": True,
        "search_mode": "lexical",
        "result_source": "lexical",
        "count_exact": True,
        "coverage_complete": True,
        "offset": 0,
        "limit": 12,
        "total_matches": 30,
        "has_more": True,
        "results": [
            {"path": f"src/module_{index}.py", "start_line": 1, "end_line": 80,
             "score": 1.0, "evidence_id": f"E{index}", "text": "match " * 120}
            for index in range(12)
        ],
        "ai_summary_root_fingerprint": "a" * 64,
        "ai_summary": {"success": True, "text": "Finding [src/module_0.py:1-80]."},
        "ai_summary_citation_validation": {"status": "source_bound", "reference_count": 1},
        "ai_summary_sources": [{
            "path": "src/module_0.py", "start_line": 1, "end_line": 80, "evidence_id": "E0",
        }],
        "ai_summary_advisory": True,
    }
    try:
        result = mcp_server._compact(value, "search")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["ai_summary"]["text"] == "Finding [src/module_0.py:1-80]."
    assert result["ai_summary_citation_validation"]["status"] == "source_bound"
    assert result["ai_summary_sources"][0]["path"] == "src/module_0.py"
    assert result["ai_summary_advisory"] is True
    assert result["ai_summary_root_fingerprint"] == "a" * 64
    assert result["truncated"] is True
    assert result["has_more"] is True


def test_security_response_preserves_explicit_findings_limit(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", False)
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        max_response_tokens=None,
        response_profile="standard",
        reuse_key="",
        action="security_audit",
        arguments={"limit": 100},
    ))
    findings = [{"severity": "MEDIUM", "path": f"src/item_{index}.py", "line": 1}
                for index in range(100)]
    value = {
        "success": True,
        "findings_count": 100,
        "findings": findings,
        "scan_complete": True,
        "limit_reached": False,
        "is_clean": False,
    }
    try:
        result = mcp_server._compact(value, "security")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert len(result["findings"]) == 100
    assert result["findings_count"] == 100
    assert result["findings_returned"] == 100
    assert result["findings_truncated"] is False
    assert result["scan_complete"] is True
    assert result["limit_reached"] is False


def test_security_response_keeps_default_findings_limit(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", False)
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        max_response_tokens=None,
        response_profile="standard",
        reuse_key="",
        action="security_audit",
        arguments={},
    ))
    value = {
        "success": True,
        "findings_count": 100,
        "findings": [{"severity": "MEDIUM", "path": f"src/item_{index}.py"} for index in range(100)],
        "scan_complete": False,
        "limit_reached": True,
    }
    try:
        result = mcp_server._compact(value, "security")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert len(result["findings"]) == 50
    assert result["findings_count"] == 100
    assert result["findings_returned"] == 50
    assert result["findings_truncated"] is True
    assert result["scan_complete"] is False
    assert result["limit_reached"] is True


def test_security_response_budget_marks_findings_omitted_from_wire(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        max_response_tokens=512,
        reuse_key="security-findings-budget",
        action="security_audit",
        arguments={"limit": 100},
    ))
    value = {
        "success": True,
        "findings_count": 100,
        "findings": [{"severity": "MEDIUM", "path": f"src/item_{index}.py", "snippet": "x" * 180}
                     for index in range(100)],
        "scan_complete": True,
        "limit_reached": False,
        "is_clean": False,
    }
    try:
        result = mcp_server._compact(value, "security")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["response_budget"]["truncated"] is True
    assert len(result["findings"]) < 100
    assert result["findings_count"] == 100
    assert result["findings_returned"] == len(result["findings"])
    assert result["findings_truncated"] is True
    assert result["scan_complete"] is True


def test_security_wire_budget_recomputes_returned_findings_count(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    arguments = {
        "action": "security_audit", "limit": 100, "max_response_tokens": 512,
        "response_profile": "standard", "reuse_key": "security-wire-findings",
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        **{key: value for key, value in arguments.items() if key != "max_response_tokens"},
        max_response_tokens=512,
    ))
    raw = {
        "success": True, "findings_count": 100,
        "findings": [{"severity": "MEDIUM", "path": f"src/item_{index}.py", "snippet": "x" * 180}
                     for index in range(100)],
        "scan_complete": True, "limit_reached": False, "is_clean": False,
    }
    try:
        compacted = mcp_server._compact(raw, "security")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    _content, structured = mcp_server._build_mcp_budget_payload("local_ai_repo", arguments, compacted)

    assert structured["findings_returned"] == len(structured["findings"])
    assert structured["findings_truncated"] is True
    assert structured["findings_count"] == 100
    assert structured["scan_complete"] is True
    assert json_tokens(mcp_server._mcp_wire_view(structured, structured=True)) <= 512


def test_security_compaction_preserves_upstream_findings_truncation(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    raw = {
        "success": True, "findings_count": 100,
        "findings": [{"severity": "MEDIUM", "path": "src/item.py", "snippet": "x"}],
        "findings_returned": 1, "findings_truncated": True, "scan_complete": True,
        "diagnostics": ["d" * 600 for _ in range(10)],
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set(_options(
        response_profile="standard", action="security_audit", arguments={"limit": 100},
    ))
    try:
        result = mcp_server._compact(raw, "security")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert result["findings_count"] == 100
    assert result["findings_returned"] == len(result["findings"])
    assert result["findings_truncated"] is True
    assert result["scan_complete"] is True


@pytest.mark.parametrize("budget", [256, 512])
def test_security_wire_budget_preserves_upstream_findings_truncation(monkeypatch, budget: int) -> None:
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", mcp_server.OrderedDict())
    arguments = {
        "action": "security_audit", "limit": 100, "max_response_tokens": budget,
        "response_profile": "standard", "reuse_key": f"security-upstream-truncated-{budget}",
    }
    precompacted = {
        "success": True, "findings_count": 100,
        "findings": [{"severity": "MEDIUM", "path": "src/item.py", "snippet": "x"}],
        "findings_returned": 1, "findings_truncated": True, "scan_complete": True,
        "diagnostics": ["d" * 600 for _ in range(10)],
    }
    _content, structured = mcp_server._build_mcp_budget_payload("local_ai_repo", arguments, precompacted)

    assert isinstance(structured["findings"], list)
    assert structured["findings_count"] == 100
    assert structured["findings_returned"] == len(structured["findings"])
    assert structured["findings_truncated"] is True
    assert structured["scan_complete"] is True
    assert json_tokens(mcp_server._mcp_wire_view(structured, structured=True)) <= budget


@pytest.mark.parametrize("offset", [0, 5])
def test_hybrid_search_single_result_fits_minimal_wire_budget(offset: int) -> None:
    value = {
        "success": True, "root": r"C:\work\repo",
        "search_mode": "hybrid", "result_source": "hybrid",
        "offset": offset, "limit": 1, "total_matches": 15, "has_more": True,
        "coverage_complete": False, "index_state": "current",
        "index_coverage": "unknown_or_partial", "index_revision": "a" * 64,
        "candidate_freshness": "verified_against_current_sources",
        "source_validation": {"checked": 32}, "stale_candidate_details": [],
        "lexical_total_matches": 15, "rag_candidate_count": 32,
        "reranker": {"requested": True, "used": False, "degraded": False},
        "results": [{"path": "VALIDATION.md", "start_line": 120, "end_line": 120,
                     "score": 1.0, "evidence_id": "e" * 64, "text": "match " * 400}],
    }
    _, result = mcp_server._build_mcp_budget_payload("local_ai_repo", {
        "action": "search", "root": value["root"], "limit": 1,
        "response_profile": "minimal", "max_response_tokens": 768,
    }, value)

    assert result["success"] is True
    assert result["results"][0]["evidence_id"] == "e" * 64
    assert result["next_offset"] == offset + 1
    assert result["limit"] == 1
    assert result["total_matches"] == 15
    assert json_tokens(mcp_server._mcp_wire_view(result, structured=True)) <= 768


def test_minimal_assist_projection_keeps_completed_result(monkeypatch):
    from local_ai_hub import mcp_server

    raw = {
        "success": True,
        "complete": True,
        "task_kind": "summarize",
        "purpose": "status-brief",
        "language": "en",
        "result": {"summary": "Hub online", "spans": ["Hub online"]},
        "model": "qwen2.5-coder:3b",
        "advisory_only": True,
        "executed_tools": False,
    }
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({
        "tool": "local_ai_task", "action": "assist",
        "response_profile": "minimal", "max_response_tokens": 700,
    })
    try:
        projected = mcp_server._compact(
            raw, "delegate",
            extra_fields=["complete", "task_kind", "purpose", "result", "model", "advisory_only", "executed_tools"],
        )
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)

    assert projected["success"] is True
    assert projected["complete"] is True
    assert projected["result"] == raw["result"]
