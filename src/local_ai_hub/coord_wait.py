"""Shared bounds for event and semaphore waits."""

import math
from typing import Any

MAX_COORD_WAIT_SECONDS = 600.0


def valid_coord_wait(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and 0 <= value <= MAX_COORD_WAIT_SECONDS
    except OverflowError:
        return False
