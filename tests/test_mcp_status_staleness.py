from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_status import local_ai_status


@pytest.mark.parametrize("stale", [True, False])
def test_status_preserves_snapshot_and_scheduler_provenance(monkeypatch, stale):
    snapshot = {
        "success": True, "hub_online": True, "version": "test",
        "snapshot_cached": True, "snapshot_stale": stale, "status_age_ms": 32041,
        "degraded": False, "hardware_profile": "high", "capabilities": {"task.advisory_text": {
            "available": False, "reason": "bounded_work_disabled", "minimum_profile": "balanced",
        }},
        "gpu_admission_state": "available",
        "scheduler": {"background_allowed": True, "gpu_admission_state": "available",
                      "foreground_inflight": 2},
    }
    calls = []

    def get(path):
        calls.append(path)
        return snapshot

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=get))
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(
        status=True, hardware_profile="high", capability_status=lambda: {}))
    monkeypatch.setattr(mcp_server, "_STATIC_RECONNECT_REVISION", None)
    monkeypatch.setattr(mcp_server, "_effective_mcp_capabilities", lambda raw, _: raw)
    result = local_ai_status(extra_fields=["scheduler"])
    assert calls == ["/api/live/status?light=1&health_only=true"]
    assert result["status_code"] == 200 and result["success"] is True
    assert result["snapshot_stale"] is stale
    assert result["degraded"] is stale
    assert result["status_age_ms"] == 32041
    assert result["capabilities"]["task.advisory_text"] == {
        "available": False, "reason": "bounded_work_disabled",
    }
    assert "hardware_profile" not in result
    scheduler = result["scheduler"]
    assert scheduler["foreground_inflight"] == 2
    assert result["gpu_admission_state"] == ("unknown" if stale else "available")
    if stale:
        assert scheduler["stale"] is True
        assert scheduler["gpu_admission_state"] == "unknown"
        assert "background_allowed" not in scheduler
        assert "visible_background_blockers" not in scheduler
    else:
        assert scheduler["gpu_admission_state"] == "available"
    assert snapshot["scheduler"]["gpu_admission_state"] == "available"


def test_scheduler_probe_staleness_marks_projected_activity(monkeypatch):
    snapshot = {
        "success": True, "hub_online": True, "version": "test",
        "snapshot_stale": False, "degraded": False, "hardware_profile": "high",
        "capabilities": {}, "gpu_admission_state": "available",
        "scheduler": {"queued": 3, "gpu_admission_state": "available", "stale": True},
    }
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda _: snapshot))
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(
        status=True, hardware_profile="high", capability_status=lambda: {}))
    monkeypatch.setattr(mcp_server, "_STATIC_RECONNECT_REVISION", None)
    monkeypatch.setattr(mcp_server, "_effective_mcp_capabilities", lambda raw, _: raw)
    result = local_ai_status(extra_fields=["scheduler"])
    assert result["gpu_admission_state"] == "unknown"
    assert result["scheduler"]["stale"] is True
    assert result["scheduler"]["gpu_admission_state"] == "unknown"
    assert result["scheduler"]["queued"] == 3


@pytest.mark.parametrize("scheduler", [None, {}, {"gpu_admission_state": "background_lease", "background_allowed": True}])
def test_inconsistent_admission_is_unknown(monkeypatch, scheduler):
    snapshot = {
        "success": True, "hub_online": True, "version": "test", "capabilities": {},
        "gpu_admission_state": "available", "scheduler": scheduler,
    }
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda _: snapshot))
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(
        status=True, hardware_profile="high", capability_status=lambda: {}))
    monkeypatch.setattr(mcp_server, "_STATIC_RECONNECT_REVISION", None)
    monkeypatch.setattr(mcp_server, "_effective_mcp_capabilities", lambda raw, _: raw)
    result = local_ai_status(extra_fields=["scheduler"])
    assert result["gpu_admission_state"] == "unknown"
    assert result["scheduler"]["gpu_admission_state"] == "unknown"
    assert "background_allowed" not in result["scheduler"]


@pytest.mark.parametrize(
    ("sharing_fields", "snapshot_fields", "scheduler_fields", "expected_state", "expected_sharing"),
    [
        ({"capacity_sharing_active": True}, {}, {}, "available", True),
        ({"capacity_sharing_active": False}, {}, {}, "available", False),
        ({"capacity_sharing_active": True}, {"snapshot_stale": True}, {}, "unknown", None),
        ({"capacity_sharing_active": True}, {}, {"stale": True}, "unknown", None),
        ({"capacity_sharing_active": True}, {}, {"gpu_admission_state": "background_lease"}, "unknown", None),
        ({"capacity_sharing_active": True}, {"hub_online": False}, {}, "unknown", None),
        ({"capacity_sharing_active": True}, {"dependency_status": {"scheduler": {"degraded": True}}}, {}, "unknown", None),
        ({"capacity_sharing_active": 1}, {}, {}, "available", None),
        ({"capacity_sharing_active": "true"}, {}, {}, "available", None),
        ({}, {}, {}, "available", None),
        ({"capacity_sharing_active": True}, {"gpu_admission_state": "external_reservation"},
         {"gpu_admission_state": "external_reservation"}, "external_reservation", True),
    ],
)
def test_status_distinguishes_advisory_admission_from_gpu_capacity(
    monkeypatch, sharing_fields, snapshot_fields, scheduler_fields, expected_state, expected_sharing
):
    from copy import deepcopy
    from local_ai_hub.agent_diagnostics import project_status_response

    snapshot = {
        "success": True, "hub_online": True, "version": "test", "capabilities": {},
        "gpu_admission_state": "available",
        **snapshot_fields,
        "scheduler": {
            "gpu_admission_state": "available", "background_allowed": False,
            "inflight": 0, "queued": 0, **sharing_fields, **scheduler_fields,
        },
    }
    original = deepcopy(snapshot)
    calls = []

    def get(path):
        calls.append(path)
        return snapshot

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=get))
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(status=True, capability_status=lambda: {}))
    monkeypatch.setattr(mcp_server, "_STATIC_RECONNECT_REVISION", None)
    monkeypatch.setattr(mcp_server, "_effective_mcp_capabilities", lambda raw, _: raw)
    for extra_fields in (None, ["scheduler"]):
        result = local_ai_status(extra_fields=extra_fields)
        for enabled in (False, True):
            visible = project_status_response(result, enabled=enabled)
            assert visible["gpu_admission_state"] == expected_state
            if expected_sharing is None:
                assert "capacity_sharing_active" not in visible
            else:
                assert visible["capacity_sharing_active"] is expected_sharing
            if expected_sharing is True:
                assert visible["gpu_capacity_hint"] == (
                    "Capacity is per-job or unknown; inspect local_ai_coord(action='gpu_reservation_status')."
                )
            else:
                assert "gpu_capacity_hint" not in visible
            assert visible["gpu_admission_scope"] == "scheduler_advisory"
        if extra_fields:
            detail = result["scheduler"]
            if expected_sharing is None:
                assert "capacity_sharing_active" not in detail
            else:
                assert detail["capacity_sharing_active"] is expected_sharing
            if expected_sharing is True:
                assert "capacity_sharing_or_unknown" in detail["visible_background_blockers"]
                assert "background_block_reason_incomplete" not in detail
            else:
                assert "capacity_sharing_or_unknown" not in detail.get("visible_background_blockers", ())
            if expected_state == "external_reservation":
                assert "external_reservation" in detail["visible_background_blockers"]
    assert calls == ["/api/live/status?light=1&health_only=true"] * 2
    assert snapshot == original


def test_capacity_advice_keys_are_protected_during_status_compaction():
    assert {
        "gpu_admission_scope", "capacity_sharing_active", "gpu_capacity_hint"
    } <= set(mcp_server._STATUS_PROTECTED_KEYS)
