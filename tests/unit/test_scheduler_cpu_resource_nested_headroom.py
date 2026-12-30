from types import SimpleNamespace

import pytest

from local_ai_hub import hardware, scheduler as scheduler_module
from local_ai_hub.scheduler import AffinityScheduler


def test_cpu_resource_status_respects_nested_cgroup_headroom(monkeypatch):
    gib = 1024**3
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    sample = {
        "available": True,
        "sample_age_seconds": 0.1,
        "telemetry_stale": False,
        "cpu_usage_percent": 0.0,
        "logical_cores": 4,
        "memory_total_bytes": 16 * gib,
        "memory_available_bytes": 8 * gib,
    }
    scheduler.runtime = SimpleNamespace(cpu_resource_status=lambda: sample)
    monkeypatch.setattr(scheduler_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(scheduler_module, "time", SimpleNamespace(monotonic=lambda: 100.01))
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * gib, 8 * gib))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 8 * gib)
    monkeypatch.setattr(hardware, "linux_cgroup_headroom_bytes", lambda: (True, 128 * 1024**2))
    status = scheduler._cpu_resource_status()
    assert status["memory_available_bytes"] == 128 * 1024**2


@pytest.mark.parametrize("reading", [(False, None), (True, -1), (True, True)])
def test_cpu_cgroup_unavailable_fails_closed(monkeypatch, reading):
    monkeypatch.setattr(scheduler_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(hardware, "linux_cgroup_headroom_bytes", lambda: reading)
    assert AffinityScheduler._cpu_cgroup_available_bytes(1024**3) is None
