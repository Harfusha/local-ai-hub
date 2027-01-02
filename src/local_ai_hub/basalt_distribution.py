"""Pinned Basalt distribution candidates; no downloads, runtime starts or activation.

The archive digest and HF LFS digest are from the upstream v0.11.0 release
metadata and the exact fixed community STQ pack revision, respectively. Their
local identities were verified on the reference Windows RTX 5070 Ti host. A
registry entry does not qualify another machine or a different model role.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .basalt_hardware import basalt_hardware_candidate


WINDOWS_X64_V011 = {
    "version": "0.11.0",
    "archive": "basalt-v0.11.0-windows-x64.zip",
    "url": "https://github.com/jesdga95/basalt/releases/download/v0.11.0/basalt-v0.11.0-windows-x64.zip",
    "size_bytes": 106_434_979,
    "sha256": "9858b53058cb57808cb44b49049cc90360767dee3efe430eceeefa06fdb1db65",
    "engine_filename": "bin/basalt.exe",
    "engine_sha256": "f9607dbf2e8f905bdaba8405bfe109c1b00009e17519738dc77a17f850c22fb6",
    "python_versions": ["3.12", "3.13", "3.14"],
    "environment": "private_uv_frozen_lock",
    "external_runtime_requirements": ["NVIDIA R580+ driver", "CUDA 13 cuBLAS and cuBLASLt DLLs"],
}

STQ3_REFERENCE = {
    "logical_model": "basalt:qwen4-35b-a3b-stq3",
    "repository": "florian862-art/Qwen4-35B-A3B-STQ-Basalt",
    "revision": "91bb6f10b43a20f6213676041b0e9dcf84c738d4",
    "filename": "Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt",
    "size_bytes": 28_511_192_485,
    "sha256": "14b16ffb561d76d23ea2adb5700294f5392e88f6ac3ac967667fb97207a6457b",
    "license": "apache-2.0",
    "pack_version": 2,
}


def reference_long_context_limit(settings: Mapping[str, Any], proof: Mapping[str, Any]) -> int | None:
    """The tested STQ3 native settings, independent from aliases and file paths."""
    context = settings.get("context_tokens")
    ram = settings.get("ram_cap_bytes", 10_000_000_000)
    vram = settings.get("vram_cap_bytes", 13 * 1024**3)
    host_reserve = settings.get("ram_reserve_mib", 6144)
    gpu_reserve = settings.get("vram_reserve_mib", 2048)
    if (type(context) is not int or context not in (131072, 262144)
            or type(settings.get("prefill_chunk_tokens")) is not int or settings.get("prefill_chunk_tokens") != 4096
            or settings.get("native_profile", "stable") != "stable"
            or settings.get("kv") != "nvfp4" or settings.get("spec", 8) != 8
            or settings.get("resident_budget_gib") != 3 or settings.get("allow_images") is True
            or settings.get("gpu_index", 0) != 0
            or type(ram) is not int or not 0 < ram <= 10_000_000_000
            or type(vram) is not int or not 0 < vram <= 16_000_000_000
            or type(host_reserve) is not int or host_reserve < 6144
            or type(gpu_reserve) is not int or gpu_reserve < 2560
            or proof.get("runtime_version") != WINDOWS_X64_V011["version"]
            or proof.get("pack", {}).get("sha256") != STQ3_REFERENCE["sha256"]
            or proof.get("engine", {}).get("sha256") != WINDOWS_X64_V011["engine_sha256"]):
        return None
    return context


def configured_long_context_reference_limit(route: Mapping[str, Any]) -> int | None:
    """Installer metadata only: use a preexisting stat-bound artifact receipt."""
    from pathlib import Path
    from .basalt_identity import read_basalt_execution_proof, valid_basalt_file_receipt
    try:
        path = Path(route["identity_proof"])
        if not path.is_absolute():
            return None
        proof = read_basalt_execution_proof(path)
        if (proof is None
                or not valid_basalt_file_receipt(Path(route["pack"]), proof.get("pack"))
                or not valid_basalt_file_receipt(Path(route["executable"]), proof.get("engine"))):
            return None
        return reference_long_context_limit(route, proof)
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return None


def registered_basalt_install_candidate(hardware: Mapping[str, Any], *, requested_profile: str = "auto") -> dict[str, Any]:
    """Return the pinned STQ3 review candidate when its measured envelope fits.

    Profile names do not cap discovery of this already-approved artifact. Reuse
    it on larger cards when the exact Windows x64, SM120, R580 route and the
    reference memory headroom are present. This is review metadata only; a later
    opted-in installer must verify files and obtain fresh native scheduler admission.
    """
    from copy import deepcopy
    if not isinstance(hardware, Mapping):
        return {}
    capability = basalt_hardware_candidate(hardware, requested_profile=requested_profile)
    candidate = capability.get("candidate")
    ram = hardware.get("ram", {})
    total_ram = ram.get("total_gb") if isinstance(ram, Mapping) else None
    if (capability.get("status") != "candidate" or not isinstance(candidate, dict)
            or candidate.get("vram_tier_gib", 0) < 16
            or type(total_ram) not in (int, float) or total_ram < 32
            or type(candidate.get("available_vram_after_reserve_mib")) is not int
            or candidate["available_vram_after_reserve_mib"] < 12952
            or type(candidate.get("host_budget_available_mib")) is not int
            or candidate["host_budget_available_mib"] < 9536):
        return {}
    runtime = deepcopy(WINDOWS_X64_V011)
    pack = deepcopy(STQ3_REFERENCE)
    pack["url"] = f"https://huggingface.co/{pack['repository']}/resolve/{pack['revision']}/{pack['filename']}?download=true"
    return {"status": "registered_candidate", "provisioned": False, "physically_qualified": False,
            "auto_activate": False, "requires_native_doctor": True, "requires_fresh_admission": True,
            "identity_receipt_schema": "basalt-execution-proof/1", "runtime": runtime, "pack": pack,
            "reference_settings": {"context_tokens": 32768, "kv": "int8", "spec": 8,
                   "resident_budget_gib": 4, "ram_cap_bytes": 10_000_000_000,
                   "vram_cap_bytes": 16_000_000_000, "physical_ram_reserve_mib": 512,
                   "commit_reserve_mib": 6144, "ram_reserve_mib": 512, "vram_reserve_mib": 2048},
            "current_headroom_reason": capability.get("reason"),
            "next_step": "verify_local_artifacts_and_native_scheduler_acceptance"}


def review_basalt_provisioning(candidate: Any, *, requested: bool = False) -> dict[str, Any]:
    """One-shot installer review only; never persists a choice or starts provisioning."""
    if type(requested) is not bool:
        raise ValueError("Invalid Basalt provisioning choice")
    if not isinstance(candidate, dict) or candidate.get("status") != "registered_candidate":
        if requested:
            raise ValueError("Basalt provisioning requires an exact compatible fresh native candidate and model provisioning opt-in. Refresh the model review.")
        return {}
    pack, runtime = candidate["pack"], candidate["runtime"]
    return {"runtime_admitted": None, "provisioning_state": "candidate_not_provisioned",
            "provisioning_requested": requested, "provisioning_available": False,
            "pack_revision": pack["revision"], "pack_sha256": pack["sha256"],
            "runtime_version": runtime["version"], "runtime_archive_bytes": runtime["size_bytes"],
            "minimum_download_bytes": pack["size_bytes"] + runtime["size_bytes"],
            "environment_size_bytes": None, "environment": runtime["environment"],
            "native_fallback_retained": True}
