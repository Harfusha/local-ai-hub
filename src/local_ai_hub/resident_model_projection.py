"""One read-only resident-model projection for status and operator inventory."""
from __future__ import annotations

import time
from typing import Any


def resident_model_snapshot(runtime: Any, *, deadline: float | None = None) -> dict[str, Any]:
    # A reachable backend can confirm rows even when the inventory as a whole is incomplete.
    inventory = runtime.loaded_model_inventory(deadline=deadline if deadline is not None else time.monotonic() + 2.0)
    observed_rows = inventory.get("models")
    observed = inventory.get("backend_available") is True and isinstance(observed_rows, list)
    available = observed and inventory.get("complete") is True
    models = []
    if observed:
        for entry in observed_rows:
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
                continue
            backend = entry.get("backend")
            if backend != "ollama" and entry.get("status") != "loaded":
                continue
            placement_observed = entry.get("placement_observed") is True
            placement_source = entry.get("placement_source")
            row: dict[str, Any] = {
                "name": entry["name"],
                "placement_observed": placement_observed,
                "placement_source": (
                    placement_source
                    if placement_observed and isinstance(placement_source, str) and placement_source in {
                        "runner_memory_effective", "ollama_loaded_inventory",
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
                    entry.get("runner_memory_status")
                    if entry.get("runner_memory_status") in {
                        "unavailable", "unmeasured", "measuring", "measured", "failed", "unknown",
                    }
                    else "unavailable"
                ),
                "runner_memory_effective_state": (
                    entry.get("runner_memory_effective_state")
                    if entry.get("runner_memory_effective_state") in {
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
            if backend in ("ollama", "llama.cpp-cpu", "llama.cpp-cuda", "llama.cpp-sycl", "llama.cpp-vulkan", "basalt-cuda"):
                row["backend"] = backend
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
            if placement_observed:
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

