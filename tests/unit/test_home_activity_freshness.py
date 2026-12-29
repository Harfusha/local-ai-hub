import hashlib
import threading
import time

import pytest

from local_ai_hub.app_status import AppStatusMixin, _mark_stale_activity


@pytest.mark.parametrize("field, probe", [
    ("observability", "telemetry.summary"),
    ("scheduler", "scheduler"),
    ("background_gpu", "background_gpu"),
])
def test_degraded_probe_marks_only_its_last_report(field, probe):
    sources = {"observability": {"active_request_count": 0},
               "scheduler": {"inflight": 0, "queued": 0},
               "background_gpu": {"server_online": False}}
    result = {**sources, "dependency_status": {probe: {"degraded": True}}}
    _mark_stale_activity(result)
    assert result[field] == {**sources[field], "stale": True}
    assert all("stale" not in source for source in sources.values())
    assert all(result[key] == sources[key] for key in sources if key != field)


def test_missing_probe_does_not_invent_idle_or_a_report():
    result = {"observability": {}, "snapshot_stale": True}
    _mark_stale_activity(result)
    assert result == {"observability": {}, "snapshot_stale": True}


@pytest.mark.parametrize("age, stale", [(0, False), (60, True)])
def test_home_cached_light_snapshot_keeps_original_counts(age, stale):
    app = AppStatusMixin()
    app.config = {}
    key = "light:process:" + hashlib.sha256(b"{}").hexdigest()
    app._live_status_lock = threading.Lock()
    lock = threading.Lock()
    app._live_status_refresh_locks = {key: lock}
    original = {"hub_online": True, "observability": {"active_request_count": 0},
                "gpu_admission_state": "inference_active",
                "scheduler": {"inflight": 2, "gpu_admission_state": "inference_active"}}
    app._live_status_cache = {key: (time.monotonic() - age, original)}
    with lock:
        result = app._realtime_status(light=True)
    assert result["snapshot_cached"] is True
    for field in ("observability", "scheduler"):
        assert result[field].get("stale", False) is stale
        assert "stale" not in original[field]
    assert result["gpu_admission_state"] == ("unknown" if stale else "inference_active")
    assert result["scheduler"]["gpu_admission_state"] == "inference_active"
    assert original["gpu_admission_state"] == "inference_active"
    assert result["scheduler"]["inflight"] == 2
    assert result["observability"]["active_request_count"] == 0


@pytest.mark.parametrize("age, stale", [(0, False), (60, True)])
def test_full_status_cache_preserves_activity_freshness_in_compact_response(age, stale):
    from local_ai_hub.agent_diagnostics import project_status_response

    app = AppStatusMixin()
    app.config = {}
    app._status_full_cache_lock = threading.Lock()
    original = {"hub_online": True, "observability": {"active_request_count": 0},
                "scheduler": {"inflight": 0, "gpu_admission_state": "available"},
                "token_saving": {"active_request_count": 0}}
    app._status_full_cache = {"process": {
        "time": time.monotonic() - age,
        "security_identity": hashlib.sha256(b"{}").hexdigest(),
        "data": original,
    }}
    with app._status_full_cache_lock:
        result = app._status()
    for field in ("observability", "scheduler", "token_saving"):
        assert result[field].get("stale", False) is stale
        assert "stale" not in original[field]
    compact = project_status_response(result, enabled=False)
    assert compact["snapshot_cached"] is True
    assert compact["scheduler"].get("stale", False) is stale
    assert compact["gpu_admission_state"] == ("unknown" if stale else "available")
    assert result["scheduler"]["gpu_admission_state"] == "available"


@pytest.mark.parametrize("alias", [True, False])
@pytest.mark.parametrize("provenance", [
    {"dependency_status": {"scheduler": {"degraded": True}}},
    {"dependency_status": {"scheduler": {"stale": True}}},
    {"snapshot_stale": True},
    {"scheduler": {"stale": True}},
    {"scheduler": {"degraded": True}},
])
def test_gpu_admission_does_not_promote_last_known_state(alias, provenance):
    from local_ai_hub.agent_diagnostics import project_status_response

    snapshot = {**provenance, "scheduler": {**provenance.get("scheduler", {}),
                                          "gpu_admission_state": "available"}}
    if alias:
        snapshot["gpu_admission_state"] = "available"
    assert project_status_response(snapshot, enabled=False)["gpu_admission_state"] == "unknown"
    _mark_stale_activity(snapshot)
    if alias:
        assert snapshot["gpu_admission_state"] == "unknown"
    assert snapshot["scheduler"]["gpu_admission_state"] == "available"


def test_compact_response_keeps_stale_activity_when_probe_details_hidden():
    from local_ai_hub.agent_diagnostics import project_status_response

    result = {"dependency_status": {"scheduler": {"degraded": False, "stale": True}},
              "scheduler": {"inflight": 0, "queued": 0}}
    _mark_stale_activity(result)
    compact = project_status_response(result, enabled=False)
    assert compact["dependency_status"]["scheduler"] == {"degraded": False}
    assert compact["scheduler"]["stale"] is True
