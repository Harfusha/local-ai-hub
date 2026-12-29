from types import SimpleNamespace

from local_ai_hub import gpu_monitor
from local_ai_hub.vram_balancer import VRAMBalancer


def test_windows_nvidia_failure_releases_probe_without_inventory(monkeypatch):
    previous = {
        "available": True, "vendor": "nvidia", "vram_available_mb": 14021,
        "capacity_gpu_identity": gpu_monitor.gpu_capacity_identity("GPU-12345678"),
        "capacity_gpu_index": 0, "timestamp": 1.0,
    }
    monkeypatch.setattr(gpu_monitor, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(gpu_monitor, "_GPU_CACHE", previous)
    monkeypatch.setattr(gpu_monitor, "_GPU_CACHE_TIME", 0.0)
    monkeypatch.setattr(gpu_monitor, "_nvidia_live", lambda: None)
    probes = []
    monkeypatch.setattr(gpu_monitor, "_rocm_live", lambda: probes.append("rocm"))
    monkeypatch.setattr(gpu_monitor, "_windows_live", lambda: probes.append("windows"))
    monkeypatch.setattr(gpu_monitor, "detect_hardware", lambda **kw: probes.append("inventory"))

    failed = gpu_monitor.get_gpu_telemetry(refresh=True)
    assert probes == []
    assert failed["available"] is False
    assert not {"vram_available_mb", "capacity_gpu_identity", "timestamp"} & failed.keys()
    status = VRAMBalancer()._status_from_telemetry(failed)
    assert status["available"] is False
    assert status["telemetry_error"] == "nvidia_smi_unavailable"
    assert status["sample_timestamp"] is None

    # A subsequent independent refresh must still allow hardware changes.
    gpu_monitor.get_gpu_telemetry(refresh=True)
    assert probes == ["rocm", "windows", "inventory"]
