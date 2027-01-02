"""Connect signed recipe selection to the existing managed stock installer."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

from .recipe_discovery import _valid_measurement, build_recipe_discovery_plan
from .recipe_metrics import PRIORITY_METRICS, metric_number
from .recipe_nomic_publication import owned_qualified_stock_candidates
from .selected_pack_installer import (
    PortablePackError, _capability_matches, _normalize_actual_capability,
    compose_portable_stock_pack, install_managed_stock_pack_from_store,
    portable_capability_for_profile, selected_stock_recipe_candidates,
)


def _selection_policy(value: Mapping[str, Any] | None) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) - {"priority", "quality_floor", "comparison_key"}:
        raise PortablePackError("qualified_install_selection_policy_invalid")
    priority = value.get("priority", ["quality", "speed", "energy"])
    floor = value.get("quality_floor")
    group = value.get("comparison_key")
    if (not isinstance(priority, (list, tuple)) or not priority
            or any(type(p) is not str or p not in PRIORITY_METRICS for p in priority)
            or len(set(priority)) != len(priority)
            or (floor is not None and (type(floor) not in (int, float) or not math.isfinite(floor) or not 0 <= floor <= 1))
            or (group is not None and (type(group) is not str or not group.strip()))):
        raise PortablePackError("qualified_install_selection_policy_invalid")
    return {"priority": list(priority), "quality_floor": floor, "comparison_key": group}


def plan_qualified_stock_installation(
    state_dir: Path, role: str, *, hardware: Mapping[str, Any],
    hardware_ceiling: Mapping[str, Any], actual_capabilities: Sequence[Mapping[str, Any]],
    trusted_public_keys: tuple[str, ...] = (), selection_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Select a signed compatible recipe using hardware ceilings, without installing."""
    if (not isinstance(hardware, Mapping) or not isinstance(hardware_ceiling, Mapping)
            or not isinstance(actual_capabilities, (list, tuple))):
        raise PortablePackError("qualified_install_inventory_invalid")
    policy = _selection_policy(selection_policy)
    candidates = owned_qualified_stock_candidates(
        state_dir, selected_stock_recipe_candidates(role), trusted_public_keys=trusted_public_keys, hardware=hardware,
    )
    if role == "preprocessing":
        from .recipe_preprocessing_publication import qualified_preprocessing_candidates
        candidates = qualified_preprocessing_candidates(
            state_dir, candidates, hardware, trusted_public_keys=trusted_public_keys,
        )
    compatible, actual_by_id = [], {}
    for candidate in candidates:
        if candidate.get("qualification_status") != "qualified":
            continue
        target = portable_capability_for_profile(candidate["source_profile_id"])
        matches = []
        for actual in actual_capabilities:
            if _capability_matches(target, actual):
                matches.append(_normalize_actual_capability(actual))
        if matches:
            compatible.append(candidate)
            actual_by_id[candidate["id"]] = min(matches, key=lambda a: json.dumps(a, sort_keys=True))
    # Temporary free memory is checked by the owner at admission, not used to
    # permanently select a different recipe.
    measurements = [candidate["qualified_measurement"] for candidate in compatible
                    if isinstance(candidate.get("qualified_measurement"), Mapping)]
    if policy is not None:
        measurements = [m for m in measurements if _valid_measurement(m)
                        and (policy["comparison_key"] is None or m.get("comparison_key") == policy["comparison_key"])
                        and (policy["quality_floor"] is None or m["quality_score"] >= policy["quality_floor"])]
        groups = {m["comparison_key"] for m in measurements}
        if len(groups) != 1:
            raise PortablePackError("qualified_install_comparable_evidence_required")
        primary = policy["priority"][0]
        if primary in {"ram", "vram", "energy"} and not any(
            metric_number(m.get(PRIORITY_METRICS[primary])) for m in measurements
        ):
            raise PortablePackError(f"qualified_install_{primary}_evidence_required")
        eligible_ids = {m["candidate_id"] for m in measurements}
        compatible = [c for c in compatible if c["id"] in eligible_ids]
    suite = ({key: value for key, value in policy.items()
              if key in {"quality_floor", "comparison_key"} and value is not None} if policy else None)
    selection = build_recipe_discovery_plan(
        hardware={**hardware, "available_resources": dict(hardware_ceiling)},
        candidates=compatible, role=role, measurements=measurements, trusted_measurements=True,
        benchmark_suite=suite, priority=policy["priority"] if policy else ("quality", "speed", "energy"),
    )
    baseline = selection["baseline"]
    if baseline is None:
        raise PortablePackError("qualified_install_no_compatible_recipe")
    candidate = next(c for c in compatible if c["id"] == baseline["candidate_id"])
    pack = compose_portable_stock_pack(candidate["source_profile_id"])
    static_capabilities = hardware.get("static_capabilities")
    portable_hardware_evidence = {
        "static_capabilities": dict(static_capabilities)
        if isinstance(static_capabilities, Mapping) else {},
    }
    for evidence_key in ("static_inventory", "sample_provenance"):
        evidence_value = hardware.get(evidence_key)
        if isinstance(evidence_value, Mapping):
            portable_hardware_evidence[evidence_key] = dict(evidence_value)
    portable_requirements = candidate.get("qualified_portable_requirements")
    plan = {"schema": "hub-qualified-stock-install-plan/1", "role": role,
            "profile_id": pack.profile_id, "manifest_sha256": pack.manifest_sha256,
            # This version attests the signed stock recipe source. It does not
            # attest a running or natively smoke-qualified target route.
            "qualified_version": candidate["qualification_evidence"],
            "install_eligibility_status": "eligible",
            "runtime_qualification_status": "not_established",
            "runtime_ready": False,
            "actual_capability": actual_by_id[candidate["id"]],
            "qualified_portable_requirements": dict(portable_requirements)
            if isinstance(portable_requirements, Mapping) else None,
            "portable_hardware_evidence": portable_hardware_evidence}
    base = next((c for c in selected_stock_recipe_candidates(role) if c["id"] == candidate["id"]), None)
    if base is None:
        raise PortablePackError("qualified_install_candidate_missing")
    if role == "preprocessing" or candidate["recipe"] != base["recipe"]:
        plan["recipe"] = candidate["recipe"]
    if policy is not None:
        plan["selection_policy"] = policy
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**plan, "plan_sha256": digest, "install_authorized": False, "activation_authorized": False}


def plan_local_qualified_stock_installation(
    state_dir: Path, role: str, *, trusted_public_keys: tuple[str, ...] = (),
    hardware_detector: Any = None, inventory_detector: Any = None,
    selection_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan from local inventory. Runtime execution still requires native smoke."""
    if not state_dir.is_absolute():
        raise PortablePackError("qualified_install_state_dir_invalid")
    inventory = None
    if hardware_detector is None:
        from .recipe_discovery_hardware import detect_recipe_discovery_hardware
        if inventory_detector is None:
            from .hardware import detect_hardware
            inventory_detector = lambda: detect_hardware("auto", include_openvino=role == "preprocessing")
        inventory = inventory_detector()
        from .physical_memory import posix_installed_memory_bytes
        ram_sampler = posix_installed_memory_bytes if sys.platform.startswith("linux") or sys.platform == "darwin" else None
        hardware = detect_recipe_discovery_hardware(
            hardware_detector=lambda *_args, **_kwargs: inventory, installed_ram_sampler=ram_sampler,
        )
    else:
        hardware = hardware_detector()
        if inventory_detector is not None:
            inventory = inventory_detector()
    if not isinstance(hardware, Mapping):
        raise PortablePackError("qualified_install_inventory_invalid")
    static = hardware.get("static_capabilities")
    capabilities = hardware.get("capabilities")
    if not isinstance(static, Mapping) or not isinstance(capabilities, Mapping):
        raise PortablePackError("qualified_install_inventory_invalid")
    os_name, arch = static.get("os"), static.get("architecture")
    ram = static.get("installed_physical_ram_bytes")
    if (not isinstance(os_name, str) or not isinstance(arch, str)
            or type(ram) is not int or ram <= 0):
        raise PortablePackError("qualified_install_ceiling_unreported")
    os_name = {"win32": "windows", "nt": "windows", "darwin": "macos"}.get(os_name.casefold(), os_name.casefold())
    arch = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}.get(arch.casefold(), arch.casefold())
    actual = []
    if capabilities.get("cpu") is True and os_name in {"windows", "linux", "macos"} and arch in {"x86_64", "aarch64"}:
        actual.append({"platform": os_name, "architecture": arch, "backend": "cpu",
                       "vendor": "cpu", "family": arch, "driver_major": None})
    # Normalize only device/driver facts from the same local inventory. The
    # signed qualification and native smoke remain separate requirements.
    from .recipe_accelerator_inventory import match_portable_capability
    from .selected_pack_installer import normalize_host_capability
    accelerator_compatibility = {}
    if isinstance(inventory, Mapping):
        for candidate in selected_stock_recipe_candidates(role):
            profile_id = candidate["source_profile_id"]
            target = portable_capability_for_profile(profile_id)
            if target["backend"] == "cpu":
                continue
            match = match_portable_capability(target, inventory)
            accelerator_compatibility[profile_id] = match
            if capabilities.get(target["backend"]) is not True or match["status"] != "compatible":
                continue
            # The current launch contract has no verified mapping from inventory
            # index to CUDA ordinal. Never select an explicit multi-GPU index here.
            try:
                observed = normalize_host_capability(profile_id, inventory)
                normalized = _normalize_actual_capability(observed)
                if _capability_matches(target, normalized) and normalized not in actual:
                    actual.append(normalized)
            except PortablePackError:
                continue
    ceiling = {"ram_mib": ram // (1024 * 1024)}
    # A global VRAM ceiling is valid only for one unambiguously matched
    # physical device. Shared or unclassified memory is never dedicated VRAM.
    indices = {match.get("inventory_index") for match in accelerator_compatibility.values()
               if match.get("status") == "compatible" and type(match.get("inventory_index")) is int}
    gpus = inventory.get("gpus") if isinstance(inventory, Mapping) else None
    if len(indices) == 1 and isinstance(gpus, list):
        index = next(iter(indices))
        gpu = gpus[index] if 0 <= index < len(gpus) else None
        if isinstance(gpu, Mapping) and gpu.get("integrated") is False:
            vram = gpu.get("vram_mb")
            if type(vram) is int and vram > 0:
                ceiling.update(vram_mib=vram, vram_gib=vram / 1024)
    plan = plan_qualified_stock_installation(
        state_dir, role, hardware=hardware, hardware_ceiling=ceiling,
        actual_capabilities=actual, trusted_public_keys=trusted_public_keys, selection_policy=selection_policy,
    )
    from .model_capability_matrix import current_hardware_fingerprint
    target_fingerprint = current_hardware_fingerprint({"_hardware": inventory}) if isinstance(inventory, Mapping) else None
    if target_fingerprint is not None:
        payload = {
            key: value for key, value in plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload["target_hardware_fingerprint"] = target_fingerprint
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        plan = {**payload, "plan_sha256": digest, "install_authorized": False, "activation_authorized": False}
    return {"plan": plan, "hardware_evidence": hardware, "hardware_ceiling": ceiling,
            "accelerator_compatibility": accelerator_compatibility,
            "accelerator_attestation": "device_inventory_only" if any(a["backend"] != "cpu" for a in actual)
                                       else "not_established",
            "execution_performed": False}


class QualifiedInstallReceiptUnconfirmed(PortablePackError):
    """Activation returned, but its local receipt could not be persisted."""

    def __init__(self, receipt: Any):
        super().__init__("qualified_install_receipt_unconfirmed_do_not_retry")
        self.receipt = receipt


def _record_evidence(state_dir: Path, kind: str, raw: bytes, digest: str) -> Path:
    from .process_utils import atomic_write_file

    if (kind not in {"stage", "install", "smoke"} or not state_dir.is_absolute()
            or hashlib.sha256(raw).hexdigest() != digest):
        raise PortablePackError("qualified_install_evidence_invalid")
    state_dir.mkdir(parents=True, exist_ok=True)
    root = state_dir / "recipe-installation-evidence"
    if state_dir.resolve() != state_dir or root.is_symlink():
        raise PortablePackError("qualified_install_evidence_path_invalid")
    root.mkdir(exist_ok=True)
    target = root / f"{kind}-{digest}.json"
    if target.is_symlink():
        raise PortablePackError("qualified_install_evidence_path_invalid")
    if target.exists():
        if not target.is_file() or target.read_bytes() != raw:
            raise PortablePackError("qualified_install_evidence_collision")
    else:
        atomic_write_file(target, raw)
    return target


def _read_evidence(state_dir: Path, kind: str, digest: str) -> bytes:
    if (kind not in {"stage", "install", "smoke"} or type(digest) is not str or len(digest) != 64
            or any(ch not in "0123456789abcdef" for ch in digest)
            or not state_dir.is_absolute() or state_dir.resolve() != state_dir):
        raise PortablePackError("qualified_rollback_evidence_invalid")
    root = state_dir / "recipe-installation-evidence"
    target = root / f"{kind}-{digest}.json"
    if root.is_symlink() or target.is_symlink() or target.resolve() != target or not target.is_file():
        raise PortablePackError("qualified_rollback_evidence_invalid")
    with target.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != digest:
        raise PortablePackError("qualified_rollback_evidence_invalid")
    return raw


class QualifiedRollbackUnconfirmed(PortablePackError):
    """Rollback started. Inspect owner state before any further attempt."""

    def __init__(self, phase: str):
        super().__init__(f"qualified_rollback_unconfirmed:{phase}")
        self.phase = phase


def rollback_qualified_stock_installation(
    state_dir: Path, install_receipt_sha256: str, *, rollback_authorized: bool,
    model_root: str, runtime_root: str, owner_idle: Any, current_active_revision: Any,
    restore_active: Any, unregister: Any,
) -> dict[str, Any]:
    """Compensate an exact owner-pinned installation; retain evidence on uncertainty.

    The caller must hold the existing owner transaction lock. Unregister must
    confirm that no other registry entry references the staged links.
    """
    from .selected_pack_installer import (
        ManagedInstallReceipt, parse_stage_receipt, rollback_portable_stage,
        serialize_managed_install_receipt,
    )

    if rollback_authorized is not True:
        raise PortablePackError("qualified_rollback_authorization_required")
    if not all(callable(fn) for fn in (owner_idle, current_active_revision, restore_active, unregister)):
        raise PortablePackError("qualified_rollback_owner_invalid")
    raw = _read_evidence(state_dir, "install", install_receipt_sha256)
    try:
        body = json.loads(raw)
        receipt = ManagedInstallReceipt(**body)
        canonical, digest = serialize_managed_install_receipt(receipt)
        if canonical != raw or digest != install_receipt_sha256:
            raise ValueError("receipt mismatch")
        if (set(receipt.registry_refs) != {"model_id", "runtime_id", "recipe_id"}
                or any(type(v) is not str or not v for v in receipt.registry_refs.values())
                or type(receipt.active_revision) is not str or not receipt.active_revision
                or receipt.smoke_record.get("status") != "passed"):
            raise ValueError("receipt fields invalid")
        stage_raw = _read_evidence(state_dir, "stage", receipt.stage_receipt_sha256)
        stage = parse_stage_receipt(stage_raw, expected_sha256=receipt.stage_receipt_sha256)
        if (stage.profile_id != receipt.profile_id or stage.manifest_sha256 != receipt.manifest_sha256
                or stage.prior_active_revision != receipt.prior_active_revision):
            raise ValueError("stage mismatch")
    except (TypeError, KeyError, AttributeError, ValueError) as exc:
        raise PortablePackError("qualified_rollback_evidence_invalid") from exc
    roots = {"model": Path(model_root), "runtime": Path(runtime_root)}
    if any(not root.is_absolute() or not root.is_dir() or root.resolve() != root for root in roots.values()):
        raise PortablePackError("qualified_rollback_root_invalid")
    for member in stage.members:
        path = Path(member.destination)
        if path.parent != roots[member.kind] or path.is_symlink() or path.resolve() != path:
            raise PortablePackError("qualified_rollback_path_invalid")
    if owner_idle() is not True or current_active_revision() != receipt.active_revision:
        raise PortablePackError("qualified_rollback_owner_revision_conflict")

    phase = "restore_active"
    try:
        if restore_active(receipt.prior_active_revision) is not True:
            raise ValueError("restore rejected")
        phase = "verify_restored_revision"
        if current_active_revision() != receipt.prior_active_revision:
            raise ValueError("restore not confirmed")
        phase = "unregister"
        if unregister(receipt.registry_refs) is not True:
            raise ValueError("unregister not confirmed")
        phase = "remove_stage_links"
        removed = rollback_portable_stage(stage, model_root=model_root, runtime_root=runtime_root, owner_idle=owner_idle)
    except Exception as exc:
        raise QualifiedRollbackUnconfirmed(phase) from exc
    return {"status": "rolled_back", "install_id": receipt.install_id,
            "restored_revision": receipt.prior_active_revision, "removed_links": list(removed)}


def _record_install_receipt(state_dir: Path, receipt: Any) -> Path:
    from .selected_pack_installer import serialize_managed_install_receipt

    raw, digest = serialize_managed_install_receipt(receipt)
    return _record_evidence(state_dir, "install", raw, digest)


def smoke_staged_qualified_stock_pack(stage: Any, timeout_seconds: int, *, gpu_admission: Any = None, cpu_admission: Any = None) -> Mapping[str, Any]:
    """Run the existing bounded native smoke against the exact staged executable."""
    from .managed_stock_smoke import create_selected_stock_pack_smoke
    from .selected_pack_installer import stock

    try:
        runtime = stock._profile(stage.profile_id)["runtime"]
        digest = runtime["executable_sha256"]
        executables = [member.destination for member in stage.members
                       if member.kind == "runtime" and member.sha256 == digest]
    except (AttributeError, KeyError, TypeError) as exc:
        raise PortablePackError("qualified_install_executable_invalid") from exc
    if len(executables) != 1:
        raise PortablePackError("qualified_install_executable_invalid")
    runner = create_selected_stock_pack_smoke(executables[0])
    if runtime["accelerator"] != "cpu":
        from .recipe_gpu_smoke_admission import GpuStockSmokeAdmission
        if not isinstance(gpu_admission, GpuStockSmokeAdmission):
            raise PortablePackError("qualified_install_gpu_admission_required")
        return gpu_admission.run(runner, stage, timeout_seconds)
    from .recipe_cpu_smoke_admission import CpuStockSmokeAdmission
    if not isinstance(cpu_admission, CpuStockSmokeAdmission):
        raise PortablePackError("qualified_install_cpu_admission_required")
    return cpu_admission.run(runner, stage, timeout_seconds)


def install_qualified_stock_recipe(
    state_dir: Path, role: str, *, hardware: Mapping[str, Any], hardware_ceiling: Mapping[str, Any],
    actual_capabilities: Sequence[Mapping[str, Any]], expected_plan_sha256: str,
    install_authorized: bool, activation_authorized: bool, trusted_public_keys: tuple[str, ...] = (),
    artifact_store: Any, model_root: str, runtime_root: str, prior_active_revision: str | None,
    owner_idle: Any, register: Any, unregister: Any, activate: Any, restore_active: Any,
    artifact_paths: Mapping[str, str] | None = None, artifact_urls: Mapping[str, str] | None = None,
    smoke: Any = None, register_qualified: Any = None, gpu_admission: Any = None, cpu_admission: Any = None,
    selection_policy: Mapping[str, Any] | None = None, downloads_authorized: bool = False,
) -> Any:
    """Revalidate the selected version and delegate the transaction to the managed installer."""
    if install_authorized is not True or activation_authorized is not True:
        raise PortablePackError("qualified_install_authorization_required")
    plan = plan_qualified_stock_installation(
        state_dir, role, hardware=hardware, hardware_ceiling=hardware_ceiling,
        actual_capabilities=actual_capabilities, trusted_public_keys=trusted_public_keys,
        selection_policy=selection_policy,
    )
    if plan["plan_sha256"] != expected_plan_sha256:
        raise PortablePackError("qualified_install_plan_changed")
    from .selected_pack_installer import stock
    from .recipe_gpu_smoke_admission import GpuStockSmokeAdmission
    gpu_required = stock._profile(plan["profile_id"])["runtime"]["accelerator"] != "cpu"
    if gpu_required and (not isinstance(gpu_admission, GpuStockSmokeAdmission) or smoke is not None
            or gpu_admission.profile_id != plan["profile_id"]
            or gpu_admission.manifest_sha256 != plan["manifest_sha256"]):
        raise PortablePackError("qualified_install_gpu_admission_required")
    if "recipe" in plan and not callable(register_qualified):
        raise PortablePackError("qualified_install_recipe_registry_adapter_required")
    from .recipe_nomic_publication import ensure_qualified_recipe_local
    ensure_qualified_recipe_local(state_dir, plan["qualified_version"], trusted_public_keys=trusted_public_keys)
    pack = compose_portable_stock_pack(plan["profile_id"])
    from .selected_pack_installer import serialize_stage_receipt

    qualified_candidate = None
    if "recipe" in plan:
        base = next(c for c in selected_stock_recipe_candidates(role) if c["id"] == plan["profile_id"])
        inventory = {**hardware, "available_resources": dict(hardware_ceiling)}
        try:
            if role == "preprocessing":
                from .recipe_preprocessing_publication import qualified_preprocessing_candidates
                qualified_candidate = qualified_preprocessing_candidates(
                    state_dir, [base], inventory, trusted_public_keys=trusted_public_keys,
                    preferred_version=plan["qualified_version"],
                )[0]
            else:
                qualified_candidate = owned_qualified_stock_candidates(
                    state_dir, [base], hardware=inventory, trusted_public_keys=trusted_public_keys,
                    preferred_version=plan["qualified_version"],
                )[0]
        except ValueError as exc:
            raise PortablePackError("qualified_install_plan_changed") from exc
        if qualified_candidate["recipe"] != plan["recipe"]:
            raise PortablePackError("qualified_install_plan_changed")

    def native_preprocessing_smoke(stage: Any, timeout_seconds: int) -> Mapping[str, Any]:
        from .recipe_stock_command import create_recipe_stock_smoke
        from .selected_pack_installer import stock
        digest = stock._profile(stage.profile_id)["runtime"]["executable_sha256"]
        executables = [m.destination for m in stage.members if m.kind == "runtime" and m.sha256 == digest]
        if len(executables) != 1:
            raise PortablePackError("qualified_install_executable_invalid")
        spec = {"role": role, "config": qualified_candidate["recipe"], "seed": 0,
                "workload": {"suite_id": "managed-install-smoke", "data_sha256": plan["plan_sha256"]},
                "methodology": {"id": "startup-identity-cleanup/1"}}
        from .recipe_candidate_store import canonical_experiment_identity
        identity = canonical_experiment_identity(qualified_candidate, spec)
        runner = create_recipe_stock_smoke(executables[0], qualified_candidate, spec, identity,
                                           authorized_experiment_id=identity)
        if gpu_required:
            return gpu_admission.run(runner, stage, timeout_seconds)
        from .recipe_cpu_smoke_admission import CpuStockSmokeAdmission
        if not isinstance(cpu_admission, CpuStockSmokeAdmission):
            raise PortablePackError("qualified_install_cpu_admission_required")
        return cpu_admission.run(runner, stage, timeout_seconds)

    def native_other_smoke(stage: Any, timeout_seconds: int) -> Mapping[str, Any]:
        return smoke_staged_qualified_stock_pack(stage, timeout_seconds, gpu_admission=gpu_admission if gpu_required else None, cpu_admission=cpu_admission)

    native_smoke = smoke if smoke is not None else (
        native_preprocessing_smoke if qualified_candidate is not None else native_other_smoke)
    register_selected = (lambda stage: register_qualified(stage, qualified_candidate, plan["qualified_version"])) \
        if qualified_candidate is not None else register

    def recorded_smoke(stage: Any, timeout_seconds: int) -> Mapping[str, Any]:
        raw, digest = serialize_stage_receipt(stage)
        _record_evidence(state_dir, "stage", raw, digest)
        result = native_smoke(stage, timeout_seconds)
        if qualified_candidate is not None and isinstance(result, Mapping) and result.get("status") == "passed":
            recipe_sha = hashlib.sha256(json.dumps(plan["recipe"], sort_keys=True,
                ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
            return {**result, "qualified_version": plan["qualified_version"], "recipe_sha256": recipe_sha}
        return result

    receipt = install_managed_stock_pack_from_store(
        pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
        actual_capability=plan["actual_capability"], artifact_store=artifact_store,
        artifact_paths=artifact_paths, artifact_urls=artifact_urls, model_root=model_root,
        runtime_root=runtime_root, prior_active_revision=prior_active_revision, owner_idle=owner_idle,
        register=register_selected, unregister=unregister, activate=activate, restore_active=restore_active,
        smoke=recorded_smoke,
        qualification_state_dir=state_dir, qualified_version=plan["qualified_version"],
        trusted_public_keys=trusted_public_keys, qualification_hardware={
            **hardware, "available_resources": dict(hardware_ceiling)}, activation_authorized=True,
        downloads_authorized=downloads_authorized,
    )
    try:
        _record_install_receipt(state_dir, receipt)
    except (OSError, ValueError, TypeError) as exc:
        # The owner may already have activated. Preserve the receipt for recovery.
        raise QualifiedInstallReceiptUnconfirmed(receipt) from exc
    return receipt
