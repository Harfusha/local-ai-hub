"""Verify an installed preprocessing recipe before projecting a runtime route.

This is a read-only boundary. It cannot start a server or change settings.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .recipe_installed_pack_evidence import verify_recipe_pack
from .recipe_preprocessing_publication import qualified_preprocessing_candidates
from .recipe_stock_installation import _read_evidence, plan_qualified_stock_installation
from .selected_pack_installer import (
    ManagedInstallReceipt, PortablePackError, compose_portable_stock_pack,
    parse_stage_receipt, selected_stock_recipe_candidates, serialize_managed_install_receipt,
)


def preprocessing_install_binding(
    state: Path, *, hardware: dict, hardware_ceiling: dict, actual_capabilities: list,
    expected_plan_sha256: str, install_receipt_sha256: str, trusted_public_keys: tuple[str, ...] = (),
    selection_policy: dict | None = None,
) -> dict[str, Any]:
    """Recheck signed identity, local installation, smoke settings and all files.

    The returned binding describes a pending route only. Runtime ownership and
    current admission must be verified by the activation owner separately.
    """
    def require(condition: bool) -> None:
        if not condition:
            raise PortablePackError("preprocessing_install_binding_mismatch")

    plan = plan_qualified_stock_installation(
        state, "preprocessing", hardware=hardware, hardware_ceiling=hardware_ceiling,
        actual_capabilities=actual_capabilities, trusted_public_keys=trusted_public_keys,
        selection_policy=selection_policy,
    )
    require(plan["plan_sha256"] == expected_plan_sha256)
    raw = _read_evidence(state, "install", install_receipt_sha256)
    recipe_sha = hashlib.sha256(json.dumps(plan["recipe"], sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    smoke_memory_limit = None
    cuda_device, smoke_gpu_limit = None, None
    try:
        decoded = json.loads(raw)
        if isinstance(decoded, dict) and "body" in decoded:
            from .recipe_preprocessing_smoke import verify_preprocessing_smoke
            proof = verify_preprocessing_smoke(state, raw, plan=plan, hardware=hardware)
            stage_sha = proof["stage_receipt_sha256"]
            profile_id, manifest_sha = proof["profile_id"], proof["manifest_sha256"]
            smoke_memory_limit = proof["memory_limit_mib"]
            cuda_device, smoke_gpu_limit = proof.get("cuda_device"), proof.get("gpu_limit_mib")
        else:
            receipt = ManagedInstallReceipt(**decoded)
            canonical, digest = serialize_managed_install_receipt(receipt)
            require(raw == canonical and digest == install_receipt_sha256
                    and receipt.profile_id == plan["profile_id"]
                    and receipt.manifest_sha256 == plan["manifest_sha256"]
                    and receipt.smoke_record.get("status") == "passed"
                    and receipt.smoke_record.get("qualified_version") == plan["qualified_version"]
                    and receipt.smoke_record.get("recipe_sha256") == recipe_sha)
            stage_sha, profile_id, manifest_sha = (receipt.stage_receipt_sha256, receipt.profile_id,
                                                   receipt.manifest_sha256)
    except (ValueError, TypeError, KeyError) as exc:
        raise PortablePackError("preprocessing_install_binding_mismatch") from exc
    from .recipe_cuda_preprocessing_owner import _PROFILES
    if plan["profile_id"] in _PROFILES and (cuda_device is None or smoke_gpu_limit is None):
        raise PortablePackError("preprocessing_cuda_smoke_evidence_required")
    stage_raw = _read_evidence(state, "stage", stage_sha)
    stage = parse_stage_receipt(stage_raw, expected_sha256=stage_sha)
    require(stage.profile_id == profile_id and stage.manifest_sha256 == manifest_sha)
    roots = {kind: {Path(m.destination).parent for m in stage.members if m.kind == kind}
             for kind in ("model", "runtime")}
    require(all(len(paths) == 1 for paths in roots.values()))
    model_root, runtime_root = next(iter(roots["model"])), next(iter(roots["runtime"]))
    base = next((c for c in selected_stock_recipe_candidates("preprocessing")
                 if c["id"] == plan["profile_id"]), None)
    require(base is not None)
    candidate = qualified_preprocessing_candidates(state, [base], hardware,
        trusted_public_keys=trusted_public_keys, preferred_version=plan["qualified_version"])[0]
    require(candidate["recipe"] == plan["recipe"])
    pack = compose_portable_stock_pack(plan["profile_id"])
    verified = verify_recipe_pack(candidate, stage_raw, receipt_sha256=stage_sha,
        manifest_bytes=pack.manifest_bytes, model_root=str(model_root), runtime_root=str(runtime_root))
    return {"schema": "hub-preprocessing-install-binding/1", "status": "pending_runtime_verification",
            "plan_sha256": expected_plan_sha256, "install_receipt_sha256": install_receipt_sha256,
            "qualified_version": plan["qualified_version"], "recipe_sha256": recipe_sha,
            "stage_receipt_sha256": stage_sha,
            "profile_id": plan["profile_id"], "recipe": candidate["recipe"],
            "model_identity": verified["model_identity"], "runtime_identity": verified["runtime_identity"],
            "model_root": str(model_root), "runtime_root": str(runtime_root),
            "smoke_memory_limit_mib": smoke_memory_limit, "cuda_device": cuda_device,
            "smoke_gpu_limit_mib": smoke_gpu_limit,
            "activation_authorized": False, "runtime_active": False}
