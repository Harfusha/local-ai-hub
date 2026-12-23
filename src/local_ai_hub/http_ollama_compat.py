from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any


def _positive_int(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _digest(runtime: Any, model: str) -> str | None:
    reader = getattr(runtime, "model_listing_digest", None)
    if not callable(reader):
        return None
    try:
        value = reader(model)
    except Exception:
        return None
    if isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value):
        return value
    return None


def _reported_digest(row: Mapping[str, Any]) -> str | None:
    value = row.get("digest", row.get("model_digest"))
    if not isinstance(value, str):
        return None
    normalized = value.removeprefix("sha256:").lower()
    return normalized if len(normalized) == 64 and all(char in "0123456789abcdef" for char in normalized) else None


def tags_response(runtime: Any) -> dict[str, Any]:
    """Project installed inventory; unknown identity and size stay null."""
    inventory_reader = getattr(runtime, "model_listing_inventory", None)
    inventory_complete = True
    if callable(inventory_reader):
        try:
            inventory = inventory_reader()
        except Exception:
            return {"models": [], "complete": False, "error": "model inventory unavailable"}
        if not isinstance(inventory, Mapping) or not isinstance(inventory.get("models"), list):
            return {"models": [], "complete": False, "error": "model inventory malformed"}
        details = inventory["models"]
        inventory_complete = inventory.get("complete") is True
    else:
        details_reader = getattr(runtime, "model_listing_details", None)
        try:
            details = details_reader() if callable(details_reader) else None
        except Exception:
            details = None
    if not isinstance(details, list):
        try:
            names = runtime.installed_models()
        except Exception:
            return {"models": [], "complete": False, "error": "model inventory unavailable"}
        if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
            return {"models": [], "complete": False, "error": "model inventory malformed"}
        details = [{"name": name} for name in names]

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    identity_complete = inventory_complete
    for row in details:
        if not isinstance(row, Mapping) or not isinstance(row.get("name"), str):
            identity_complete = False
            continue
        name = row["name"].strip()
        if not name or name in seen:
            identity_complete = False
            continue
        seen.add(name)
        digest = _reported_digest(row)
        if digest is None:
            identity_complete = False
        models.append({
            "name": name,
            "model": name,
            "size": _positive_int(row.get("size_bytes")),
            "digest": digest,
            "context_length": _positive_int(row.get("context_length")),
            "identity_available": digest is not None,
        })
    return {"models": models, "complete": identity_complete}


def ps_response(runtime: Any, *, timeout_seconds: float = 2.0) -> tuple[int, dict[str, Any]]:
    """Project confirmed loaded rows without converting unknown placement to zero."""
    deadline = time.monotonic() + max(0.05, min(float(timeout_seconds), 5.0))
    reader = getattr(runtime, "loaded_model_inventory", None)
    if not callable(reader):
        return 503, {"models": [], "complete": False, "error": "loaded model inventory unavailable"}
    try:
        snapshot = reader(deadline=deadline, force_refresh=True)
    except Exception:
        return 503, {"models": [], "complete": False, "error": "loaded model inventory unavailable"}
    if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("models"), list):
        return 503, {"models": [], "complete": False, "error": "loaded model inventory malformed"}
    complete = snapshot.get("complete") is True
    rows = snapshot["models"]

    models: list[dict[str, Any]] = []
    identity_complete = complete
    for row in rows:
        if not isinstance(row, Mapping):
            identity_complete = False
            continue
        name = row.get("name", row.get("model"))
        if not isinstance(name, str) or not name.strip():
            identity_complete = False
            continue
        observed = row.get("placement_observed") is True
        digest = _reported_digest(row)
        current_digest = _digest(runtime, name.strip())
        context_length = _positive_int(row.get("context_length"))
        identity_matches_installed = (
            digest == current_digest if digest is not None and current_digest is not None else None
        )
        identity_state = (
            "stale" if identity_matches_installed is False
            else "verified" if identity_matches_installed is True and context_length is not None
            else "unknown"
        )
        if identity_state != "verified":
            identity_complete = False
        models.append({
            "name": name.strip(),
            "model": name.strip(),
            "digest": digest,
            "size": _positive_int(row.get("size_bytes")) if observed else None,
            "size_vram": row.get("vram_bytes") if observed and type(row.get("vram_bytes")) is int and row["vram_bytes"] >= 0 else None,
            "context_length": context_length,
            "placement_observed": observed,
            "placement_source": row.get("placement_source", "unknown") if observed else "unknown",
            "size_bytes_scope": "resident_weights",
            "identity_available": digest is not None,
            "identity_matches_installed": identity_matches_installed,
            "identity_state": identity_state,
        })
    response_complete = complete and identity_complete
    return (200 if response_complete else 503), {
        "models": models,
        "complete": response_complete,
        "inventory_complete": complete,
        "identity_complete": identity_complete,
        "loaded_models_available": response_complete,
        "partial": not response_complete,
    }


def show_response(runtime: Any, model: str, *, timeout_seconds: float = 2.0) -> tuple[int, dict[str, Any]]:
    """Use native provider metadata; never synthesize model details."""
    request = getattr(runtime, "request", None)
    if not callable(request):
        return 501, {
            "success": False, "unsupported": True, "error_code": "model_metadata_unavailable",
            "error": "selected runtime cannot provide native model metadata",
            "terminal": True, "retryable": False,
        }
    try:
        result = request("/api/show", {"model": model}, timeout=timeout_seconds)
    except Exception:
        return 502, {
            "success": False, "error_code": "model_metadata_unavailable",
            "error": "selected runtime model metadata request failed",
            "terminal": False, "retryable": True,
        }
    if not isinstance(result, Mapping):
        return 502, {
            "success": False, "error_code": "model_metadata_malformed",
            "error": "selected runtime returned malformed model metadata",
            "terminal": False, "retryable": True,
        }
    result = dict(result)
    if result.get("unsupported") is True:
        return 501, result
    if result.get("success") is False or result.get("error"):
        status = result.get("status_code")
        return (status if type(status) is int and 400 <= status <= 599 else 502), result
    return 200, result
