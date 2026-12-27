"""Sampling cadence for benchmark resource adapters."""

import math
from typing import Any


def benchmark_sample_interval(balancer: Any) -> float:
    # Read the class contract to avoid dynamic mock attributes.
    value = getattr(type(balancer), "benchmark_sample_interval_seconds", 0.1)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return float(value)
    return 0.1
