"""Energy math for owner-bound power telemetry samples."""
from __future__ import annotations

import math
from collections.abc import Sequence


def integrate_power_samples(samples: Sequence[tuple[float, float]]) -> float:
    """Integrate strictly increasing monotonic seconds and watts into joules."""
    if (not isinstance(samples, Sequence) or isinstance(samples, (str, bytes)) or len(samples) < 2
            or any(type(row) is not tuple or len(row) != 2
                   or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                          for value in row) for row in samples)):
        raise ValueError("recipe_power_samples_invalid")
    if any(samples[index][0] <= samples[index - 1][0] for index in range(1, len(samples))):
        raise ValueError("recipe_power_sample_time_invalid")
    return sum((samples[index][0] - samples[index - 1][0])
               * (samples[index][1] + samples[index - 1][1]) / 2
               for index in range(1, len(samples)))
