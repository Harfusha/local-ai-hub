import pytest

from local_ai_hub.adoption_metrics import AdoptionMetricsStore
from local_ai_hub.mcp_instrumentation import _operation_outcome
from local_ai_hub.telemetry_events import TelemetryEventMixin


@pytest.mark.parametrize(("payload", "outcome"), [
    ({"success": True, "state": "queued", "job_id": "job-1"}, "in_progress"),
    ({"success": True, "state": "running", "job_id": "job-1"}, "in_progress"),
    ({"success": False, "in_progress": True}, "in_progress"),
    ({"success": False, "in_progress": True, "outcome_unknown": True}, "outcome_unknown"),
    ({"success": True, "text": "answer"}, "used"),
    ({"success": False}, "failed"),
])
def test_operation_outcome_distinguishes_pending(payload, outcome):
    assert _operation_outcome(payload) == outcome


def test_pending_outcome_survives_both_stores(tmp_path):
    adoption = AdoptionMetricsStore(tmp_path)
    adoption.record("local_ai_task", "reason", "hub", "in_progress")
    assert adoption.report()["totals"]["in_progress"] == 1

    class Events(TelemetryEventMixin):
        def record(self, **event):
            self.event = event
            return True

    events = Events()
    assert events.record_tool_accounting({
        "tool": "local_ai_task", "operation": "reason", "operation_outcome": "in_progress",
    })
    assert events.event["stage"] == "mcp_result_in_progress"

@pytest.mark.parametrize("first", ["telemetry", "telemetry_events"])
def test_telemetry_modules_import_in_either_order(first):
    import subprocess
    import sys

    subprocess.run(
        [sys.executable, "-c", f"import local_ai_hub.{first}; from local_ai_hub.telemetry import TelemetryStore"],
        check=True, timeout=15,
    )


def test_connected_mcp_submit_is_not_recorded_as_completed(mcp_diagnostics_enabled, monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _path: SimpleNamespace(mode="active", degraded=False))
    adoption = Mock()
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", adoption)
    from local_ai_hub.endpoint_stats import EndpointStatsStore
    endpoints = EndpointStatsStore(tmp_path / "endpoints")
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", endpoints)
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", Mock())
    response = {"success": True, "job_id": "123456789abcdef0123456789abcdef0",
                "state": "queued", "coalesced": False, "durability": "sqlite_committed"}

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {
                "action": "submit", "job_action": "route", "task": "Compute 2 + 2",
            })
            assert result.structuredContent.get("state") == "queued", result.structuredContent

    with patch.object(mcp_server.CLIENT, "post", return_value=response):
        asyncio.run(exercise())
    outcomes = [call.args[3] for call in adoption.record.call_args_list
                if call.args[:2] == ("local_ai_task", "submit")]
    assert outcomes == ["in_progress"]
    row = next(item for item in endpoints.get_stats()["items"] if item["name"] == "local_ai_task:submit")
    assert (row["calls"], row["success_calls"], row["fail_calls"], row["unknown_calls"]) == (1, 0, 0, 1)
    assert row["success_rate"] is None


def test_endpoint_rate_excludes_unknown_outcomes(tmp_path):
    from local_ai_hub.endpoint_stats import EndpointStatsStore

    store = EndpointStatsStore(tmp_path)
    for outcome in (True, False, None, None):
        store.record_call(item_type="mcp", item_name="local_ai_task:reason",
                          duration_ms=10, success=outcome)
    row = next(item for item in store.get_stats()["items"] if item["name"] == "local_ai_task:reason")
    assert (row["calls"], row["success_calls"], row["fail_calls"], row["unknown_calls"]) == (4, 1, 1, 2)
    assert row["success_rate"] == 50.0


def test_protocol_accounting_queue_drop_count_is_bounded_process_diagnostic(monkeypatch):
    from queue import Queue
    from unittest.mock import Mock

    from local_ai_hub import mcp_accounting, mcp_server

    reporter = mcp_accounting._ProtocolAccountingReporter()
    reporter._queue = Queue(maxsize=1)
    monkeypatch.setattr(mcp_accounting, "telemetry_mode_settings", lambda _cfg: ("active", True))
    monkeypatch.setattr(mcp_server, "CLIENT", object())
    ensure_worker = Mock()
    monkeypatch.setattr(reporter, "_ensure_worker", ensure_worker)

    assert reporter.diagnostic_snapshot(enabled=True) == {
        "state": "enabled",
        "scope": "process",
        "queue_capacity": 1,
        "queue_depth": 0,
        "dropped_events": 0,
        "delivery_unconfirmed_events": 0,
        "delivery_rejected_events": 0,
        "delivery_skipped_events": 0,
    }
    reporter.record({"outcome": "used"})
    reporter.record({"outcome": "failed"})
    assert ensure_worker.call_count == 2

    assert reporter.diagnostic_snapshot(enabled=True) == {
        "state": "enabled",
        "scope": "process",
        "queue_capacity": 1,
        "queue_depth": 1,
        "dropped_events": 1,
        "delivery_unconfirmed_events": 0,
        "delivery_rejected_events": 0,
        "delivery_skipped_events": 0,
    }
    assert reporter.diagnostic_snapshot(enabled=False) == {
        "state": "disabled",
        "scope": "process",
        "queue_capacity": None,
        "queue_depth": None,
        "dropped_events": None,
        "delivery_unconfirmed_events": None,
        "delivery_rejected_events": None,
        "delivery_skipped_events": None,
    }


@pytest.mark.parametrize("ack,expected", [
    ({"success": True, "accepted": 1, "rejected": 1}, (0, 1, 0)),
    ({"success": True, "accepted": 2, "rejected": 0}, (0, 0, 0)),
    ({"success": True, "accepted": 1}, (2, 0, 0)),
    (RuntimeError("transport failed"), (2, 0, 0)),
])
def test_accounting_delivery_reports_acknowledged_rejected_and_unknown(monkeypatch, ack, expected):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from local_ai_hub import mcp_accounting, mcp_server

    reporter = mcp_accounting._ProtocolAccountingReporter()
    monkeypatch.setattr(mcp_accounting, "telemetry_mode_settings", lambda _cfg: ("active", True))
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: False)
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _path: SimpleNamespace(mode="active"))
    post = Mock(side_effect=ack) if isinstance(ack, Exception) else Mock(return_value=ack)
    reporter._send([{"tool": "fixture"}, {"tool": "fixture"}], client=SimpleNamespace(post=post))
    snapshot = reporter.diagnostic_snapshot(enabled=True)
    assert tuple(snapshot[key] for key in (
        "delivery_unconfirmed_events", "delivery_rejected_events", "delivery_skipped_events",
    )) == expected
    post.assert_called_once()


def test_accounting_delivery_skipped_in_inactive_mode(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from local_ai_hub import mcp_accounting, mcp_server

    reporter = mcp_accounting._ProtocolAccountingReporter()
    monkeypatch.setattr(mcp_accounting, "telemetry_mode_settings", lambda _cfg: ("active", True))
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: False)
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _path: SimpleNamespace(mode="gaming"))
    post = Mock()
    reporter._send([{"tool": "fixture"}], client=SimpleNamespace(post=post))
    assert reporter.diagnostic_snapshot(enabled=True)["delivery_skipped_events"] == 1
    post.assert_not_called()


@pytest.mark.parametrize("diagnostics_enabled", [False, True])
def test_local_status_exposes_accounting_diagnostics_only_with_operator_toggle(
    monkeypatch, diagnostics_enabled,
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from local_ai_hub import mcp_server, mcp_tools_status

    features = SimpleNamespace(
        status=True,
        hardware_profile="cpu",
        capability_status=lambda: {},
    )
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "HARDWARE_PROFILE_ORDER", ("cpu", "low", "medium", "high", "max"))
    monkeypatch.setattr(mcp_server, "_effective_mcp_capabilities", lambda raw, _configured: raw)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: diagnostics_enabled)
    monkeypatch.setattr(mcp_tools_status, "telemetry_mode_settings", lambda _cfg: ("active", True))
    monkeypatch.setattr(mcp_server, "_preserve_contract_state", lambda _status, result: result)
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda *_args, **_kwargs: {
        "success": True,
        "hub_online": True,
        "version": "test",
        "hardware_profile": "cpu",
        "capabilities": {},
        "scheduler": {},
    }))
    reporter = Mock()
    reporter.diagnostic_snapshot.return_value = {
        "state": "enabled", "scope": "process", "queue_capacity": 2048,
        "queue_depth": 3, "dropped_events": 2,
    }
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", reporter)

    result = mcp_tools_status.local_ai_status()

    if diagnostics_enabled:
        assert result["mcp_accounting"]["dropped_events"] == 2
        reporter.diagnostic_snapshot.assert_called_once_with(enabled=True)
    else:
        assert "mcp_accounting" not in result
        reporter.diagnostic_snapshot.assert_not_called()


def test_connected_status_tool_preserves_accounting_diagnostic_contract(mcp_diagnostics_enabled, monkeypatch):
    import asyncio
    from unittest.mock import Mock, patch

    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub import mcp_accounting, mcp_server

    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: True)
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda _cfg, _args=None: True)
    reporter = mcp_accounting._ProtocolAccountingReporter()
    reporter.record = Mock()
    reporter._dropped_events = 2
    reporter._count_delivery("_delivery_unconfirmed_events", 3)
    reporter._count_delivery("_delivery_rejected_events", 1)
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", reporter)
    payload = {
        "success": True,
        "hub_online": True,
        "version": "test",
        "hardware_profile": mcp_server.FEATURES.hardware_profile,
        "scheduler": {},
    }

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            return await session.call_tool("local_ai_status", {"detail": "brief"})

    with patch.object(mcp_server.CLIENT, "get", return_value=payload):
        result = asyncio.run(exercise())

    assert result.structuredContent["mcp_accounting"]["dropped_events"] == 2
    assert result.structuredContent["mcp_accounting"]["delivery_unconfirmed_events"] == 3
    assert result.structuredContent["mcp_accounting"]["delivery_rejected_events"] == 1
