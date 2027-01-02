from __future__ import annotations

import asyncio
import json

import pytest

from local_ai_hub.token_accounting import json_tokens


@pytest.fixture
def mcp_server_for_status(monkeypatch):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda event: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **kwargs: None)
    return mcp_server


@pytest.mark.parametrize(
    ("raw", "expected_online"),
    [
        (
            {
                "success": False,
                "degraded": True,
                "hub_online": True,
                "error": "optional metadata unavailable",
                "retryable": False,
                "terminal": True,
            },
            True,
        ),
        ({"success": False, "hub_online": False}, False),
        ({"success": False}, None),
    ],
)
def test_brief_status_preserves_authoritative_online_state_on_wire(
    mcp_server_for_status, monkeypatch, raw, expected_online
):
    server = mcp_server_for_status

    def get(path, **kwargs):
        assert path.startswith(("/api/status", "/api/live/status"))
        return dict(raw)

    monkeypatch.setattr(server.CLIENT, "get", get)
    requested = 1600
    contents, structured = asyncio.run(
        server.mcp.call_tool(
            "local_ai_status",
            {
                "detail": "brief",
                "response_profile": "compact",
                "max_response_tokens": requested,
            },
        )
    )

    actual = json.loads(contents[0].text)
    if expected_online is None:
        assert "hub_online" not in actual
    else:
        assert actual["hub_online"] is expected_online
    assert actual["success"] is raw["success"]
    for key in ("degraded", "error", "retryable", "terminal"):
        if key in raw:
            assert actual[key] == raw[key]

    wire = {
        "content": [{"type": "text", "text": contents[0].text}],
        "structuredContent": structured,
        "isError": False,
    }
    wire_tokens = json_tokens(wire)
    assert wire_tokens <= requested
    for payload in (actual, structured):
        if payload is None:
            continue
        assert not {"token_efficiency", "request_id", "reused", "response_budget"}.intersection(payload)


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({"snapshot_stale": True}, "unknown"),
        ({"scheduler": {"enabled": False}}, "unknown"),
        ({"scheduler": {"degraded": True}}, "unknown"),
        ({"dependency_status": {"scheduler": {"stale": True}}}, "unknown"),
        ({"dependency_status": {"other": {"degraded": True}}}, "available"),
    ],
)
def test_brief_gpu_admission_provenance(mcp_server_for_status, monkeypatch, flags, expected):
    from local_ai_hub.mcp_tools_status import local_ai_status

    # Admission authority requires matching top-level and scheduler evidence.
    status = {
        "success": True, "hub_online": True, "gpu_admission_state": "available",
        **flags, "scheduler": {"gpu_admission_state": "available", **flags.get("scheduler", {})},
    }
    monkeypatch.setattr(mcp_server_for_status.CLIENT, "get", lambda *args, **kwargs: dict(status))
    assert local_ai_status(response_profile="compact")["gpu_admission_state"] == expected


@pytest.mark.parametrize("enabled", [True, False])
def test_stale_gpu_admission_preserves_shared_probe(enabled):
    from local_ai_hub.agent_diagnostics import project_status_response
    from local_ai_hub.app_status import _mark_stale_activity

    probe = {"gpu_admission_state": "available"}
    snapshot = {"scheduler": probe, "gpu_admission_state": "available", "snapshot_stale": True}
    projected = project_status_response(snapshot, enabled=enabled)
    assert projected["gpu_admission_state"] == "unknown"
    assert projected["scheduler"]["stale"] is True
    if enabled:
        assert projected["scheduler"]["gpu_admission_state"] == "unknown"
    assert snapshot["gpu_admission_state"] == "available"
    assert snapshot["scheduler"] is probe
    _mark_stale_activity(snapshot)
    # The raw cache retains the last-known nested state with explicit freshness.
    # Only the current top-level admission claim and public projection are unknown.
    assert snapshot["gpu_admission_state"] == "unknown"
    assert snapshot["scheduler"]["gpu_admission_state"] == "available"
    assert snapshot["scheduler"]["stale"] is True
    assert probe == {"gpu_admission_state": "available"}

@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize(
    ("flags", "scheduler_flags", "stale"),
    [
        ({}, {}, False),
        ({"snapshot_stale": True}, {}, True),
        ({"hub_online": False}, {}, True),
        ({"dependency_status": {"scheduler": {"stale": True}}}, {}, True),
        ({}, {"degraded": True}, True),
    ],
)
def test_stale_status_projection_does_not_publish_capacity_advice(enabled, flags, scheduler_flags, stale):
    from copy import deepcopy
    from local_ai_hub.agent_diagnostics import project_status_response

    probe = {
        "gpu_admission_state": "available", "capacity_sharing_active": True,
        "queued": 0, **scheduler_flags,
    }
    snapshot = {
        "success": True, "hub_online": True, "gpu_admission_state": "available",
        "gpu_admission_scope": "scheduler_advisory", "capacity_sharing_active": True,
        "gpu_capacity_hint": "Capacity is per-job or unknown; inspect local_ai_coord(action='gpu_reservation_status').",
        **flags, "scheduler": probe,
    }
    original = deepcopy(snapshot)
    projected = project_status_response(snapshot, enabled=enabled)
    assert projected["gpu_admission_state"] == ("unknown" if stale else "available")
    assert projected["scheduler"]["queued"] == 0
    assert (projected["scheduler"].get("stale") is True) is stale
    if stale:
        assert "capacity_sharing_active" not in projected
        assert "capacity_sharing_active" not in projected["scheduler"]
        assert "gpu_capacity_hint" not in projected
        assert projected["scheduler"].get("gpu_admission_state") != "available"
    else:
        assert projected["capacity_sharing_active"] is True
        assert projected["scheduler"]["capacity_sharing_active"] is True
        assert projected["gpu_capacity_hint"] == snapshot["gpu_capacity_hint"]
    assert snapshot == original
    assert snapshot["scheduler"] is probe


def test_brief_status_rejects_unrepresentable_budget_without_false_success(
    mcp_server_for_status, monkeypatch
):
    server = mcp_server_for_status
    raw = {
        "success": False,
        "degraded": True,
        "hub_online": True,
        "error": "metadata unavailable " * 300,
        "retryable": False,
        "terminal": True,
    }
    monkeypatch.setattr(server.CLIENT, "get", lambda path, **kwargs: dict(raw))
    requested = 128
    result = asyncio.run(
        server.mcp.call_tool(
            "local_ai_status",
            {
                "detail": "brief",
                "response_profile": "compact",
                "max_response_tokens": requested,
            },
        )
    )
    if isinstance(result, tuple):
        contents, structured = result
    else:
        contents, structured = result, None

    actual = json.loads(contents[0].text)
    assert actual["success"] is False
    assert isinstance(actual.get("error"), str) and actual["error"]
    assert not {"token_efficiency", "request_id", "reused", "response_budget"}.intersection(actual)

    wire = {"content": [{"type": "text", "text": contents[0].text}]}
    if structured is not None:
        wire["structuredContent"] = structured
        wire["isError"] = False
    wire_tokens = json_tokens(wire)
    assert wire_tokens <= requested
    if structured is not None:
        assert structured["success"] is False
        assert not {"token_efficiency", "request_id", "reused", "response_budget"}.intersection(structured)
