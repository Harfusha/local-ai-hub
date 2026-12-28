"""Isolated HTTP behavior for diagnostic operations."""

import json
from unittest.mock import Mock
from urllib.request import Request, urlopen

import test_hub_064_home_activity_acceptance as activity_fixture
from local_ai_hub import mcp_server

activity_hub = activity_fixture.activity_hub


def test_http_timeline_post_filters_persisted_events(activity_hub):
    base, app, _config = activity_hub
    assert app.telemetry.record_system("diagnostic_fixture_event", success=True, duration_ms=17)
    assert app.telemetry.record_system("unrelated_fixture_event", success=False, duration_ms=9)
    assert app.telemetry.flush(5)
    request = Request(
        base + "/api/telemetry/timeline",
        data=json.dumps({"limit": 10, "event_type": "system", "search": "diagnostic_fixture_event"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        assert response.status == 200
        page = json.load(response)
    assert page["success"] is True
    assert [(event["action"], event["duration_ms"]) for event in page["timeline"]] == [
        ("diagnostic_fixture_event", 17)
    ]


def test_http_recovery_inventory_filters_without_exposing_response(activity_hub):
    base, app, _config = activity_hub
    claim = app.recovery.begin("diagnostic-recovery-1", action="fixture_action", payload={"secret": "private"})
    assert claim["claimed"] is True
    app.recovery.finish("diagnostic-recovery-1", True, response={"private": "response"})
    completed = app.recovery.wait_for(
        "diagnostic-recovery-1", action="fixture_action", timeout_seconds=5,
        payload_fingerprint=claim["payload_fingerprint"],
    )
    assert completed["state"] == "done"
    # wait_for can observe an in-memory completion before its durable write.
    with app.recovery._changed:
        assert app.recovery._changed.wait_for(lambda: not app.recovery._pending_completions, timeout=5)
    app.recovery.begin("diagnostic-recovery-2", action="other_action", payload={})
    request = Request(
        base + "/api/recovery-journal",
        data=json.dumps({"action": "inventory", "journal_action": "fixture_action", "state": "done", "limit": 1}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        assert response.status == 200
        page = json.load(response)
    assert page["success"] is True
    assert page["total"] == 1
    assert [row["request_id"] for row in page["requests"]] == ["diagnostic-recovery-1"]
    assert "private" not in json.dumps(page)


def test_native_receipt_rejects_untrusted_summary_without_command_identity(tmp_path, monkeypatch):
    client = Mock()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    result = mcp_server.local_ai_coord(
        action="record_native_receipt", root=str(tmp_path), task_id="T1",
        criterion="C1", command="pytest", summary="All passed",
    )
    assert result["success"] is False
    assert "command_id" in str(result)
    assert all(call.args[0] == "/api/telemetry/tool-accounting" for call in client.post.call_args_list)
