"""Pure, pending configuration projection for a qualified Nomic CPU stock pack.

Inputs must come from the trusted installation and native runtime owners.
Receipt hashes establish consistency, not authenticity or current residency.
This module never writes settings, starts a process, or activates a route.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PureWindowsPath
from typing import Any

from .nomic_candidate_measurements import nomic_cpu_capability_fingerprint
from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
from .nomic_retrieval_config import (
    declared_nomic_device, nomic_cpu_owner_config, nomic_cpu_retrieval_space_id,
    parse_nomic_cpu_runtime_receipt,
)
from .recipe_stock_installation import plan_qualified_stock_installation
from .selected_pack_installer import (
    compose_portable_stock_pack, serialize_managed_install_receipt, serialize_stage_receipt,
)
from . import selected_stock_packs as stock

_PROFILE = "nomic-notebook-cpu-batch8-t4"


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise ValueError("stock_activation_" + code)


def _sha(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _config_target(config_path: Path) -> Path:
    from .config import runtime_override_path

    _require(config_path.is_absolute() and config_path.is_file() and config_path.resolve() == config_path,
             "config_path_invalid")
    target = runtime_override_path(config_path)
    _require(not target.is_symlink() and (not target.exists() or target.is_file()), "override_path_invalid")
    return target


def preview_qualified_nomic_cpu_config(config_path: Path, **inputs: Any) -> dict[str, Any]:
    """Preview against the same effective config generation used by the writer."""
    from .config import load_config, runtime_override_revision
    from .file_locks import exclusive_file_update

    target = _config_target(config_path)
    with exclusive_file_update(target, reentrant=True):
        revision = runtime_override_revision(config_path)
        config = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
        return project_qualified_nomic_cpu_config(config=config, config_revision=revision, **inputs)


def apply_qualified_nomic_cpu_config(
    config_path: Path, *, expected_projection_sha256: str, settings_write_authorized: bool, **inputs: Any,
) -> dict[str, Any]:
    """Persist desired settings only. The runtime remains pending its normal reload."""
    from .config import (deep_merge, load_config, restore_runtime_override_bytes, runtime_override_revision,
                         runtime_override_snapshot, save_runtime_overrides)
    from .file_locks import exclusive_file_update
    from .process_utils import atomic_write_file

    _require(settings_write_authorized is True and _sha(expected_projection_sha256), "write_authorization_required")
    target = _config_target(config_path)
    with exclusive_file_update(target, reentrant=True):
        overrides, revision = runtime_override_snapshot(config_path)
        prior = target.read_bytes() if target.exists() else b""
        _require(hashlib.sha256(prior).hexdigest() == revision, "override_changed")
        config = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
        projection = project_qualified_nomic_cpu_config(config=config, config_revision=revision, **inputs)
        _require(projection["projection_sha256"] == expected_projection_sha256, "projection_changed")
        base = load_config(config_path, probe_hardware=False, include_capability_evidence=False,
                           include_runtime_overrides=False)
        base_models = base.get("models", {})
        _require(isinstance(base_models, dict) and not any(
            key in base_models for key in projection["remove_model_keys"]), "base_keys_cannot_be_removed")
        desired = deep_merge(overrides, projection["desired_sections"])
        desired.setdefault("local_ai_hub", {"config_schema_version": 1})
        for key in projection["remove_model_keys"]:
            desired["models"].pop(key, None)
        backup = target.with_name(target.name + ".rollback-" + revision + ".bak")
        _require(not backup.is_symlink(), "backup_path_invalid")
        if backup.exists():
            _require(backup.is_file() and backup.read_bytes() == prior, "backup_collision")
        else:
            atomic_write_file(backup, prior)
        save_runtime_overrides(config_path, desired, expected_revision=revision, replace=True)
        written = runtime_override_revision(config_path)
        try:
            effective = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
            nomic_cpu_owner_config(effective)
            _require(all(effective["models"].get(k) == v for k, v in projection["desired_sections"]["models"].items())
                     and all(k not in effective["models"] for k in projection["remove_model_keys"]),
                     "effective_config_mismatch")
        except Exception:
            restore_runtime_override_bytes(config_path, prior, expected_revision=written)
            raise
        receipt = {"schema": "hub-nomic-cpu-settings-receipt/1", "status": "pending_activation",
                   "config_path_sha256": _digest(str(config_path)), "previous_revision": revision,
                   "written_revision": written, "projection_sha256": expected_projection_sha256,
                   "runtime_active": False}
        receipt["receipt_sha256"] = _digest(receipt)
        return receipt


def rollback_qualified_nomic_cpu_config(
    config_path: Path, receipt: dict[str, Any], *, expected_receipt_sha256: str, rollback_authorized: bool,
) -> str:
    """Restore the exact prior override only while our written revision still owns it."""
    from .config import restore_runtime_override_bytes
    from .file_locks import exclusive_file_update

    _require(rollback_authorized is True and _sha(expected_receipt_sha256), "rollback_authorization_required")
    keys = {"schema", "status", "config_path_sha256", "previous_revision", "written_revision",
            "projection_sha256", "runtime_active", "receipt_sha256"}
    _require(type(receipt) is dict and set(receipt) == keys
             and receipt["schema"] == "hub-nomic-cpu-settings-receipt/1"
             and receipt["status"] == "pending_activation" and receipt["runtime_active"] is False
             and receipt["receipt_sha256"] == expected_receipt_sha256
             and _digest({k: v for k, v in receipt.items() if k != "receipt_sha256"}) == expected_receipt_sha256
             and receipt["config_path_sha256"] == _digest(str(config_path))
             and _sha(receipt["previous_revision"]) and _sha(receipt["written_revision"]), "rollback_receipt_invalid")
    target = _config_target(config_path)
    backup = target.with_name(target.name + ".rollback-" + receipt["previous_revision"] + ".bak")
    with exclusive_file_update(target, reentrant=True):
        _require(not backup.is_symlink() and backup.is_file(), "backup_path_invalid")
        prior = backup.read_bytes()
        _require(hashlib.sha256(prior).hexdigest() == receipt["previous_revision"], "backup_digest_mismatch")
        restore_runtime_override_bytes(config_path, prior, expected_revision=receipt["written_revision"])
    return receipt["previous_revision"]


def project_qualified_nomic_cpu_config(
    *, config: dict[str, Any], config_revision: str, state_dir: Path,
    hardware: dict[str, Any], hardware_ceiling: dict[str, Any],
    actual_capabilities: list[dict[str, Any]], trusted_public_keys: tuple[str, ...],
    expected_plan_sha256: str, stage_receipt: Any, install_receipt: Any,
    cpu_runtime_receipt: dict[str, Any], cpu_capabilities: dict[str, Any],
    expected_host_fingerprint: str, expected_runtime_manifest_sha256: str, url: str,
) -> dict[str, Any]:
    """Return a revision-bound desired patch. Caller owns any later approval/write.

    The expected host and raw manifest digest must be obtained independently
    from the native owner. The portable roster digest is a different identity.
    """
    _require(_sha(config_revision) and _sha(expected_plan_sha256)
             and _sha(expected_host_fingerprint) and _sha(expected_runtime_manifest_sha256),
             "binding_invalid")
    _require(type(config) is dict and declared_nomic_device(config) != "cuda:0",
             "device_conflict")
    plan = plan_qualified_stock_installation(
        state_dir, "embedding", hardware=hardware, hardware_ceiling=hardware_ceiling,
        actual_capabilities=actual_capabilities, trusted_public_keys=trusted_public_keys,
    )
    _require(plan["plan_sha256"] == expected_plan_sha256 and plan["profile_id"] == _PROFILE,
             "plan_mismatch")
    # The dedicated Nomic runtime currently launches the pinned base profile.
    # A signed variant must never silently project to that different configuration.
    base_recipe = stock._profile(_PROFILE)["route_settings"]
    _require(plan.get("recipe", base_recipe) == base_recipe, "recipe_variant_unsupported")
    pack = compose_portable_stock_pack(_PROFILE)
    _require(plan["manifest_sha256"] == pack.manifest_sha256, "manifest_mismatch")
    cap = plan["actual_capability"]
    _require(cap["platform"] == "windows" and cap["architecture"] == "x86_64"
             and cap["backend"] == "cpu", "capability_mismatch")
    _, stage_sha = serialize_stage_receipt(stage_receipt)
    _, install_sha = serialize_managed_install_receipt(install_receipt)
    _require(stage_receipt.profile_id == install_receipt.profile_id == _PROFILE
             and stage_receipt.manifest_sha256 == install_receipt.manifest_sha256 == pack.manifest_sha256
             and stage_receipt.capability_id == pack.capability_id
             and install_receipt.stage_receipt_sha256 == stage_sha
             and set(install_receipt.registry_refs) == {"model_id", "runtime_id", "recipe_id"}
             and all(type(v) is str and bool(v) for v in install_receipt.registry_refs.values())
             and install_receipt.smoke_record.get("status") == "passed", "installation_mismatch")
    expected = {(m.kind, m.name): (m.size_bytes, m.sha256) for m in pack.members}
    observed = {}
    model_dir = None
    runtime_dir = None
    for member in stage_receipt.members:
        dest = PureWindowsPath(member.destination)
        key = (member.kind, dest.name)
        _require(dest.is_absolute() and key not in observed, "stage_path_invalid")
        observed[key] = (member.size_bytes, member.sha256)
        if member.kind == "model":
            _require(model_dir in (None, dest.parent), "model_directory_mismatch")
            model_dir = dest.parent
        elif member.kind == "runtime":
            _require(runtime_dir in (None, dest.parent), "runtime_directory_mismatch")
            runtime_dir = dest.parent
    _require(observed == expected and model_dir is not None and runtime_dir is not None
             and model_dir.is_relative_to(PureWindowsPath("C:/AI/models"))
             and ("model", NOMIC_Q5_FILENAME) in observed
             and observed[("model", NOMIC_Q5_FILENAME)][1] == NOMIC_Q5_SHA256,
             "stage_roster_mismatch")
    runtime = parse_nomic_cpu_runtime_receipt(
        cpu_runtime_receipt, expected_host_fingerprint=expected_host_fingerprint,
    )
    profile = stock._profile(_PROFILE)
    _require(runtime.runtime_manifest_sha256 == expected_runtime_manifest_sha256
             and runtime.engine_sha256 == profile["runtime"]["executable_sha256"]
             and profile["runtime"]["revision"].startswith(runtime.build)
             and all(("runtime", name) in observed and observed[("runtime", name)][1] == sha
                     for name, sha in runtime.loaded_modules), "runtime_mismatch")
    capability_sha = nomic_cpu_capability_fingerprint(cpu_capabilities,
                                                      host_fingerprint=expected_host_fingerprint)
    _require(capability_sha == runtime.cpu_capabilities_sha256, "cpu_capabilities_mismatch")

    # Validate the same projection used by the dedicated native owner.
    preview = dict(config)
    _require(type(config.get("models", {})) is dict, "models_invalid")
    models = dict(config.get("models", {}))
    remove_keys = [key for key in ("embedding_sha256", "embedding_revision") if key in models]
    for key in ("embedding_sha256", "embedding_revision"):
        models.pop(key, None)
    desired_models = dict(embedding=NOMIC_V2_MOE_MODEL, embedding_backend="llama_cpp",
                          embedding_device="cpu", embedding_url=url, embedding_digest=NOMIC_Q5_SHA256,
                          embedding_dimension=256, embedding_normalized=True,
                          embedding_input_protocol=nomic_input_protocol_id(256), allow_hf_downloads=False)
    models.update(desired_models)
    section = {"enabled": True, "model_dir": str(model_dir), "url": url,
               "runtime_fingerprint": runtime.runtime_fingerprint,
               "cpu_capabilities_sha256": capability_sha, "host_fingerprint": expected_host_fingerprint}
    preview.update(models=models, nomic_cpu_retrieval=section)
    nomic_cpu_owner_config(preview)
    space = nomic_cpu_retrieval_space_id(preview)
    sections = {"models": desired_models, "nomic_cpu_retrieval": section}
    binding = {"config_revision": config_revision, "config_sha256": _digest(config),
               "plan_sha256": expected_plan_sha256, "install_sha256": install_sha,
               "runtime_receipt_id": runtime.receipt_id, "runtime_fingerprint": runtime.runtime_fingerprint,
               "host_fingerprint": expected_host_fingerprint, "cpu_capabilities_sha256": capability_sha,
               "patch_sha256": _digest({"sections": sections, "remove_model_keys": remove_keys})}
    return {"schema": "hub-nomic-cpu-config-projection/1", "status": "pending_activation",
            "activation_authorized": False, "runtime_active": False,
            "expected_config_revision": config_revision, "binding": binding,
            "projection_sha256": _digest(binding), "retrieval_space_id": space,
            "desired_sections": sections, "remove_model_keys": remove_keys}
