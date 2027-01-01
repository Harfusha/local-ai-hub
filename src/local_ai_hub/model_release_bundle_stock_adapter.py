"""Pure binding checks between an imported release bundle and stock staging.

This module does not import files, qualify a runtime, install a pack, or alter
configuration. It proves that an already parsed bundle preset names the exact
model members and route represented by an already qualified local stock plan.
The existing stock staging owner must still revalidate the plan and CAS bytes.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any

from .model_release_bundle import (
    BundleError,
    BundleMember,
    ModelReleaseBundle,
    managed_route_settings_digest,
    select_bundle_members,
)
from .selected_pack_installer import PortableStockPack


class BundleStockBindingError(ValueError):
    """The bundle does not bind to the exact local stock plan."""


@dataclass(frozen=True, slots=True)
class BundleStockBinding:
    bundle_manifest_sha256: str
    preset_id: str
    role: str
    profile_id: str
    stock_plan_sha256: str
    stock_manifest_sha256: str
    qualification_version: str
    members: tuple[BundleMember, ...]
    route_settings_sha256: str
    activation_allowed: bool = False
    staging_authorized: bool = False


def _fail(condition: bool, code: str) -> None:
    if not condition:
        raise BundleStockBindingError(code)


def _plan_digest(plan: Mapping[str, Any]) -> str:
    payload = {
        key: value for key, value in plan.items()
        if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
    }
    try:
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise BundleStockBindingError("stock_plan_invalid") from None
    return hashlib.sha256(raw).hexdigest()


def bind_bundle_preset_to_stock_plan(
    bundle: ModelReleaseBundle,
    *,
    preset_id: str,
    hardware_fingerprint: str,
    current_route: Mapping[str, Any],
    stock_plan: Mapping[str, Any],
    stock_pack: PortableStockPack,
) -> BundleStockBinding:
    """Return an inert handoff only when the exact preprocessing stock pack matches.

    `current_route` must come from the existing managed configuration owner.
    This function intentionally supports only the role whose meaning is shared
    by both current schemas (`preprocessing`). Other role mappings need an
    explicit repository-owned contract before they can use stock staging.
    """
    _fail(isinstance(bundle, ModelReleaseBundle), "bundle_type_invalid")
    _fail(isinstance(stock_plan, Mapping) and isinstance(stock_pack, PortableStockPack),
          "stock_plan_invalid")
    try:
        preset = next((item for item in bundle.presets if item.preset_id == preset_id), None)
        selection_fingerprint = hardware_fingerprint
        if preset is not None and preset.hardware_fingerprint != hardware_fingerprint:
            _fail(type(hardware_fingerprint) is str and len(hardware_fingerprint) == 64
                  and all(char in "0123456789abcdef" for char in hardware_fingerprint),
                  "bundle_hardware_mismatch")
            requirements = stock_plan.get("qualified_portable_requirements")
            hardware_evidence = stock_plan.get("portable_hardware_evidence")
            if (not isinstance(requirements, Mapping) or not isinstance(hardware_evidence, Mapping)
                    or stock_plan.get("target_hardware_fingerprint") != hardware_fingerprint):
                raise BundleStockBindingError("bundle_hardware_mismatch")
            from .recipe_discovery import _qualified_portable_failures
            if _qualified_portable_failures(
                {"qualified_portable_requirements": requirements}, hardware_evidence,
            ):
                raise BundleStockBindingError("bundle_hardware_mismatch")
            # The stock plan requalifies this exact model/runtime on target
            # capabilities. The bundle fingerprint records producer hardware.
            selection_fingerprint = preset.hardware_fingerprint
        preset, selected = select_bundle_members(
            bundle, preset_id=preset_id, hardware_fingerprint=selection_fingerprint,
        )
    except BundleError as exc:
        raise BundleStockBindingError(str(exc)) from None

    _fail(preset.role == "preprocessing" and stock_plan.get("role") == "preprocessing",
          "bundle_stock_role_mismatch")
    _fail(stock_plan.get("profile_id") == stock_pack.profile_id
          and stock_plan.get("manifest_sha256") == stock_pack.manifest_sha256,
          "stock_plan_pack_mismatch")
    _fail(type(stock_plan.get("plan_sha256")) is str
          and _plan_digest(stock_plan) == stock_plan.get("plan_sha256")
          and stock_plan.get("install_authorized") is False
          and stock_plan.get("activation_authorized") is False,
          "stock_plan_invalid")
    _fail(type(stock_plan.get("qualified_version")) is str
          and bool(stock_plan["qualified_version"]), "stock_plan_qualification_missing")

    _fail(hashlib.sha256(stock_pack.manifest_bytes).hexdigest() == stock_pack.manifest_sha256,
          "stock_manifest_digest_mismatch")
    try:
        manifest = json.loads(stock_pack.manifest_bytes)
    except (TypeError, ValueError, UnicodeDecodeError):
        raise BundleStockBindingError("stock_manifest_invalid") from None
    _fail(type(manifest) is dict and manifest.get("profile_id") == stock_pack.profile_id
          and manifest.get("role") == "preprocessing"
          and manifest.get("model") == preset.model,
          "bundle_stock_model_mismatch")
    pack_members = [
        {"kind": member.kind, "name": member.name, "size_bytes": member.size_bytes,
         "sha256": member.sha256}
        for member in stock_pack.members
    ]
    _fail(manifest.get("members") == pack_members
          and manifest.get("route_settings") == dict(stock_pack.route),
          "stock_manifest_pack_mismatch")
    _fail(manifest.get("runtime_revision") == preset.runtime_version,
          "bundle_stock_runtime_mismatch")

    selected_identity = {
        (member.filename, member.sha256, member.size_bytes) for member in selected
    }
    stock_models = {
        (member.name, member.sha256, member.size_bytes)
        for member in stock_pack.members if member.kind == "model"
    }
    _fail(bool(selected_identity) and selected_identity == stock_models,
          "bundle_stock_member_mismatch")

    try:
        route_digest = managed_route_settings_digest(current_route)
    except BundleError as exc:
        raise BundleStockBindingError(str(exc)) from None
    identity = dict(preset.identity)
    _fail(route_digest == preset.route_settings_sha256
          and current_route.get("model_filename") == preset.model_filename
          and current_route.get("model_sha256") == identity.get("model_digest")
          and type(current_route.get("context_length")) is int
          and current_route.get("context_length") == preset.max_context_tokens,
          "bundle_stock_route_mismatch")

    return BundleStockBinding(
        bundle_manifest_sha256=bundle.manifest_sha256,
        preset_id=preset.preset_id,
        role=preset.role,
        profile_id=stock_pack.profile_id,
        stock_plan_sha256=stock_plan["plan_sha256"],
        stock_manifest_sha256=stock_pack.manifest_sha256,
        qualification_version=stock_plan["qualified_version"],
        members=selected,
        route_settings_sha256=route_digest,
    )


def current_preprocessing_bundle_route(
    config: Mapping[str, Any], bundle: ModelReleaseBundle, preset_id: str,
) -> tuple[Any, Mapping[str, Any]]:
    """Resolve an exact preprocessing route from the current Hub config snapshot."""
    _fail(isinstance(config, Mapping) and isinstance(bundle, ModelReleaseBundle),
          "bundle_stock_current_route_unavailable")
    preset = next((item for item in bundle.presets if item.preset_id == preset_id), None)
    roles = config.get("preprocessing")
    llama = config.get("llama_cpp")
    routes = llama.get("models") if isinstance(llama, Mapping) else None
    route = routes.get(preset.model) if preset is not None and isinstance(routes, Mapping) else None
    _fail(preset is not None and preset.role == "preprocessing"
          and isinstance(roles, Mapping) and roles.get("model") == preset.model
          and isinstance(llama, Mapping) and llama.get("mode") == "on"
          and isinstance(route, Mapping), "bundle_stock_current_route_unavailable")
    return preset, route


def stage_bound_preprocessing_bundle(
    bundle: ModelReleaseBundle,
    *,
    preset_id: str,
    hardware_fingerprint: str,
    current_route: Mapping[str, Any],
    expected_plan_sha256: str,
    state: Any,
    artifact_store_root: Any,
    model_root: Any,
    runtime_root: Any,
    staging_authorized: bool,
    downloads_authorized: bool = False,
    artifact_paths: Mapping[str, str] | None = None,
    trusted_public_keys: tuple[str, ...] = (),
    selection_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Bind and stage cached preprocessing members through the existing owner.

    Bundle members must either already exist in the shared CAS or be supplied
    through the stock owner's exact local artifact paths. This wrapper does not
    download, smoke, register, activate, or modify route settings. The stock
    staging owner recomputes and rechecks the exact qualified plan before it
    stages anything.
    """
    if staging_authorized is not True or type(downloads_authorized) is not bool:
        raise BundleStockBindingError("qualified_staging_authorization_required")
    from .recipe_stock_installation import plan_local_qualified_stock_installation
    from .recipe_stock_staging import stage_local_qualified_stock_recipe
    from .selected_pack_installer import compose_portable_stock_pack

    local = plan_local_qualified_stock_installation(
        state, "preprocessing", trusted_public_keys=trusted_public_keys,
        **({"selection_policy": selection_policy} if selection_policy is not None else {}),
    )
    plan = local.get("plan") if isinstance(local, Mapping) else None
    _fail(isinstance(plan, Mapping), "stock_plan_invalid")
    _fail(type(expected_plan_sha256) is str
          and plan.get("plan_sha256") == expected_plan_sha256,
          "qualified_install_plan_changed")
    if isinstance(plan.get("portable_hardware_evidence"), Mapping):
        _fail(plan.get("target_hardware_fingerprint") == hardware_fingerprint,
              "qualified_install_hardware_fingerprint_mismatch")
    pack = compose_portable_stock_pack(plan.get("profile_id"))
    binding = bind_bundle_preset_to_stock_plan(
        bundle, preset_id=preset_id, hardware_fingerprint=hardware_fingerprint,
        current_route=current_route, stock_plan=plan, stock_pack=pack,
    )
    stage_receipt = stage_local_qualified_stock_recipe(
        state, "preprocessing", expected_plan_sha256=binding.stock_plan_sha256,
        artifact_store_root=artifact_store_root, model_root=model_root,
        runtime_root=runtime_root, staging_authorized=staging_authorized,
        downloads_authorized=downloads_authorized, artifact_paths=dict(artifact_paths or {}),
        trusted_public_keys=trusted_public_keys, selection_policy=selection_policy,
    )
    return {
        "bundle_binding": asdict(binding),
        "stage_receipt": stage_receipt,
        "activation_allowed": False,
    }
