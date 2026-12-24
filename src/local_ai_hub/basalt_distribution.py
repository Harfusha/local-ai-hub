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


def registered_basalt_install_candidate(hardware: Mapping[str, Any], *, requested_profile: str = "auto") -> dict[str, Any]:
    """Return exact review metadata only for the measured registered pack class.

    Other compatible tiers are diagnostics, not automatically selected packs.
    A later opted-in installer must verify provisioned files with
    prepare_basalt_identity_receipt and real scheduler admission before using it.
    """
    from copy import deepcopy
    # The measured STQ3 reference is a High-class route. Hardware discovery
    # stays independent; a lower explicit capability ceiling cannot offer this pack.
    if str(requested_profile).lower() not in {"auto", "high", "max"}:
        return {}
    if not isinstance(hardware, Mapping):
        return {}
    capability = basalt_hardware_candidate(hardware, requested_profile=requested_profile)
    candidate = capability.get("candidate")
    if (capability.get("status") != "candidate" or not isinstance(candidate, dict)
            or candidate.get("pack") != STQ3_REFERENCE["filename"]
            or candidate.get("basis") != "reference_16gb_32gb_32768_measurement"):
        return {}
    runtime = deepcopy(WINDOWS_X64_V011)
    pack = deepcopy(STQ3_REFERENCE)
    pack["url"] = f"https://huggingface.co/{pack['repository']}/resolve/{pack['revision']}/{pack['filename']}?download=true"
    return {"status": "registered_candidate", "provisioned": False, "physically_qualified": False,
            "auto_activate": False, "requires_native_doctor": True, "requires_fresh_admission": True,
            "identity_receipt_schema": "basalt-execution-proof/1", "runtime": runtime, "pack": pack,
            "reference_settings": {"context_tokens": 32768, "kv": "int8", "spec": 8,
                   "resident_budget_gib": 4, "ram_cap_bytes": 10_000_000_000,
                   "vram_cap_bytes": 16_000_000_000, "ram_reserve_mib": 6144, "vram_reserve_mib": 2048},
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
