import pytest

from local_ai_hub.scheduler import _gpu_capacity_bytes


@pytest.mark.parametrize("available", [1025, float("nan"), float("inf"), -1, True])
def test_dedicated_capacity_rejects_invalid_free_memory(available):
    sample = {"available": True, "vram_total_mb": 1024, "vram_available_mb": available}
    assert _gpu_capacity_bytes(sample) is None


def test_dedicated_capacity_uses_measured_free_memory():
    sample = {"available": True, "vram_total_mb": 1024, "vram_available_mb": 512}
    assert _gpu_capacity_bytes(sample) == (1024 * 1024**2, 512 * 1024**2)
