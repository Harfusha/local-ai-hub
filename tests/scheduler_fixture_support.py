"""Explicit telemetry for scheduler tests whose subject is not GPU measurement."""

from __future__ import annotations


def fresh_gpu_resource(**overrides: object) -> dict[str, object]:
    """Return a fresh measured 24 GiB GPU sample, with 20 GiB available.

    Call this only in simulated runtimes. Admission tests for missing, stale,
    or malformed telemetry must provide their actual sample unchanged.
    """
    return {
        "available": True,
        "telemetry_stale": False,
        "sample_age_seconds": 0.0,
        "vram_total_mb": 24 * 1024,
        "vram_available_mb": 20 * 1024,
        "pressure_level": "nominal",
        "context_budget_factor": 1.0,
        "throttle_background": False,
        **overrides,
    }
