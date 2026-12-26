from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def configured_model_fallback_limit(config: Mapping[str, Any]) -> int:
    """Return safe cross-model retry count; malformed runtime values disable fallback."""
    resilience = config.get("resilience", {}) if isinstance(config, Mapping) else {}
    if not isinstance(resilience, Mapping) or resilience.get("model_fallback_enabled", True) is not True:
        return 0
    limit = resilience.get("max_model_fallbacks", 2)
    if type(limit) is not int or not 0 <= limit <= 15:
        return 0
    return limit
