"""Directions and conservative comparisons for recipe benchmark measurements."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from statistics import median
from typing import Any

METRIC_DIRECTIONS = {
    "quality_score": 1,
    "duration_ms": -1,
    "energy_j": -1,
    "peak_memory_mib": -1,
    "peak_vram_mib": -1,
    "ttft_ms": -1,
    "throughput_per_second": 1,
    "cold_start_ms": -1,
    "warm_start_ms": -1,
}
OPTIONAL_METRICS = tuple(key for key in METRIC_DIRECTIONS if key not in {"quality_score", "duration_ms"})


def metric_number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def dominates(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Require equal measured dimensions. Unknown values never imply superiority."""
    left_keys = {key for key in METRIC_DIRECTIONS if metric_number(left.get(key))}
    right_keys = {key for key in METRIC_DIRECTIONS if metric_number(right.get(key))}
    if left_keys != right_keys or not {"quality_score", "duration_ms"} <= left_keys:
        return False
    a = [left[key] * direction for key, direction in METRIC_DIRECTIONS.items() if key in left_keys]
    b = [right[key] * direction for key, direction in METRIC_DIRECTIONS.items() if key in right_keys]
    return all(x >= y for x, y in zip(a, b)) and any(x > y for x, y in zip(a, b))


def aggregate_optional(rows: Sequence[Mapping[str, Any]]) -> dict[str, float | None]:
    """Use worst observed peaks and median timings; incomplete dimensions stay unknown."""
    result = {}
    for key in OPTIONAL_METRICS:
        values = [row.get(key) for row in rows]
        result[key] = (max(values) if key in {"peak_memory_mib", "peak_vram_mib"} else median(values)
                       ) if values and all(metric_number(value) for value in values) else None
    return result
