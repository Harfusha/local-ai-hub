"""Preview and explicitly persist a verified CPU preprocessing route.

Writing settings leaves runtime activation pending the normal worker reload.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .recipe_preprocessing_install_evidence import preprocessing_install_binding
from .recipe_stock_installation import plan_local_qualified_stock_installation
from .selected_pack_installer import stock


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def preview_preprocessing_activation(config_path: Path, state: Path, *, expected_plan_sha256: str,
                                     install_receipt_sha256: str, memory_limit_mib: int,
                                     trusted_public_keys: tuple[str, ...] = (), selection_policy: dict | None = None,
                                     device: str = "cpu") -> dict:
    from .config import load_config, runtime_override_revision
    from .state_paths import configured_state_dir

    if not config_path.is_absolute() or not config_path.is_file() or config_path.resolve() != config_path:
        raise ValueError("qualified_preprocessing_config_path_invalid")
    revision = runtime_override_revision(config_path)
    config = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
    if configured_state_dir(config, create=False) != state:
        raise ValueError("qualified_preprocessing_state_mismatch")
    local = plan_local_qualified_stock_installation(state, "preprocessing", trusted_public_keys=trusted_public_keys,
        **({"selection_policy": selection_policy} if selection_policy is not None else {}))
    plan, hardware = local["plan"], local["hardware_evidence"]
    ram = hardware["static_capabilities"]["installed_physical_ram_bytes"]
    from .recipe_cuda_preprocessing_owner import _PROFILES
    if device not in ("cpu", "cuda"):
        raise ValueError("qualified_preprocessing_device_invalid")
    if (not (plan["profile_id"] in _PROFILES if device == "cuda" else plan["profile_id"] == "gemma-cpu-short-4k")
            or plan["plan_sha256"] != expected_plan_sha256
            or type(memory_limit_mib) is not int
            or not 512 <= memory_limit_mib <= ram // (1024 * 1024)
            or config.get("preprocessing", {}).get("model") != stock._profile(plan["profile_id"])["model"]):
        raise ValueError("qualified_preprocessing_plan_or_model_mismatch")
    binding = preprocessing_install_binding(state, hardware=hardware, hardware_ceiling={"ram_mib": ram // (1024 * 1024)},
        actual_capabilities=[plan["actual_capability"]], expected_plan_sha256=expected_plan_sha256,
        install_receipt_sha256=install_receipt_sha256, trusted_public_keys=trusted_public_keys,
        selection_policy=selection_policy)
    if runtime_override_revision(config_path) != revision:
        raise ValueError("qualified_preprocessing_config_changed")
    if device == "cuda" and (type(binding.get("smoke_gpu_limit_mib")) is not int
                             or not isinstance(binding.get("cuda_device"), dict)):
        raise ValueError("qualified_preprocessing_cuda_smoke_required")
    if binding.get("smoke_memory_limit_mib") not in (None, memory_limit_mib):
        raise ValueError("qualified_preprocessing_smoke_memory_mismatch")
    marker = {"enabled": True, "plan_sha256": expected_plan_sha256,
              "install_receipt_sha256": install_receipt_sha256, "memory_limit_mib": memory_limit_mib,
              **({"selection_policy": {key: value for key, value in plan["selection_policy"].items()
                                      if value is not None}} if "selection_policy" in plan else {})}
    other = "qualified_" + ("cpu" if device == "cuda" else "cuda") + "_recipe"
    previous = config.get("preprocessing", {}).get(other)
    disable_other = {other: {**previous, "enabled": False}} if isinstance(previous, dict) and previous.get("enabled") is True else {}
    projection = {"schema": "hub-preprocessing-activation-projection/1", "status": "pending_activation",
                  "config_revision": revision, "qualified_version": binding["qualified_version"],
                  "recipe_sha256": binding["recipe_sha256"], "desired_sections": {"preprocessing": {
                      **disable_other, "qualified_" + device + "_recipe": marker}}, "runtime_active": False, "activation_authorized": False}
    return {**projection, "projection_sha256": _digest(projection)}


def apply_preprocessing_activation(config_path: Path, state: Path, *, expected_projection_sha256: str,
                                   settings_write_authorized: bool, authority_current=None, **inputs: Any) -> dict:
    """Write only the reviewed override. Normal runtime admission still applies."""
    from .config import (deep_merge, load_config, restore_runtime_override_bytes, runtime_override_path,
                         runtime_override_revision, runtime_override_snapshot, save_runtime_overrides)
    from .file_locks import exclusive_file_update
    from .process_utils import atomic_write_file

    if settings_write_authorized is not True or (authority_current is not None and not callable(authority_current)):
        raise ValueError("qualified_preprocessing_write_authorization_required")
    target = runtime_override_path(config_path)
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("qualified_preprocessing_override_invalid")
    with exclusive_file_update(target, reentrant=True):
        overrides, revision = runtime_override_snapshot(config_path)
        projection = preview_preprocessing_activation(config_path, state, **inputs)
        if projection["projection_sha256"] != expected_projection_sha256 or projection["config_revision"] != revision:
            raise ValueError("qualified_preprocessing_projection_changed")
        prior = target.read_bytes() if target.exists() else b""
        if hashlib.sha256(prior).hexdigest() != revision:
            raise ValueError("qualified_preprocessing_config_changed")
        backup = target.with_name(target.name + ".rollback-" + revision + ".bak")
        if backup.is_symlink() or (backup.exists() and backup.read_bytes() != prior):
            raise ValueError("qualified_preprocessing_backup_collision")
        if not backup.exists():
            atomic_write_file(backup, prior)
        desired = deep_merge({"local_ai_hub": {"config_schema_version": 1}}, overrides)
        desired = deep_merge(desired, projection["desired_sections"])
        # Replace each reviewed marker as a unit so old selection policies cannot leak into a new route.
        for key, value in projection["desired_sections"]["preprocessing"].items():
            desired["preprocessing"][key] = value
        if authority_current is not None and authority_current() is not True:
            raise ValueError("qualified_preprocessing_authority_lost")
        save_runtime_overrides(config_path, desired, expected_revision=revision, replace=True)
        written = runtime_override_revision(config_path)
        try:
            effective = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
            desired_marker = projection["desired_sections"]["preprocessing"]
            if any(effective["preprocessing"].get(key) != value for key, value in desired_marker.items()):
                raise ValueError("qualified_preprocessing_effective_config_mismatch")
        except Exception:
            restore_runtime_override_bytes(config_path, prior, expected_revision=written)
            raise
    receipt = {"schema": "hub-preprocessing-settings-receipt/1", "status": "pending_activation",
               "config_path_sha256": _digest(str(config_path)),
               "projection_sha256": expected_projection_sha256, "previous_revision": revision,
               "written_revision": written, "runtime_active": False}
    return {**receipt, "receipt_sha256": _digest(receipt)}


def rollback_preprocessing_activation(config_path: Path, receipt: dict, *, settings_write_authorized: bool) -> dict:
    """Restore the exact prior override only while the written revision is current."""
    from .config import restore_runtime_override_bytes, runtime_override_path, runtime_override_revision
    from .file_locks import exclusive_file_update

    if settings_write_authorized is not True or not isinstance(receipt, dict):
        raise ValueError("qualified_preprocessing_write_authorization_required")
    body = {key: value for key, value in receipt.items() if key != "receipt_sha256"}
    if (set(body) != {"schema", "status", "config_path_sha256", "projection_sha256", "previous_revision", "written_revision", "runtime_active"}
            or body["schema"] != "hub-preprocessing-settings-receipt/1" or body["status"] != "pending_activation"
            or body["runtime_active"] is not False or receipt.get("receipt_sha256") != _digest(body)
            or any(type(body[key]) is not str or len(body[key]) != 64
                   or any(c not in "0123456789abcdef" for c in body[key])
                   for key in ("projection_sha256", "previous_revision", "written_revision"))):
        raise ValueError("qualified_preprocessing_receipt_invalid")
    if not config_path.is_absolute() or not config_path.is_file() or config_path.resolve() != config_path:
        raise ValueError("qualified_preprocessing_config_path_invalid")
    if body["config_path_sha256"] != _digest(str(config_path)):
        raise ValueError("qualified_preprocessing_receipt_config_mismatch")
    target = runtime_override_path(config_path)
    backup = target.with_name(target.name + ".rollback-" + body["previous_revision"] + ".bak")
    with exclusive_file_update(target, reentrant=True):
        if (target.is_symlink() or backup.is_symlink() or not backup.is_file()
                or runtime_override_revision(config_path) != body["written_revision"]):
            raise ValueError("qualified_preprocessing_rollback_changed")
        prior = backup.read_bytes()
        if hashlib.sha256(prior).hexdigest() != body["previous_revision"]:
            raise ValueError("qualified_preprocessing_backup_invalid")
        restore_runtime_override_bytes(config_path, prior, expected_revision=body["written_revision"])
    return {"status": "settings_restored", "runtime_active": False,
            "config_revision": runtime_override_revision(config_path)}
