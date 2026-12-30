from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub import hardware, scheduler as scheduler_module
from local_ai_hub.scheduler import AffinityScheduler


def test_cpu_route_admission_uses_nested_cgroup_headroom(monkeypatch):
    gib = 1024**3
    monkeypatch.setattr(scheduler_module, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(scheduler_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * gib, 8 * gib))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 8 * gib)
    monkeypatch.setattr(hardware, "linux_cgroup_headroom_bytes", lambda: (True, 128 * 1024**2))

    class RootCgroup:
        def __init__(self, path):
            self.path = path

        def read_text(self, **_kwargs):
            return str(16 * gib if self.path.endswith("memory.max") else 8 * gib)

        def exists(self):
            return True

    monkeypatch.setattr(scheduler_module, "Path", RootCgroup)
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cpu_model_leases = {}
    scheduler._background_cpu_leases = {}
    scheduler._running = False
    scheduler._switching = False
    scheduler._active_model = None
    scheduler._verified_resident_model = None
    scheduler._active_execution_resource = None
    scheduler.runtime = None

    result = scheduler._cpu_route_memory_admission(
        "candidate-model", {"required_memory_bytes": gib},
    )

    assert result["state"] == "rejected"
    assert result["reason"] == "system_memory_pressure"
    assert result["cpu_memory_available_bytes"] == 128 * 1024**2
