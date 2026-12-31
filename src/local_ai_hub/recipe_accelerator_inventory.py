"""Portable stock-profile hardware checks. Inventory indices are snapshot-local.

These checks do not establish CUDA runtime availability or CUDA ordinals. The
caller must separately verify runtime device binding before executing a profile.
"""
from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any

MAX_ACCELERATORS = 64


def _platform(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().casefold()
    return {"win32": "windows", "nt": "windows", "darwin": "macos"}.get(value, value)


def _architecture(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().casefold()
    return {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}.get(value, value)


def _label(value: Any) -> str | None:
    return value.strip().casefold() if isinstance(value, str) and value.strip() else None


def _driver_major(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"([0-9]{1,6})(?:\.[0-9]+)*", value.strip())
    return int(match.group(1)) if match else None


def _family(value: Any) -> str | None:
    # hardware._nvidia reports compute_cap as a number. Only established
    # Blackwell SM generations qualify; unknown future generations stay unknown.
    if type(value) not in (int, float) or not 0 < value < 100 or not math.isfinite(value):
        return None
    if 10 <= value < 11 or 12 <= value < 13:
        return "blackwell"
    return "other" if value < 10 else None


def normalize_accelerator_inventory(hardware: Mapping[str, Any]) -> dict[str, Any]:
    """Project detected hardware into bounded, non-identifying facts.

    inventory_index is the position in hardware['gpus'], never a CUDA ordinal.
    A missing or oversized inventory is unknown, and is never truncated.
    """
    if not isinstance(hardware, Mapping):
        return {"platform": None, "architecture": None, "devices": None}
    gpus = hardware.get("gpus")
    devices = None
    if isinstance(gpus, list) and len(gpus) <= MAX_ACCELERATORS:
        devices = []
        for index, gpu in enumerate(gpus):
            row = gpu if isinstance(gpu, Mapping) else {}
            vendor = _label(row.get("vendor"))
            backend = _label(row.get("backend"))
            devices.append({
                "inventory_index": index,
                "vendor": vendor,
                "backend": backend,
                "family": _family(row.get("compute_cap")) if vendor == "nvidia" and backend == "cuda" else None,
                "driver_major": _driver_major(row.get("driver")) if vendor == "nvidia" and backend == "cuda" else None,
            })
    return {
        "platform": _platform(hardware.get("platform")),
        "architecture": _architecture(hardware.get("arch", hardware.get("architecture"))),
        "devices": devices,
    }


def match_portable_capability(
    target: Mapping[str, Any],
    hardware: Mapping[str, Any],
    *,
    inventory_index: int | None = None,
) -> dict[str, Any]:
    """Check stock target facts against one device in this exact snapshot.

    Target uses portable_capability_for_profile fields. For CUDA, a single
    NVIDIA CUDA device may be selected implicitly. Multiple devices require an
    explicit inventory_index from the same snapshot. The returned index must
    never be passed to a CUDA runtime as a device ordinal without independent
    binding verification. A positive result is hardware compatibility only.
    """
    inventory = normalize_accelerator_inventory(hardware)

    def result(status: str, reason: str, index: int | None = None) -> dict[str, Any]:
        return {"status": status, "reason": reason, "inventory_index": index,
                "runtime_binding_verified": False}

    if not isinstance(target, Mapping):
        return result("unknown", "invalid_target")
    platform = _platform(target.get("platform"))
    architecture = _architecture(target.get("architecture"))
    if not all((platform, architecture, inventory["platform"], inventory["architecture"])):
        return result("unknown", "host_identity_unavailable")
    if platform != inventory["platform"] or architecture != inventory["architecture"]:
        return result("incompatible", "host_identity_mismatch")
    backend, vendor = _label(target.get("backend")), _label(target.get("vendor"))
    if backend == "cpu" and vendor == "cpu":
        if target.get("family") != "x86_64" or architecture != "x86_64":
            return result("incompatible", "cpu_family_mismatch")
        if inventory_index is not None:
            return result("unknown", "unexpected_device_selection")
        return result("compatible", "cpu_hardware_matches")
    if backend != "cuda" or vendor != "nvidia":
        return result("unknown", "unsupported_target")
    minimum = target.get("driver_min_major")
    family = _label(target.get("family"))
    if type(minimum) is not int or minimum <= 0 or family != "blackwell":
        return result("unknown", "unsupported_target")
    devices = inventory["devices"]
    if devices is None:
        return result("unknown", "inventory_unavailable")
    if inventory_index is not None:
        if type(inventory_index) is not int or not 0 <= inventory_index < len(devices):
            return result("unknown", "invalid_device_selection")
        device = devices[inventory_index]
        if device["vendor"] is None or device["backend"] is None:
            return result("unknown", "device_identity_unavailable", inventory_index)
        if device["vendor"] != vendor or device["backend"] != backend:
            return result("incompatible", "device_identity_mismatch", inventory_index)
    else:
        # Unknown rows could conceal another matching device.
        if any(d["vendor"] is None or d["backend"] is None for d in devices):
            return result("unknown", "device_identity_unavailable")
        matches = [d for d in devices if d["vendor"] == vendor and d["backend"] == backend]
        if not matches:
            return result("incompatible", "cuda_device_absent")
        if len(matches) != 1:
            return result("unknown", "device_selection_required")
        device = matches[0]
    index = device["inventory_index"]
    if device["family"] is None or device["driver_major"] is None:
        return result("unknown", "device_capability_unavailable", index)
    if device["family"] != family or device["driver_major"] < minimum:
        return result("incompatible", "device_capability_mismatch", index)
    return result("compatible", "cuda_hardware_matches", index)
