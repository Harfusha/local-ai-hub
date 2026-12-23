"""Shared interpretation of observability settings for server and MCP."""
from collections.abc import Mapping
from typing import Any


def telemetry_mode_settings(config: Mapping[str, Any]) -> tuple[str, bool, bool]:
    """Return mode, telemetry enabled and endpoint statistics enabled."""
    observability = config.get("observability", {})
    telemetry = config.get("telemetry", {})
    observability = observability if isinstance(observability, Mapping) else {}
    telemetry = telemetry if isinstance(telemetry, Mapping) else {}
    raw_mode = telemetry.get("mode")
    mode = str(raw_mode or "").lower()
    if observability.get("enabled") is False or mode == "off":
        return "off", False, False
    if observability.get("enabled") is True and raw_mode in (None, ""):
        return "full", True, True
    if mode == "minimal":
        return mode, True, False
    if mode == "full":
        return mode, True, True
    enabled = bool(observability.get("enabled", True))
    return mode, enabled, enabled
