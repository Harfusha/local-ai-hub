"""One read-only resident-model projection for status and operator inventory."""
from __future__ import annotations

import time
from typing import Any


def resident_model_snapshot(runtime: Any, *, deadline: float | None = None) -> dict[str, Any]:
    # A reachable backend can confirm rows even when the inventory as a whole is incomplete.
    try:
        inventory = runtime.loaded_model_inventory(deadline=deadline if deadline is not None else time.monotonic() + 2.0)
    except Exception:
        inventory = {}
    if not isinstance(inventory, dict):
        inventory = {}
    observed_rows = inventory.get("models")
    observed = inventory.get("backend_available") is True and isinstance(observed_rows, list)
    available = observed and inventory.get("complete") is True
    models = []
    if observed:
        for entry in observed_rows:
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
                available = False
                continue
            backend = entry.get("backend")
            if backend != "ollama" and entry.get("status") != "loaded":
                # A transitional or malformed row cannot establish that no
                # models are resident, even if the provider marked it complete.
                available = False
                continue
            if backend == "ollama":
                # Strict inventory preserves the provider's raw /api/ps
                # size and size_vram rather than the normalized details
                # view. The same complete pair establishes placement here
                # without another inventory read (including real zero VRAM).
                ollama_size = entry.get("size")
                ollama_vram = entry.get("size_vram")
                placement_observed = (
                    type(ollama_size) is int and ollama_size > 0
                    and type(ollama_vram) is int and 0 <= ollama_vram <= ollama_size
                )
                placement_source = "ollama_loaded_inventory" if placement_observed else "unknown"
            else:
                placement_observed = entry.get("placement_observed") is True
                placement_source = entry.get("placement_source")
            runner_memory_status = entry.get("runner_memory_status")
            runner_memory_effective_state = entry.get("runner_memory_effective_state")
            row: dict[str, Any] = {
                "name": entry["name"],
                "placement_observed": placement_observed,
                "placement_source": (
                    placement_source
                    if placement_observed and isinstance(placement_source, str) and placement_source in {
                        "runner_memory_effective", "ollama_loaded_inventory", "magnitude_native_lifecycle",
                    }
                    else "unknown"
                ),
                "size_bytes": None,
                "vram_bytes": None,
                "cpu_bytes": None,
                "gpu_fraction": None,
                "cpu_offload_fraction": None,
                "context_length": None,
                "parameter_size": None,
                "quantization": None,
                "runner_memory_status": (
                    runner_memory_status
                    if isinstance(runner_memory_status, str) and runner_memory_status in {
                        "unavailable", "unmeasured", "measuring", "measured", "failed", "unknown",
                    }
                    else "unavailable"
                ),
                "runner_memory_effective_state": (
                    runner_memory_effective_state
                    if isinstance(runner_memory_effective_state, str) and runner_memory_effective_state in {
                        "unknown", "not_loaded", "invalid", "observed",
                    }
                    else "unknown"
                ),
                "runner_memory_effective": None,
                "runner_resize_capabilities": None,
            }
            effective_memory = entry.get("runner_memory_effective")
            if row["runner_memory_effective_state"] == "observed":
                if (
                    row["runner_memory_status"] == "measured"
                    and row["placement_source"] == "runner_memory_effective"
                    and isinstance(effective_memory, dict)
                ):
                    row["runner_memory_effective"] = effective_memory
                else:
                    row["runner_memory_effective_state"] = "invalid"
            resize_capabilities = entry.get("runner_resize_capabilities")
            if (
                isinstance(resize_capabilities, dict)
                and type(resize_capabilities.get("in_place_context_resize")) is bool
                and type(resize_capabilities.get("in_place_moe_placement_resize")) is bool
            ):
                row["runner_resize_capabilities"] = {
                    "in_place_context_resize": resize_capabilities["in_place_context_resize"],
                    "in_place_moe_placement_resize": resize_capabilities["in_place_moe_placement_resize"],
                }
            if backend in ("ollama", "llama.cpp-cpu", "llama.cpp-cuda", "llama.cpp-sycl", "llama.cpp-vulkan", "basalt-cuda", "magnitude"):
                row["backend"] = backend
            if backend in ("llama.cpp-cpu", "llama.cpp-cuda", "llama.cpp-sycl", "llama.cpp-vulkan", "basalt-cuda"):
                # The inventory already confirmed status=loaded above. Keep
                # the actual runner alias separate from its mapped logical name.
                row["status"] = "loaded"
                alias = entry.get("served_model")
                if isinstance(alias, str) and 0 < len(alias) <= 256 and all(c.isalnum() or c in "._:+-" for c in alias):
                    row["served_model"] = alias
            details = entry.get("details")
            details = details if isinstance(details, dict) else {}
            for key, source in (("parameter_size", "parameter_size"), ("quantization", "quantization_level")):
                value = entry.get(key) or details.get(source)
                if isinstance(value, str) and value:
                    row[key] = value
            for key, source in (
                ("size_bytes", "size"),
                ("vram_bytes", "size_vram"),
                ("context_length", "context_length"),
            ):
                value = entry.get(source, entry.get(key))
                if type(value) is int and value > 0:
                    row[key] = value
            if backend == "basalt-cuda":
                # Occupancy is independent of the exact bound artifact proof.
                # Reuse the one observed receipt; never expose its digest or
                # treat missing/malformed verification as a positive result.
                verified, digest = entry.get("identity_verified"), entry.get("digest")
                row["identity_verified"] = (
                    True if verified is True and isinstance(digest, str) and len(digest) == 64
                    and all(c in "0123456789abcdef" for c in digest)
                    else False if verified is False else None
                )
                # The native plan is not a measurement of current allocated memory.
                # Expose only selected safe estimates, never the raw native plan.
                plan = entry.get("native_plan")
                memory = plan.get("memory") if isinstance(plan, dict) else None
                if isinstance(memory, dict) and row["context_length"] is not None and memory.get("context") == row["context_length"]:
                    settings: dict[str, Any] = {}
                    kv = memory.get("kv")
                    if isinstance(kv, str) and 0 < len(kv) <= 32 and all(c.isalnum() or c in "_-" for c in kv):
                        settings["kv"] = kv
                    if type(plan.get("spec")) is int and plan["spec"] >= 0:
                        settings["spec"] = plan["spec"]
                    cards, host = memory.get("cards"), memory.get("host")
                    if isinstance(cards, list) and len(cards) == 1 and isinstance(cards[0], dict):
                        planned = cards[0].get("used")
                        if type(planned) is int and planned >= 0:
                            settings["gpu_planned_bytes"] = planned
                    if isinstance(host, dict) and type(host.get("expert_bytes")) is int and host["expert_bytes"] >= 0:
                        settings["host_expert_planned_bytes"] = host["expert_bytes"]
                    if settings:
                        row["native_plan_settings"] = settings
            if backend == "ollama":
                # Do not publish inconsistent or undeclared placement from
                # arbitrary normalized fields supplied in an external row.
                row["size_bytes"] = ollama_size if type(ollama_size) is int and ollama_size > 0 else None
                row["vram_bytes"] = None
                if placement_observed:
                    cpu = ollama_size - ollama_vram
                    row.update(vram_bytes=ollama_vram, cpu_bytes=cpu,
                               gpu_fraction=round(ollama_vram / ollama_size, 4),
                               cpu_offload_fraction=round(cpu / ollama_size, 4))
            elif placement_observed:
                vram = entry.get("vram_bytes", entry.get("size_vram"))
                cpu = entry.get("cpu_bytes")
                size = entry.get("size_bytes", entry.get("size"))
                if type(vram) is int and vram >= 0:
                    row["vram_bytes"] = vram
                if type(cpu) is int and cpu >= 0:
                    row["cpu_bytes"] = cpu
                if type(size) is int and size > 0 and type(vram) is int and 0 <= vram <= size:
                    row["gpu_fraction"] = vram / size
                if type(size) is int and size > 0 and type(cpu) is int and 0 <= cpu <= size:
                    row["cpu_offload_fraction"] = cpu / size
            models.append(row)
    return {
        "success": True,
        "loaded_models_available": available,
        "loaded_model_inventory_partial": observed and not available,
        "loaded_model_details": models,
    }



def native_backend_summary(config: dict[str, Any], runtime: Any, installed: Any, resident: Any) -> dict[str, Any]:
    """Project existing native installation and occupancy observations separately."""
    from .basalt_routes import configured_basalt_model_ids

    settings = config.get("basalt", {})
    enabled = isinstance(settings, dict) and settings.get("enabled") is True
    configured = sorted(configured_basalt_model_ids(config)) if enabled else []
    owner = getattr(getattr(runtime, "fast", runtime), "basalt", None)
    supports = getattr(owner, "supports", None)
    supported = {name for name in configured if callable(supports) and supports(name)}
    installed_rows = installed.get("models") if isinstance(installed, dict) else None
    installed_complete = (isinstance(installed_rows, list) and installed.get("complete") is True
                          and all(isinstance(row, dict) and isinstance(row.get("name"), str)
                                  and row["name"].strip() for row in installed_rows))
    native_installed = {}
    if installed_complete:
        for row in installed_rows:
            if row.get("backend") != "basalt-cuda" or row["name"] not in supported:
                continue
            if row["name"] in native_installed:
                installed_complete = False
                break
            native_installed[row["name"]] = row
    resident_rows = resident.get("loaded_model_details") if isinstance(resident, dict) else None
    resident_complete = isinstance(resident_rows, list) and resident.get("loaded_models_available") is True
    native_resident = {row["name"]: row for row in (resident_rows if isinstance(resident_rows, list) else []) if isinstance(row, dict)
                       and row.get("backend") == "basalt-cuda" and row.get("status") == "loaded"
                       and isinstance(row.get("name"), str) and row["name"] in supported}
    models = []
    for name in configured:
        entry = native_installed.get(name) if installed_complete and name in supported else None
        present = (entry.get("installed") if entry is not None and type(entry.get("installed")) is bool
                   else False if installed_complete and name in supported and entry is None else None)
        digest = entry.get("digest") if entry is not None else None
        verified = (isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)) if present is True else None
        current = native_resident.get(name)
        occupancy = True if current is not None else False if resident_complete and name in supported else None
        resident_verified = current.get("identity_verified") if current is not None else None
        models.append({"name": name, "installed": present, "artifact_identity_verified": verified,
                       "resident": occupancy, "resident_identity_verified": resident_verified if type(resident_verified) is bool else None})
    running = True if any(row["resident"] is True for row in models) else (
        False if models and all(row["resident"] is False for row in models) else None
    )
    return {"enabled": enabled, "configured_models": len(configured), "provider_available": bool(supported),
            "installed_inventory_complete": installed_complete if installed is not None else None,
            "resident_inventory_complete": resident_complete if supported and resident is not None else None,
            "running": running, "models": models}


def resident_general_route(app: Any) -> dict[str, Any]:
    """One bounded, read-only general-role observation, never load permission."""
    import re
    from copy import deepcopy
    from .basalt_profiles import experimental_mini
    from .basalt_routes import configured_basalt_routes
    from .features import FeatureSet
    from .monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope

    config = app.config
    model = config.get("models", {}).get("general")
    enabled = FeatureSet(config).tasks
    scheduler = getattr(app, "scheduler", None)
    dispatch_supported = callable(getattr(scheduler, "submit_resident_basalt", None))
    route: dict[str, Any] = {
        "version": 1, "role": "general",
        "configured_model": None,
        "text_model_tasks": enabled, "resident_only_dispatch": dispatch_supported,
        "eligible": False, "reason": "general_model_missing", "model": None,
    }
    result = {"success": True, "role_projection": route}
    if not isinstance(model, str) or not model:
        return result
    if not re.fullmatch(r"basalt:[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}", model):
        route["reason"] = "general_not_basalt"
        return result
    route["configured_model"] = model
    # The resident-only general POST explicitly requires a structured JSON
    # response. Other ordinary configured roles can enable global tasks, but
    # cannot qualify this exact experimental plain-text-only native alias.
    if experimental_mini(model):
        route["reason"] = "general_model_plain_text_only"
        return result
    if not enabled:
        route["reason"] = "text_model_tasks_disabled"
        return result
    if not dispatch_supported:
        route["reason"] = "resident_dispatch_unavailable"
        return result
    runtime = app.runtime
    owner = getattr(runtime, "fast", runtime)
    router = getattr(owner, "basalt", None)
    selected_config = deepcopy(configured_basalt_routes(config).get(model))
    if router is None or selected_config is None:
        route["reason"] = "provider_unavailable"
        return result

    def config_current() -> bool:
        return (app.config is config and app.runtime is runtime
                and getattr(runtime, "fast", runtime) is owner and getattr(owner, "basalt", None) is router
                and getattr(app, "scheduler", None) is scheduler
                and callable(getattr(scheduler, "submit_resident_basalt", None))
                and config.get("models", {}).get("general") == model
                and configured_basalt_routes(config).get(model) == selected_config
                and FeatureSet(config).tasks)

    def valid_digest(value: Any) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None
    with resident_relevance_deadline_scope(MonotonicDeadline(.8)) as deadline:
        try:
            if not router.supports(model):
                route["reason"] = "provider_unavailable"
                return result
            blocker_fn = getattr(router, "preparation_blocker", None)
            blocker = blocker_fn(model) if callable(blocker_fn) else None
            from .basalt_profiles import UNAVAILABLE_BASALT_FILES
            if isinstance(blocker, str) and (blocker in UNAVAILABLE_BASALT_FILES or blocker == "basalt_route_missing"):
                route["reason"] = blocker
                return result
            # One exact owned inventory observation already binds the loaded
            # artifact receipt to the current native generation. Repeating
            # installed digest and execution identity on another observation
            # cannot strengthen that same snapshot.
            snapshot = router.resident_role_inventory(model)
            if deadline.is_expired:
                route["reason"] = "deadline_exceeded"
                return result
            rows = snapshot.get("models")
            failure = None
            if snapshot.get("complete") is not True or not isinstance(rows, list):
                failure = "resident_inventory_incomplete"
            elif not rows:
                failure = "resident_not_loaded"
            else:
                row = rows[0]
                if (len(rows) != 1 or not isinstance(row, dict)
                        or row.get("name") != model or row.get("model") != model
                        or row.get("backend") != "basalt-cuda" or row.get("status") != "loaded"
                        or type(row.get("context_length")) is not int or row["context_length"] < 4096):
                    failure = "resident_mismatch"
            if failure is not None:
                # Preserve the existing installed proof diagnostic on cold or
                # ambiguous occupancy; never let it certify a resident row.
                route["reason"] = failure if valid_digest(router.model_digest(model)) else "identity_unverified"
                if deadline.is_expired:
                    route["reason"] = "deadline_exceeded"
                return result
            digest = row.get("digest")
            if row.get("identity_verified") is not True or not valid_digest(digest):
                route["reason"] = "identity_unverified"
                return result
            if not config_current():
                route["reason"] = "resident_mismatch"
                return result
            if deadline.is_expired:
                route["reason"] = "deadline_exceeded"
                return result
            route.update(eligible=True, reason="resident_available", model={
                "id": model, "backend": "basalt-cuda", "context_length": row["context_length"],
                "installed": True, "owned_by": "basalt", "status": "loaded",
                "identity_verified": True, "digest": digest,
            })
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            route["reason"] = "deadline_exceeded" if deadline.is_expired else "resident_unavailable"
    return result

def resident_vision_route(app: Any) -> dict[str, Any]:
    """Negotiate strict vision capability, not model residency or permission to load."""
    from .features import FeatureSet

    config = app.config
    model = config.get("models", {}).get("vision")
    dispatch = callable(getattr(getattr(app, "scheduler", None), "submit_resident_vision", None))
    enabled = FeatureSet(config).vision
    route: dict[str, Any] = {
        "version": 1, "role": "vision", "configured_model": None,
        "resident_only_dispatch": dispatch, "vision_tasks": enabled,
        "managed_generation_verified": False, "resident_model_verified": False,
        "eligible": False, "reason": "vision_model_missing", "model": None,
    }
    result = {"success": True, "role_projection": route}
    if not isinstance(model, str) or not model:
        return result
    route["configured_model"] = model
    if not enabled:
        route["reason"] = "vision_disabled"
        return result
    if not dispatch:
        route["reason"] = "resident_dispatch_unavailable"
        return result
    runtime = app.runtime
    verify = getattr(runtime, "_managed_vision_identity", None)
    if not callable(verify):
        route["reason"] = "managed_generation_unavailable"
        return result
    try:
        # Verify the currently owned managed generation only. The strict POST
        # checks the exact model alias, image capability and loaded context.
        if verify(model) is None:
            route["reason"] = "managed_generation_unavailable"
            return result
        # No model inventory here. Even a verified router generation may be
        # empty/serving another alias; the strict POST must prove actual loaded
        # context and atomically admit the existing route or refuse unsent.
        route.update(managed_generation_verified=True, reason="managed_generation_verified")
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        route["reason"] = "managed_generation_unavailable"
    return result
