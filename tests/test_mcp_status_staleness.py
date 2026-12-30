from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_status import local_ai_status


@pytest.mark.parametrize("stale", [True, False])
def test_status_preserves_snapshot_and_scheduler_provenance(monkeypatch, stale):
    snapshot = {
        "success": True, "hub_online": True, "version": "test",
        "snapshot_cached": True, "snapshot_stale": stale, "status_age_ms": 32041,
        "degraded": False, "hardware_profile": "high", "capabilities": {},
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
