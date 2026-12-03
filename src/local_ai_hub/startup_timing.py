"""Bounded readiness window shared by service control and update activation."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def startup_wait_seconds(config: Mapping[str, Any]) -> float:
    """Allow the supervisor's cold-start grace plus a readiness-check margin."""
    try:
        grace = float(config.get("headless", {}).get("startup_grace_seconds", 120.0))
    except (AttributeError, TypeError, ValueError, OverflowError):
        grace = 120.0
    if not math.isfinite(grace):
        grace = 120.0
    return min(330.0, max(12.0, grace + 30.0))
