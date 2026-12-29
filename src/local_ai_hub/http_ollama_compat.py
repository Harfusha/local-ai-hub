from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any

from .monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope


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
    """Bound installed inventory without loading or warming a model."""
    deadline = MonotonicDeadline.from_timeout(2.0)
    with deadline_scope(deadline) as effective:
        if effective.is_expired:
            return {"models": [], "complete": False, "error": "model inventory deadline exceeded"}
        result = _tags_response(runtime)
        if effective.is_expired:
            return {**result, "complete": False, "error": "model inventory deadline exceeded"}
        return result


def _tags_response(runtime: Any) -> dict[str, Any]:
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
        deadline = current_deadline()
        if deadline is not None and deadline.is_expired:
            return {"models": [], "complete": False, "error": "model inventory deadline exceeded"}
        try:
            names = runtime.installed_models()
        except Exception:
            return {"models": [], "complete": False, "error": "model inventory unavailable"}
        if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
            return {"models": [], "complete": False, "error": "model inventory malformed"}
        details = [{"name": name} for name in names]

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    inventory_coverage_complete = inventory_complete
    identity_complete = inventory_complete
    for row in details:
        if not isinstance(row, Mapping) or not isinstance(row.get("name"), str):
            inventory_coverage_complete = False
            identity_complete = False
            continue
        name = row["name"].strip()
        if not name or name in seen:
            inventory_coverage_complete = False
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
    return {
        "models": models,
        "complete": inventory_coverage_complete,
        "identity_complete": identity_complete,
    }


def ps_response(runtime: Any, *, timeout_seconds: float = 2.0) -> tuple[int, dict[str, Any]]:
    """Project confirmed loaded rows without converting unknown placement to zero."""
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds):
        raise ValueError("timeout_seconds must be finite")
    deadline = time.monotonic() + min(float(timeout_seconds), 5.0)
    parent = current_deadline()
    if parent is not None:
        deadline = min(deadline, parent.deadline)
    if time.monotonic() >= deadline:
        return 503, {"models": [], "complete": False, "error": "loaded model inventory deadline exceeded"}
    reader = getattr(runtime, "loaded_model_inventory", None)
    if not callable(reader):
        return 503, {"models": [], "complete": False, "error": "loaded model inventory unavailable"}
    try:
        snapshot = reader(deadline=deadline, force_refresh=True)
    except Exception:
        return 503, {"models": [], "complete": False, "error": "loaded model inventory unavailable"}
    if time.monotonic() >= deadline:
        return 503, {"models": [], "complete": False, "error": "loaded model inventory deadline exceeded"}
    if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("models"), list):
        return 503, {"models": [], "complete": False, "error": "loaded model inventory malformed"}
    complete = snapshot.get("complete") is True
    rows = snapshot["models"]

    # Compare against one installed-inventory observation. Per-row lookups can
    # select a different provider snapshot and repeat backend requests.
    listing_reader = getattr(runtime, "model_listing_inventory", None)
    installed: dict[str, str | None] | None = None
    # An empty resident inventory needs no installed-identity comparison.
    # Avoid probing unrelated providers for a cold, non-loading status read.
    native_reader = getattr(runtime, "native_ollama_metadata", None)
    native_tags: dict[str | None, dict[str, str | None]] = {}

    def native_digest(name: str, tier: str | None) -> str | None:
        if tier not in (None, "fast", "smart") or time.monotonic() >= deadline:
            return None
        if tier not in native_tags:
            native_tags[tier] = {}
            try:
                with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
                    snapshot = native_reader(
                        name, "/api/tags", timeout=max(0.001, deadline - time.monotonic()),
                        deadline=deadline, **({"tier": tier} if tier is not None else {}),
                    )
                tags = snapshot.get("models") if isinstance(snapshot, Mapping) else None
                if (isinstance(tags, list) and not snapshot.get("error") and snapshot.get("success") is not False
                        and snapshot.get("complete") is not False and time.monotonic() < deadline):
                    for item in tags:
                        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
                            native_tags[tier].clear()
                            break
                        key = item["name"].strip().casefold()
                        if not key:
                            native_tags[tier].clear()
                            break
                        native_tags[tier][key] = None if key in native_tags[tier] else _reported_digest(item)
            except Exception:
                native_tags[tier].clear()
        key = name.strip().casefold()
        if key not in native_tags[tier] and ":" not in key.rsplit("/", 1)[-1]:
            key += ":latest"
        return native_tags[tier].get(key)

    if callable(listing_reader) and any(
        not isinstance(row, Mapping) or row.get("backend") != "ollama" or not callable(native_reader)
        for row in rows
    ):
        installed = {}
        if time.monotonic() < deadline:
            try:
                with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
                    listing = listing_reader()
                listing_rows = listing.get("models") if isinstance(listing, Mapping) else None
                if isinstance(listing_rows, list) and listing.get("complete") is True:
                    for item in listing_rows:
                        if isinstance(item, Mapping) and isinstance(item.get("name"), str):
                            key = item["name"].strip().casefold()
                            installed[key] = None if key in installed else _reported_digest(item)
            except Exception:
                installed.clear()

    models: list[dict[str, Any]] = []
    identity_complete = complete
    for row in rows:
        if not isinstance(row, Mapping):
            identity_complete = False
            continue
        # Native Ollama /api/ps rows use size and size_vram. Other backends
        # must explicitly report observed placement in the normalized form.
        if row.get("backend") == "ollama" and "placement_observed" not in row:
            size, vram = _positive_int(row.get("size")), row.get("size_vram")
            observed = size is not None and type(vram) is int and 0 <= vram <= size
            row = {**row, "placement_observed": observed,
                   "size_bytes": size if observed else None,
                   "vram_bytes": vram if observed else None,
                   "placement_source": "ollama_loaded_inventory" if observed else "unknown"}
        name = row.get("name", row.get("model"))
        if not isinstance(name, str) or not name.strip():
            identity_complete = False
            continue
        size = _positive_int(row.get("size_bytes"))
        vram = row.get("vram_bytes")
        cpu = row.get("cpu_bytes")
        observed = (row.get("placement_observed") is True and size is not None
                    and type(vram) is int and 0 <= vram <= size
                    and (cpu is None or (type(cpu) is int and cpu >= 0 and cpu + vram == size)))
        digest = _reported_digest(row)
        if row.get("backend") == "basalt-cuda":
            # Do not stitch a new worker's verified digest onto the earlier
            # resident row. All advertised native identity fields must agree
            # with the fresh provider observation and the installed snapshot.
            resident_digest, digest = digest, None
            endpoint, served = row.get("endpoint_id"), row.get("served_model")
            resident_context = _positive_int(row.get("context_length"))
            identity_reader = getattr(runtime, "execution_identity", None)
            if (resident_digest is not None and row.get("identity_verified") is True
                    and row.get("status") == "loaded" and row.get("model") == name.strip()
                    and isinstance(endpoint, str) and endpoint and row.get("endpoint_url") == endpoint
                    and isinstance(served, str) and served and resident_context is not None
                    and callable(identity_reader) and time.monotonic() < deadline):
                try:
                    with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
                        identity = identity_reader(name.strip(), provider="basalt-cuda")
                    if (isinstance(identity, Mapping) and identity.get("identity_verified") is True
                            and identity.get("model") == name.strip() and identity.get("provider") == "basalt-cuda"
                            and _reported_digest({"digest": identity.get("model_digest")}) == resident_digest
                            and identity.get("endpoint_url") == endpoint and identity.get("served_model") == served
                            and _positive_int(identity.get("max_context_tokens")) == resident_context
                            and _positive_int(identity.get("provider_max_context_tokens")) == resident_context
                            and time.monotonic() < deadline):
                        digest = resident_digest
                except Exception:
                    pass
        if row.get("backend") == "ollama" and callable(native_reader):
            # A managed provider may publish the same name with a different
            # digest. Only the resident endpoint's native tags can verify it.
            current_digest = native_digest(name, row.get("tier"))
        elif installed is not None:
            key = name.strip().casefold()
            if key not in installed and ":" not in key.rsplit("/", 1)[-1]:
                key += ":latest"
            current_digest = installed.get(key)
        elif time.monotonic() < deadline:
            with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
                current_digest = _digest(runtime, name.strip())
        else:
            current_digest = None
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
            "size": size if observed else None,
            "size_vram": vram if observed else None,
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


def show_response(
    runtime: Any, model: str, *, timeout_seconds: float = 2.0, verbose: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Use native provider metadata; never synthesize model details."""
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds):
        raise ValueError("timeout_seconds must be finite")
    request = getattr(runtime, "request", None)
    if not callable(request):
        return 501, {
            "success": False, "unsupported": True, "error_code": "model_metadata_unavailable",
            "error": "selected runtime cannot provide native model metadata",
            "terminal": True, "retryable": False,
        }
    deadline = time.monotonic() + min(float(timeout_seconds), 5.0)
    # Native providers support a single attempt for bounded metadata reads.
    from .ollama import OllamaRuntime
    from .tiered_ollama import TieredOllamaRuntime
    metadata_options = {"single_attempt": True} if isinstance(runtime, (OllamaRuntime, TieredOllamaRuntime)) else {}
    parent = current_deadline()
    if parent is not None:
        deadline = min(deadline, parent.deadline)

    def installed_digest() -> str | None:
        reader = getattr(runtime, "model_digest", None)
        if not callable(reader) or time.monotonic() >= deadline:
            return None
        try:
            with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
                value = reader(model, force_refresh=True, **metadata_options)
            return _reported_digest({"digest": value})
        except Exception:
            return None

    before = installed_digest()
    if time.monotonic() >= deadline:
        return 503, {
            "success": False, "error_code": "model_metadata_deadline_exceeded",
            "error": "model metadata deadline exceeded before dispatch",
            "operation_not_started": True, "terminal": True, "retryable": False,
        }
    try:
        with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
            # Verbose tokenizer arrays can exceed the bounded metadata reader.
            result = request("/api/show", {"model": model, "verbose": verbose},
                             timeout=max(0.001, deadline - time.monotonic()),
                             **metadata_options)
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
    metadata_present = (
        any(isinstance(result.get(key), Mapping) and bool(result[key]) for key in ("details", "model_info"))
        or any(isinstance(result.get(key), str) and result[key].strip() for key in ("modelfile", "template"))
        or (isinstance(result.get("capabilities"), list) and bool(result["capabilities"]))
    )
    if not metadata_present:
        return 502, {"success": False, "error_code": "model_metadata_unavailable",
                     "error": "selected runtime returned no model metadata", "terminal": True, "retryable": False}
    after = installed_digest() if before is not None else None
    if time.monotonic() >= deadline:
        return 503, {"success": False, "error_code": "model_metadata_deadline_exceeded",
                     "error": "model metadata deadline exceeded", "terminal": True, "retryable": False}
    if before is not None and after is not None and before != after:
        return 409, {"success": False, "error_code": "model_identity_changed",
                     "error": "installed model changed while reading metadata", "terminal": True, "retryable": False}
    result["digest"] = before if before is not None and before == after else None
    result["identity_available"] = before is not None and before == after
    return 200, result
