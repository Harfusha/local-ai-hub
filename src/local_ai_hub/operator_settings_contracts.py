"""Shared contract for canonical local operator runtime override settings."""
from __future__ import annotations

from typing import Any



_FEATURES = ("status", "repo", "tasks", "rag", "commands", "coord", "artifacts",
             "code_intelligence", "preprocessing", "subagents", "agent_os", "work_orchestrator")
_BOOLEAN_SETTINGS = frozenset({"preprocessing.enabled",
    "code_intelligence.enabled", "code_intelligence.serena_enabled",
    *(f"features.{name}" for name in _FEATURES)})
_PROFILES = frozenset({"auto", "cpu", "integrated", "low", "balanced", "medium", "high", "max"})
_TELEMETRY_MODES = frozenset({"off", "minimal", "full"})


def operator_settings_patch(requested: Any) -> dict[str, Any]:
    if not isinstance(requested, dict):
        raise ValueError("settings must be an object")
    patch: dict[str, Any] = {}
    for dotted, value in requested.items():
        if not isinstance(dotted, str):
            raise ValueError("setting names must be strings")
        if dotted == "hardware.profile":
            valid = type(value) is str and value in _PROFILES
        elif dotted == "telemetry.mode":
            valid = type(value) is str and value in _TELEMETRY_MODES
        else:
            valid = dotted in _BOOLEAN_SETTINGS and type(value) is bool
        if not valid:
            raise ValueError(f"unsupported or invalid setting: {dotted[:120]}")
        table, name = dotted.split(".", 1)
        patch.setdefault(table, {})[name] = value
    return patch


def operator_settings_provenance(
    *, defaults: dict[str, Any], user: dict[str, Any], runtime: dict[str, Any],
    effective: dict[str, Any],
) -> dict[str, Any]:
    """Return typed default/effective/source facts for the safe operator settings."""
    def read(source: dict[str, Any], key: str) -> tuple[Any, bool]:
        value: Any = source
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return None, False
            value = value[part]
        return value, True

    keys = ("hardware.profile", "telemetry.mode", *sorted(_BOOLEAN_SETTINGS))
    entries = []
    for key in keys:
        default, has_default = read(defaults, key)
        current, has_effective = read(effective, key)
        if not has_default or not has_effective:
            continue
        try:
            operator_settings_patch({key: default})
            operator_settings_patch({key: current})
        except ValueError:
            continue
        runtime_value, in_runtime = read(runtime, key)
        user_value, in_user = read(user, key)
        # Files are reread after Hub startup: numeric 0 is not a loaded False toggle.
        if in_runtime:
            unchanged = type(runtime_value) is type(current) and runtime_value == current
            source = "runtime overrides" if unchanged else "file changed since Hub load"
        elif in_user:
            unchanged = type(user_value) is type(current) and user_value == current
            source = "user config" if unchanged else "file changed since Hub load"
        elif default == current:
            source = "defaults"
        else:
            source = "hardware profile" if key.startswith("features.") else "active runtime"
        entry = {"key": key, "default": default, "effective": current, "source": source}
        if in_runtime:
            try:
                operator_settings_patch({key: runtime_value})
            except ValueError:
                pass
            else:
                entry["saved_override"] = runtime_value
        entries.append(entry)
    return {"available": True, "entries": entries}
