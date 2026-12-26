"""Normalize persisted job progress without inventing measurements."""

import math
from typing import Any


def job_progress(state: str, value: Any) -> tuple[float | None, bool]:
    if state == "done":
        return 100.0, True
    if state == "queued":
        return 0.0, True
    if value is None or isinstance(value, bool):
        return None, False
    try:
        progress = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, False
    return (progress, True) if math.isfinite(progress) and 0 <= progress <= 100 else (None, False)
