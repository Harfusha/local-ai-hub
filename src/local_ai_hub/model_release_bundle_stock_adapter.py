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


_STOCK_BUNDLE_ROLES = frozenset({
    "preprocessing", "embedding", "vision", "primary", "background_code", "draft_code",
    "fast_code", "heavy_code", "reasoning", "general", "opencode", "max",
})


@dataclass(frozen=True, slots=True)
class BundleStockBinding:
    bundle_manifest_sha256: str
    preset_id: str
    role: str
    profile_id: str
    stock_plan_sha256: str
    stock_manifest_sha256: str
    qualification_version: str
    producer_hardware_fingerprint: str
    target_hardware_fingerprint: str
    members: tuple[BundleMember, ...]
    route_settings_sha256: str
    install_eligibility_status: str
    runtime_qualification_status: str
    runtime_ready: bool = False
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
    """Return an inert handoff for an exact, locally qualified stock role.

    `current_route` must come from the existing managed configuration owner.
    Only roles with matching bundle, selected-stock, and qualified-plan
    contracts may bind. Route discovery stays with the role-specific owner.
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

    role = preset.role
    _fail(role in _STOCK_BUNDLE_ROLES and stock_plan.get("role") == role,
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
    _fail(stock_plan.get("install_eligibility_status") == "eligible"
          and stock_plan.get("runtime_qualification_status") == "not_established"
          and stock_plan.get("runtime_ready") is False,
          "stock_plan_runtime_status_invalid")

    _fail(hashlib.sha256(stock_pack.manifest_bytes).hexdigest() == stock_pack.manifest_sha256,
          "stock_manifest_digest_mismatch")
    try:
        manifest = json.loads(stock_pack.manifest_bytes)
    except (TypeError, ValueError, UnicodeDecodeError):
        raise BundleStockBindingError("stock_manifest_invalid") from None
    _fail(type(manifest) is dict and manifest.get("profile_id") == stock_pack.profile_id
          and manifest.get("role") == role and manifest.get("model") == preset.model,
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
        producer_hardware_fingerprint=preset.hardware_fingerprint,
        target_hardware_fingerprint=hardware_fingerprint,
        members=selected,
        route_settings_sha256=route_digest,
        install_eligibility_status="eligible",
        runtime_qualification_status="not_established",
        runtime_ready=False,
    )


def current_stock_bundle_route(
    config: Mapping[str, Any], bundle: ModelReleaseBundle, preset_id: str,
) -> tuple[Any, Mapping[str, Any]]:
    """Resolve exact current route for one existing Hub-managed model role."""
    _fail(isinstance(config, Mapping) and isinstance(bundle, ModelReleaseBundle),
          "bundle_stock_current_route_unavailable")
    preset = next((item for item in bundle.presets if item.preset_id == preset_id), None)
    if preset is None or preset.role not in _STOCK_BUNDLE_ROLES:
        raise BundleStockBindingError("bundle_stock_current_route_unavailable")
    roles = config.get("preprocessing" if preset.role == "preprocessing" else "models")
    configured_model = (roles.get("model") if preset.role == "preprocessing"
                        else roles.get(preset.role)) if isinstance(roles, Mapping) else None
    llama = config.get("llama_cpp")
    routes = llama.get("models") if isinstance(llama, Mapping) else None
    route = routes.get(preset.model) if isinstance(routes, Mapping) else None
    _fail(configured_model == preset.model and isinstance(llama, Mapping)
          and llama.get("mode") == "on" and isinstance(route, Mapping),
          "bundle_stock_current_route_unavailable")
    return preset, route


def current_preprocessing_bundle_route(
    config: Mapping[str, Any], bundle: ModelReleaseBundle, preset_id: str,
) -> tuple[Any, Mapping[str, Any]]:
    """Resolve exact preprocessing route from the current Hub config snapshot."""
    preset, route = current_stock_bundle_route(config, bundle, preset_id)
    _fail(preset.role == "preprocessing", "bundle_stock_current_route_unavailable")
    return preset, route


def stage_bound_stock_bundle(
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
    """Bind and stage cached role members through the existing stock owner.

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

    preset = next((item for item in bundle.presets if item.preset_id == preset_id), None)
    _fail(preset is not None, "bundle_preset_missing")
    role = preset.role
    local = plan_local_qualified_stock_installation(
        state, role, trusted_public_keys=trusted_public_keys,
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
        state, role, expected_plan_sha256=binding.stock_plan_sha256,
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
    """Compatibility wrapper restricted to the preprocessing role."""
    preset = next((item for item in bundle.presets if item.preset_id == preset_id), None)
    _fail(preset is not None and preset.role == "preprocessing",
          "bundle_stock_role_mismatch")
    return stage_bound_stock_bundle(
        bundle, preset_id=preset_id, hardware_fingerprint=hardware_fingerprint,
        current_route=current_route, expected_plan_sha256=expected_plan_sha256,
        state=state, artifact_store_root=artifact_store_root, model_root=model_root,
        runtime_root=runtime_root, staging_authorized=staging_authorized,
        downloads_authorized=downloads_authorized, artifact_paths=artifact_paths,
        trusted_public_keys=trusted_public_keys, selection_policy=selection_policy,
    )
