import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.adoption_metrics import AdoptionMetricsStore


@pytest.fixture
def metrics(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    adoption = AdoptionMetricsStore(tmp_path)
    endpoint = Mock()
    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "full"}})
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", adoption)
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", endpoint)
    return adoption, endpoint


@pytest.mark.parametrize("days", [7, 30])
def test_operation_outcome_wins_over_transport_and_retryability(metrics, days):
    store, endpoint = metrics
    for payload in [
        {"success": True},
        {"success": False, "status_code": 200, "retryable": True, "fallback_used": True},
        {"success": False, "status_code": 403},
        {"success": True, "policy_blocked": True},
        {"success": True, "outcome_unknown": True},
        {"success": False, "in_progress": True, "operation_not_started": True},
    ]:
        mcp_server._record_adoption("local_ai_repo", {"action": "search"}, payload, 1)
    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    report = store.report(days=days)
    assert {k: v for k, v in report["totals"].items() if v} == {
        "used": 1, "failed": 1, "blocked": 2, "outcome_unknown": 1, "in_progress": 1,
    }
    assert [call.kwargs["success"] for call in endpoint.record_call.call_args_list] == [True, False, False, False, None, None]


@pytest.mark.parametrize("days", [7, 30])
def test_actual_attempts_are_aggregated_separately_from_logical_calls(metrics, days):
    from local_ai_hub.client import CURRENT_REQUEST_ATTEMPTS
    from local_ai_hub.mcp_instrumentation import _instrumented_tool

    store, _ = metrics

    @_instrumented_tool(mcp_server)
    def local_ai_repo(action):
        CURRENT_REQUEST_ATTEMPTS.get().extend([
            ("private-id", 1), ("private-id", 2), ("another-id", 1),
        ])
        return {"success": True}

    local_ai_repo(action="search")
    assert CURRENT_REQUEST_ATTEMPTS.get() is None
    mcp_server._record_adoption("local_ai_repo", {"action": "search"}, {"success": False, "retryable": True}, 1)
    assert "mcp_activity" not in store.report(days=days)
    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    report = store.report(days=days, include_activity=True)
    rows = report["mcp_activity"]
    assert [(r["outcome"], r["calls"], r["attempts"], r["retries"]) for r in rows] == [
        ("failed", 1, 0, 0), ("used", 1, 3, 1)
    ]
    assert all(r["tool"] == "local_ai_repo" and r["action"] == "search" for r in rows)
    assert report["totals"]["used"] == report["totals"]["failed"] == 1
    assert "private-id" not in json.dumps(report)


def test_activity_windows_separate_profiles_and_suppress_untrusted_labels(metrics):
    store, _ = metrics
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    for days, client, profile in [(8, "codex", "integrated"), (1, "opencode", "medium"),
                                  (0, "private-value", "secret-value")]:
        store.record("local_ai_repo", "search", "repository", "used", client=client,
                     profile=profile, attempts=2, retries=1, now=now - timedelta(days=days))
    for window in (7, 30):
        rows = store.report(days=window, now=now, include_activity=True)["mcp_activity"]
        expected = {("opencode", "medium"), ("unknown", "unknown")}
        if window == 30:
            expected.add(("codex", "integrated"))
        assert {(r["client"], r["profile"]) for r in rows} == expected


def test_early_rejection_is_counted_once_without_untrusted_labels(metrics):
    store, endpoint = metrics
    result = mcp_server.local_ai_repo(action="private_input", max_response_tokens=12)
    assert result["success"] is False
    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    report = store.report(days=7)
    assert report["totals"]["blocked"] == sum(report["totals"].values()) == 1
    assert "private_input" not in json.dumps(report)
    endpoint.record_call.assert_called_once()
    assert endpoint.record_call.call_args.kwargs["item_name"] == "local_ai_repo:invalid"
    assert endpoint.record_call.call_args.kwargs["event_id"]


@pytest.mark.parametrize("mode", ["off", "minimal"])
def test_no_persistent_adoption_when_detailed_telemetry_disabled(metrics, mode, monkeypatch):
    store, endpoint = metrics
    monkeypatch.setitem(mcp_server.CFG, "telemetry", {"mode": mode})
    mcp_server._record_adoption("local_ai_repo", {"action": "search"}, {"success": True}, 1)
    assert not any(store.report(days=7)["totals"].values())
    endpoint.record_call.assert_not_called()


@pytest.mark.parametrize("payload", [
    {"success": False, "in_progress": True},
    {"success": False, "outcome_unknown": True},
])
def test_pending_mcp_accounting_preserves_unknown_success(metrics, monkeypatch, payload):
    from local_ai_hub.mcp_instrumentation import _instrumented_tool

    recorded = []
    monkeypatch.setattr(mcp_server, "_record_tool_accounting",
                        lambda **event: recorded.append(event))
    monkeypatch.setattr(mcp_server, "validate_operation_output", lambda *args: None)

    @_instrumented_tool(mcp_server)
    def local_ai_repo(action):
        return dict(payload)

    local_ai_repo(action="search")
    assert len(recorded) == 1
    assert recorded[0]["call_success"] is None
    assert recorded[0]["event_id"]


def test_pending_outcome_survives_mcp_wire_accounting(metrics, monkeypatch, configured_mcp_text_route):
    import asyncio
    from mcp.shared.memory import create_connected_server_and_client_session

    recorded = []
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", recorded.append)
    monkeypatch.setattr(mcp_server.CLIENT, "post",
                        lambda *args, **kwargs: {"success": False, "in_progress": True})

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {"action": "status", "job_id": "job_fixture"})
            assert result.structuredContent.get("in_progress") is True, result.structuredContent.get("error")

    asyncio.run(exercise())
    assert len(recorded) == 1
    assert recorded[0]["operation_outcome"] == "in_progress"
    assert recorded[0]["success"] is None
