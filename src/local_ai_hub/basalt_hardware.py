"""Pure Basalt v0.11 hardware discovery. A candidate is never runtime qualification.

Official requirements and STQ tier names:
https://github.com/jesdga95/basalt/blob/v0.11.0/docs/platforms.md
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
_HOST_PHYSICAL_CAP_BYTES = 10_000_000_000
_HOST_PHYSICAL_CAP_MIB = _HOST_PHYSICAL_CAP_BYTES // (1024**2)


def _version(value: Any) -> tuple[int, ...] | None:
    if not isinstance(value, str) or len(value) > 40 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}", value):
        return None
    parts = tuple(int(part) for part in value.split("."))
    return parts + (0,) * (4 - len(parts))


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
    version = _version(driver)
    if version is None or version[0] < 580:
        return {**result, "status": "unsupported", "reason": "driver_unknown_or_below_r580"}
    arm64 = arch in {"arm64", "aarch64"}
    if os_name == "linux":
        if version < (580, 95, 5, 0):
            return {**result, "status": "unsupported", "reason": "linux_driver_below_580_95_05"}
        if version[0] == 615 and version < (615, 71, 9, 0):
            return {**result, "status": "unsupported", "reason": "linux_driver_615_reply_loop"}
    if os_name == "windows":
        windows = _version(hardware.get("os_version"))
        minimum = (10, 0, 22000 if arm64 else 18362, 0)
        if windows is None or windows < minimum:
            return {**result, "status": "unsupported", "reason": "windows_build_unknown_or_unsupported"}
        if arm64 and version < (616, 41, 0, 0):
            return {**result, "status": "unsupported", "reason": "windows_arm64_requires_r616_41"}
    if arm64:
        if capability != 12.1:
            return {**result, "status": "unsupported", "reason": "arm64_requires_sm121"}
        return {**result, "compatible": True, "status": "platform_candidate_only",
                "reason": "arm64_platform_specific_runtime_and_memory_proof_required",
                "requirements": ["Windows RTX Spark Arm64 release with CUDA 13.5 cuBLAS" if os_name == "windows"
                                 else "Linux DGX Spark Arm64 release, CUDA 13 cuBLAS and glibc >= 2.38/GLIBCXX_3.4.32",
                                 "native doctor and planner proof"]}
    if capability != 12.0 or gpu.get("integrated") is True:
        return {**result, "status": "unsupported", "reason": "x64_requires_discrete_sm120"}
    if os_name == "linux":
        return {**result, "compatible": True, "status": "platform_candidate_only",
                "reason": "linux_runtime_abi_and_physical_proof_required",
                "requirements": ["AVX2, glibc >= 2.38 and GLIBCXX_3.4.32 for release archive", "CUDA 13 cuBLAS and native doctor/planner proof"]}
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
        "vram_reserve_mib": 2048, "host_physical_cap_bytes": _HOST_PHYSICAL_CAP_BYTES,
        "host_physical_cap_mib": _HOST_PHYSICAL_CAP_MIB,
        "host_free_floor_mib": 6144, "kv": "int8", "qualification": "unverified",
        "basis": "reference_16gb_32gb_32768_measurement" if size == 16 and total_ram >= 32 else "theoretical_published_pack_tier",
        "available_vram_after_reserve_mib": max(0, int(free_vram) - 2048) if free_vram is not None and free_vram <= vram else None,
        "host_budget_available_mib": min(_HOST_PHYSICAL_CAP_MIB, max(0, int(available_ram * 1024) - 6144)) if available_ram is not None and available_ram <= total_ram else None,
    }
    candidate["requires_fresh_admission"] = True
    reason = "native_doctor_and_planner_required"
    if candidate["available_vram_after_reserve_mib"] is None or candidate["host_budget_available_mib"] is None:
        reason = "free_memory_unknown"
    elif candidate["available_vram_after_reserve_mib"] < 4096 or candidate["host_budget_available_mib"] < _HOST_PHYSICAL_CAP_MIB:
        reason = "insufficient_current_headroom_for_reference_budget"
    return {**result, "status": "candidate", "candidate": candidate, "reason": reason}