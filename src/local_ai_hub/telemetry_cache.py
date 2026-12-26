"""Project cache observations without retaining response payloads."""
from typing import Any


def confirmed_no_dispatch(cache_hit: Any, coalesced: Any, cache_layer: Any) -> bool:
    """A stale fallback may follow an actual failed inference attempt."""
    return bool((cache_flag_measured(coalesced) and bool(coalesced)) or (
        cache_flag_measured(cache_hit) and bool(cache_hit) and cache_layer != "stale-on-error"
    ))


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


def cache_flag_measured(value: Any) -> int:
    """Distinguish an explicit false from an unreported cache observation."""
    return int(type(value) in (bool, int) and value in (0, 1))


def minimal_cache_metrics(stats: dict[str, Any]) -> dict[str, Any]:
    """Expose measured coverage separately from observed reuse and retries."""
    return {
        "cache_hit_events": stats["cache_hit_events"],
        "coalesced_events": stats["coalesced_events"],
        "cache_hit_measured_events": stats["cache_hit_measured_events"],
        "coalesced_measured_events": stats["coalesced_measured_events"],
        "retry_count_events": stats["retry_count_events"],
        "retries_observed": stats["retries_observed"] if stats["retry_count_events"] else None,
    }


def timeline_cache_observation(event_type: str, hit: Any, coalesced: Any, layer: Any,
                               hit_measured: Any = 0, coalesced_measured: Any = 0) -> dict[str, Any]:
    if event_type not in {"http", "inference"}:
        return {"cache_hit": None, "coalesced": None, "cache_layer": None}
    layer = str(layer or "") or None
    return {
        "cache_hit": bool(hit) if hit or hit_measured == 1 else None,
        "coalesced": bool(coalesced) if coalesced or coalesced_measured == 1 else None,
        "cache_layer": layer,
    }
