"""Project cache observations without retaining response payloads."""
from typing import Any


def http_cache_observation(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {"cache_hit": None, "coalesced": None, "cache_layer": ""}
    nested = data.get("_local_ai_cache")
    nested = nested if isinstance(nested, dict) else {}
    hit = nested.get("hit", data.get("cache_hit"))
    coalesced = nested.get("coalesced", data.get("coalesced"))
    layer = nested.get("layer", data.get("cache_layer", ""))
    return {
        "cache_hit": hit if type(hit) is bool else None,
        "coalesced": coalesced if type(coalesced) is bool else None,
        "cache_layer": layer[:80] if isinstance(layer, str) else "",
    }


def timeline_cache_observation(event_type: str, hit: Any, coalesced: Any, layer: Any) -> dict[str, Any]:
    if event_type not in {"http", "inference"}:
        return {"cache_hit": None, "coalesced": None, "cache_layer": None}
    layer = str(layer or "") or None
    known_layer = layer in {"exact", "semantic", "ollama", "single-flight"}
    return {
        "cache_hit": bool(hit) if hit or known_layer else None,
        "coalesced": bool(coalesced) if coalesced or known_layer else None,
        "cache_layer": layer,
    }
