import pytest

from local_ai_hub.scheduler import _gpu_capacity_bytes


def test_dedicated_capacity_respects_conservative_policy_headroom():
    sample = {
        "available": True,
        "vram_total_mb": 1024,
        "vram_available_mb": 800,
        "policy_measurement_basis": "dedicated_observed",
        "policy_headroom_mb": 100,
    }
    assert _gpu_capacity_bytes(sample) == (1024 * 1024**2, 100 * 1024**2)
    sample["vram_available_mb"] = 50
    assert _gpu_capacity_bytes(sample) == (1024 * 1024**2, 50 * 1024**2)


@pytest.mark.parametrize("headroom", [None, True, -1, 1025, float("nan"), 10**400])
def test_invalid_dedicated_policy_headroom_fails_closed(headroom):
    sample = {
        "available": True,
        "vram_total_mb": 1024,
        "vram_available_mb": 800,
        "policy_measurement_basis": "dedicated_observed",
        "policy_headroom_mb": headroom,
    }
    assert _gpu_capacity_bytes(sample) is None
