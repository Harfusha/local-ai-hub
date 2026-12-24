"""Pure explicit Basalt registry and role selection; no hardware probing or loading."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

_TEXT_ROLES = ("fast_code", "heavy_code", "reasoning", "general", "background_code",
               "draft_code", "opencode", "vision", "compression_fallback", "context_relevance_model")


def configured_basalt_routes(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return exact explicitly provisioned route declarations, not readiness claims."""
    settings = config.get("basalt", {})
    if not isinstance(settings, Mapping) or settings.get("enabled") is not True:
        return {}
    entries = settings.get("models")
    common = {key: value for key, value in settings.items() if key != "models"}
    if entries is None or entries == {}:
        logical = settings.get("model")
        entries = {logical: {}} if isinstance(logical, str) else {}
    if not isinstance(entries, Mapping):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for logical, override in entries.items():
        if (not isinstance(logical, str) or not logical.strip() or logical != logical.strip()
                or "\x00" in logical or not isinstance(override, Mapping)
                or override.get("enabled", True) is False or override.get("model", logical) != logical):
            continue
        route = {**common, **override, "model": logical}
        if all(isinstance(route.get(key), str) and route[key].strip() and "\x00" not in route[key]
               for key in ("pack", "alias", "executable", "python")):
            result[logical] = route
    return result


def configured_basalt_model_ids(config: Mapping[str, Any], *, distinct_only: bool = False) -> frozenset[str]:
    """Namespaced IDs have no ambiguous ordinary provider fallback identity."""
    ids = configured_basalt_routes(config)
    return frozenset(name for name in ids if not distinct_only or name.startswith("basalt:"))


def qualified_basalt_role_models(config: Mapping[str, Any], *, physically_qualified_ids: Collection[str],
                                 requested_roles: Mapping[str, Any] | None = None) -> dict[str, str]:
    """Intersect explicit role choices with independently accepted provider IDs.

    This is selection only; a hardware candidate, installed pack or configured
    alias never qualifies a model. Native acceptance must independently supply
    the exact logical IDs eligible for this hardware and workload. Roles needing
    images or tool calling also require their explicit route capabilities.
    """
    roles = requested_roles if requested_roles is not None else config.get("models", {})
    if not isinstance(roles, Mapping) or isinstance(physically_qualified_ids, (str, bytes)):
        return {}
    routes = configured_basalt_routes(config)
    output: dict[str, str] = {}
    for role in _TEXT_ROLES:
        name = roles.get(role)
        if not isinstance(name, str) or name not in routes or name not in physically_qualified_ids:
            continue
        route = routes[name]
        if (role == "vision" and route.get("allow_images") is not True
                or role == "opencode" and route.get("allow_tools") is not True):
            continue
        output[role] = name
    return output
