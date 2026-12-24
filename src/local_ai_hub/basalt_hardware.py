"""Pure Basalt v0.11 hardware discovery. A candidate is never runtime qualification.

Official requirements and STQ tier names:
https://github.com/jesdga95/basalt/blob/v0.11.0/README.md
https://github.com/jesdga95/basalt/blob/v0.11.0/docs/precision/qwen4-35b-a3b.md
"""
from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any

# Selection is by advertised card class, never by summing devices or free RAM.
# Published tier names establish availability, not measured local performance.
_PACKS = ((24, "4.000bpw-24GB"), (16, "3.000bpw-16GB"),
          (12, "2.750bpw-12GB"), (8, "2.500bpw-8GB"), (6, "2.000bpw-6GB-8GB"))


def _number(value: Any) -> float | None:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def basalt_hardware_candidate(hardware: Mapping[str, Any], *, requested_profile: str = "auto") -> dict[str, Any]:
    """Describe support and candidate pack without loading, installing or enabling anything."""
    result: dict[str, Any] = {
        "provider": "basalt", "version": "0.11.0", "compatible": False,
        "candidate": None, "physically_qualified": False, "auto_activate": False,
    }
    if str(requested_profile).lower() in {"cpu", "integrated"}:
        return {**result, "status": "profile_excluded", "reason": "explicit_cpu_or_integrated_profile"}
    os_name, arch = str(hardware.get("os", "")).lower(), str(hardware.get("arch", "")).lower()
    if os_name not in {"windows", "linux"} or arch not in {"amd64", "x86_64", "arm64", "aarch64"}:
        return {**result, "status": "unsupported", "reason": "unsupported_platform"}
    inventory = hardware.get("gpus", ())
    if not isinstance(inventory, (list, tuple)):
        return {**result, "status": "unsupported", "reason": "unknown_gpu_inventory"}
    devices = [gpu for gpu in inventory if isinstance(gpu, Mapping)
               and gpu.get("vendor") == "nvidia" and gpu.get("backend") == "cuda"]
    if len(devices) != 1:
        return {**result, "status": "unsupported", "reason": "multiple_nvidia_devices_require_explicit_plan" if devices else "no_nvidia_cuda_device"}
    gpu = devices[0]
    capability = _number(gpu.get("compute_cap"))
    driver = gpu.get("driver")
    branch = re.fullmatch(r"(\d{3,})(?:\.\d+)*", driver) if isinstance(driver, str) else None
    if branch is None or int(branch.group(1)) < 580:
        return {**result, "status": "unsupported", "reason": "driver_unknown_or_below_r580"}
    if arch in {"arm64", "aarch64"}:
        if capability != 12.1:
            return {**result, "status": "unsupported", "reason": "arm64_requires_sm121"}
        return {**result, "compatible": True, "status": "platform_candidate_only",
                "reason": "arm64_platform_specific_runtime_and_memory_proof_required",
                "requirements": ["GB10 platform or N1X on Windows with CUDA 13.4+", "native doctor and planner proof"]}
    if capability != 12.0 or gpu.get("integrated") is True:
        return {**result, "status": "unsupported", "reason": "x64_requires_discrete_sm120"}
    result.update(compatible=True, status="compatible", reason="native_doctor_and_planner_required")
    vram = _number(gpu.get("vram_mb"))
    ram = hardware.get("ram", {})
    total_ram = _number(ram.get("total_gb")) if isinstance(ram, Mapping) else None
    available_ram = _number(ram.get("available_gb")) if isinstance(ram, Mapping) else None
    free_vram = _number(gpu.get("vram_free_mb"))
    if vram is None or total_ram is None:
        return {**result, "reason": "unknown_total_memory"}
    # 256 MiB allowance accommodates reserved device reporting, not pooled VRAM.
    tier = next(((size, pack) for size, pack in _PACKS if vram >= size * 1024 - 256), None)
    if tier is None:
        return {**result, "reason": "below_published_6gb_pack_tier"}
    if total_ram < 24:
        return {**result, "reason": "below_conservative_host_memory_floor"}
    size, pack = tier
    candidate = {
        "model": "Qwen4-35B-A3B", "pack": f"Qwen4-35B-A3B-STQ-{pack}.basalt",
        "vram_tier_gib": size, "context_tokens": 32768 if size == 16 and total_ram >= 32 else 4096,
        "vram_reserve_mib": 2048, "host_physical_cap_mib": 10240,
        "host_free_floor_mib": 6144, "kv": "int8", "qualification": "unverified",
        "basis": "reference_16gb_32gb_32768_measurement" if size == 16 and total_ram >= 32 else "theoretical_published_pack_tier",
        "available_vram_after_reserve_mib": max(0, int(free_vram) - 2048) if free_vram is not None and free_vram <= vram else None,
        "host_budget_available_mib": min(10240, max(0, int(available_ram * 1024) - 6144)) if available_ram is not None and available_ram <= total_ram else None,
    }
    candidate["requires_fresh_admission"] = True
    reason = "native_doctor_and_planner_required"
    if candidate["available_vram_after_reserve_mib"] is None or candidate["host_budget_available_mib"] is None:
        reason = "free_memory_unknown"
    elif candidate["available_vram_after_reserve_mib"] < 4096 or candidate["host_budget_available_mib"] < 10240:
        reason = "insufficient_current_headroom_for_reference_budget"
    return {**result, "status": "candidate", "candidate": candidate, "reason": reason}