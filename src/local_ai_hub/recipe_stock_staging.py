"""Explicit local staging of a signed stock recipe, without activation or execution."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .managed_artifact_store import ManagedArtifactStore
from .recipe_nomic_publication import ensure_qualified_recipe_local
from .recipe_stock_installation import _record_evidence, plan_local_qualified_stock_installation
from .selected_pack_installer import (
    PortablePackError, compose_portable_stock_pack, install_managed_stock_pack_from_store,
    serialize_stage_receipt,
)


class QualifiedStageReceiptUnconfirmed(PortablePackError):
    """Files may be staged. Retain the receipt rather than retrying the operation."""

    def __init__(self, receipt: Any):
        super().__init__("qualified_stage_receipt_unconfirmed_do_not_retry")
        self.receipt = receipt


def stage_local_qualified_stock_recipe(
    state: Path, role: str, *, expected_plan_sha256: str, artifact_store_root: Path,
    model_root: Path, runtime_root: Path, staging_authorized: bool,
    downloads_authorized: bool = False, artifact_paths: dict[str, str] | None = None,
    trusted_public_keys: tuple[str, ...] = (), selection_policy: dict | None = None,
) -> dict:
    """Stage verified bytes only. No smoke, process launch, registry or settings write."""
    if staging_authorized is not True or type(downloads_authorized) is not bool:
        raise PortablePackError("qualified_staging_authorization_required")
    import re

    if (type(role) is not str or role not in {"embedding", "preprocessing", "vision"}
            or type(expected_plan_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", expected_plan_sha256) is None):
        raise PortablePackError("qualified_staging_request_invalid")
    if artifact_paths is not None and (not isinstance(artifact_paths, dict) or any(
            type(key) is not str or type(value) is not str or not Path(value).is_absolute()
            for key, value in artifact_paths.items())):
        raise PortablePackError("qualified_staging_sources_invalid")
    for path in (state, artifact_store_root, model_root, runtime_root):
        if not isinstance(path, Path) or not path.is_absolute() or path.resolve() != path:
            raise PortablePackError("qualified_staging_path_invalid")
    local = plan_local_qualified_stock_installation(
        state, role, trusted_public_keys=trusted_public_keys,
        **({"selection_policy": selection_policy} if selection_policy is not None else {}),
    )
    plan, hardware = local["plan"], local["hardware_evidence"]
    if (plan.get("install_eligibility_status") != "eligible"
            or plan.get("runtime_qualification_status") != "not_established"
            or plan.get("runtime_ready") is not False):
        raise PortablePackError("qualified_install_runtime_status_invalid")
    if plan["plan_sha256"] != expected_plan_sha256:
        raise PortablePackError("qualified_install_plan_changed")
    pack = compose_portable_stock_pack(plan["profile_id"])
    if pack.manifest_sha256 != plan["manifest_sha256"]:
        raise PortablePackError("qualified_install_plan_changed")
    ensure_qualified_recipe_local(state, plan["qualified_version"], trusted_public_keys=trusted_public_keys)
    stage = install_managed_stock_pack_from_store(
        pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
        actual_capability=plan["actual_capability"], artifact_store=ManagedArtifactStore(artifact_store_root),
        artifact_paths=artifact_paths, model_root=str(model_root), runtime_root=str(runtime_root),
        prior_active_revision=None, owner_idle=lambda: True, register=None, unregister=None,
        activate=None, restore_active=None, stage_only=True, staging_authorized=True,
        downloads_authorized=downloads_authorized, qualification_state_dir=state,
        qualified_version=plan["qualified_version"], trusted_public_keys=trusted_public_keys,
        qualification_hardware={**hardware, "available_resources": dict(local["hardware_ceiling"])},
    )
    raw, digest = serialize_stage_receipt(stage)
    try:
        _record_evidence(state, "stage", raw, digest)
    except (OSError, ValueError, TypeError) as exc:
        raise QualifiedStageReceiptUnconfirmed(stage) from exc
    return {"status": "staged_pending_smoke", "stage_receipt_sha256": digest,
            "plan_sha256": plan["plan_sha256"], "qualified_version": plan["qualified_version"],
            "install_eligibility_status": plan["install_eligibility_status"],
            "runtime_qualification_status": plan["runtime_qualification_status"],
            "runtime_ready": False,
            **({"selection_policy": plan["selection_policy"]} if "selection_policy" in plan else {}),
            "activation_authorized": False, "runtime_active": False, "smoke_performed": False}
