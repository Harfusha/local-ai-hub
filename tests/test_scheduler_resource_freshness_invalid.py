import time

from local_ai_hub.scheduler import (
    _fresh_host_memory_headroom,
    _gpu_telemetry_freshness_reason,
    _host_resource_pressure_level,
)


def test_overflowing_gpu_age_fails_closed():
    sample = {"available": True, "sample_age_seconds": 10**400}
    assert _gpu_telemetry_freshness_reason(sample) == "vram_telemetry_unavailable"


def test_overflowing_host_timestamp_fails_closed():
    sample = {
        "host_ram_total_bytes": 1024,
        "host_ram_available_bytes": 512,
        "host_ram_sample_timestamp": 10**400,
    }
    assert not _fresh_host_memory_headroom(sample)
    assert _host_resource_pressure_level(sample) is None


def test_overflowing_cpu_sample_is_ignored():
    sample = {
        "host_cpu_sample_state": "available",
        "host_cpu_sample_timestamp": time.time(),
        "host_cpu_utilization_pct": 10**400,
    }
    assert _host_resource_pressure_level(sample) is None


def test_large_integer_ram_ratio_remains_bounded():
    sample = {
        "host_ram_total_bytes": 10**400,
        "host_ram_available_bytes": 10**400 // 2,
        "host_ram_sample_timestamp": time.time(),
    }
    assert _host_resource_pressure_level(sample) == "nominal"
