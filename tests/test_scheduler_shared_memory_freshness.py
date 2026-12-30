import time

from local_ai_hub.scheduler import _gpu_capacity_bytes


def test_shared_capacity_rejects_overflowing_host_timestamp():
    sample = {
        "available": True,
        "policy_measurement_basis": "shared_unified_observed",
        "vram_total_mb": 1024,
        "policy_headroom_mb": 512,
        "host_ram_available_bytes": 1024**3,
        "host_ram_sample_timestamp": 10**400,
    }
    assert _gpu_capacity_bytes(sample) is None


def test_shared_capacity_caps_headroom_by_host_resources():
    now = time.time()
    sample = {
        "available": True,
        "policy_measurement_basis": "shared_unified_observed",
        "vram_total_mb": 1024,
        "policy_headroom_mb": 512,
        "host_ram_available_bytes": 256 * 1024**2,
        "host_ram_sample_timestamp": now,
        "host_commit_available_bytes": 128 * 1024**2,
        "host_commit_sample_timestamp": now,
        "host_commit_sample_state": "available",
    }
    import os

    expected = 128 if os.name == "nt" else 256
    assert _gpu_capacity_bytes(sample) == (1024 * 1024**2, expected * 1024**2)
