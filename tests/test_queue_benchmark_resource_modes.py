"""Admission evidence must describe the sample that made this decision."""

from types import SimpleNamespace

import pytest

from local_ai_hub.async_jobs import AsyncJobManager


@pytest.mark.parametrize("pressure", ["nominal", "moderate", "high", "critical", "unknown"])
def test_queue_does_not_probe_model_capacity(pressure):
    def provider():
        pytest.fail("Queue admission must not probe GPU capacity")

    manager = object.__new__(AsyncJobManager)
    manager.scheduler = SimpleNamespace(resource_status=provider)
    result = manager._resource_admission()
    assert result == {"state": "accepted", "reason": "model_capacity_checked_at_dispatch", "retryable": False}


def test_vram_balancer_preserves_sample_timestamp_and_age_when_provided():
    import time
    from local_ai_hub.vram_balancer import VRAMBalancer

    balancer = VRAMBalancer({"models": {}})
    now = time.time() - 0.5
    status = balancer._status_from_telemetry({
        "available": True,
        "vendor": "nvidia",
        "gpu_name": "RTX",
        "vram_total_mb": 16000.0,
        "vram_used_mb": 4000.0,
        "vram_available_mb": 12000.0,
        "vram_used_pct": 25.0,
        "timestamp": now,
    })
    assert status["sample_timestamp"] == now
    assert isinstance(status["sample_age_seconds"], float)
    assert status["sample_age_seconds"] >= 0.0

    # Fallback or missing timestamp leaves them as None
    fallback = balancer._sampling_timeout_fallback_locked()
    assert fallback["sample_timestamp"] is None
    assert fallback["sample_age_seconds"] is None

    status_no_ts = balancer._status_from_telemetry({
        "available": True,
        "vendor": "nvidia",
        "gpu_name": "RTX",
        "vram_total_mb": 16000.0,
        "vram_used_mb": 4000.0,
        "vram_available_mb": 12000.0,
        "vram_used_pct": 25.0,
    })
    assert status_no_ts["sample_timestamp"] is None
    assert status_no_ts["sample_age_seconds"] is None

def test_local_lint_is_not_blocked_by_model_pressure(tmp_path):
    scheduler = SimpleNamespace(resource_status=lambda: {
        "available": True, "pressure_level": "critical", "throttle_background": True,
        "context_budget_factor": 0.25,
    })
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"general": "test-model"}, "speculative_lint": {"enabled": True}},
        scheduler, SimpleNamespace(), lambda *_args: {"success": True},
    )
    try:
        lint = manager.submit("speculative_lint", {"root": str(tmp_path), "paths": ["a.py"]},
                              dispatch_delay_seconds=30)
        inference = manager.submit("reason", {"task": "test"}, dispatch_delay_seconds=30)
        assert lint["success"] is True
        assert lint["admission"]["reason"] == "model_resources_not_required"
        assert inference["success"] is True
        assert inference["admission"]["reason"] == "model_capacity_checked_at_dispatch"
    finally:
        manager.close()
