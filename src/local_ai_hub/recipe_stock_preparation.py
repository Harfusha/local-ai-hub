"""Prepare an exact qualified pack and smoke it under one operator request."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any


def prepare_qualified_stock_recipe(
    state: Path, role: str, *, local: dict, expected_plan_sha256: str,
    artifact_store_root: Path, model_root: Path, runtime_root: Path,
    staging_authorized: bool, smoke_authorized: bool, downloads_authorized: bool,
    memory_limit_mib: int, vram_budget_mib: int | None,
    artifact_paths: dict[str, str] | None = None,
    trusted_public_keys: tuple[str, ...], selection_policy: dict | None,
    scheduler: Any, mode: Any, expiry: datetime, connection: Any,
    settings_write_authorized: bool = False, config_path: Path | None = None,
    expected_config_revision: str | None = None,
) -> dict:
    """Caller owns the exclusive resource fence and explicit stage/smoke consent."""
    from . import http_server as services
    from .operational_mode import load_operational_mode
    from .recipe_cpu_smoke_admission import CpuStockSmokeAdmission
    from .recipe_staged_stock_smoke import run_staged_stock_smoke
    from .recipe_staged_stock_smoke_http import _cuda_admission
    from .recipe_stock_installation import _read_evidence
    from .recipe_stock_staging import stage_local_qualified_stock_recipe
    from .selected_pack_installer import PortablePackError, parse_stage_receipt, selected_stock_recipe_candidates

    if staging_authorized is not True or smoke_authorized is not True or type(downloads_authorized) is not bool:
        raise PortablePackError("qualified_preparation_authorization_required")
    if type(settings_write_authorized) is not bool:
        raise PortablePackError("qualified_preparation_settings_authorization_invalid")
    if settings_write_authorized:
        import re
        from .config import runtime_override_revision
        if (role != "preprocessing" or not isinstance(config_path, Path) or not config_path.is_absolute()
                or config_path.resolve() != config_path or not config_path.is_file()
                or type(expected_config_revision) is not str
                or re.fullmatch(r"[a-f0-9]{64}", expected_config_revision) is None
                or runtime_override_revision(config_path) != expected_config_revision):
            raise PortablePackError("qualified_preparation_config_changed")
    elif config_path is not None or expected_config_revision is not None:
        raise PortablePackError("qualified_preparation_settings_authorization_invalid")
    plan = local["plan"]
    ram = local["hardware_evidence"]["static_capabilities"]["installed_physical_ram_bytes"]
    backend = plan["actual_capability"].get("backend")
    from .recipe_cuda_preprocessing_owner import _PROFILES as cuda_preprocessing_profiles
    candidates = [c for c in selected_stock_recipe_candidates(role) if c["id"] == plan["profile_id"]]
    recipe = plan.get("recipe", candidates[0]["recipe"]) if len(candidates) == 1 else {}
    threads = recipe.get("threads") if isinstance(recipe, dict) else None
    if (role not in ("embedding", "vision", "preprocessing") or plan["plan_sha256"] != expected_plan_sha256
            or type(ram) is not int or type(memory_limit_mib) is not int
            or not 512 <= memory_limit_mib <= min(32768, ram // 1024**2)
            or type(threads) is not int or threads < 1
            or backend not in ("cpu", "cuda")
            or (role == "preprocessing" and not (
                (backend == "cpu" and plan["profile_id"] == "gemma-cpu-short-4k")
                or (backend == "cuda" and plan["profile_id"] in cuda_preprocessing_profiles)))
            or (backend == "cpu" and (role not in ("embedding", "preprocessing") or vram_budget_mib is not None))
            or (backend == "cuda" and (type(vram_budget_mib) is not int
                                       or not 512 <= vram_budget_mib <= 131072))):
        raise PortablePackError("qualified_preparation_plan_or_budget_invalid")

    if role == "preprocessing" and backend == "cuda":
        from .recipe_qualification_gate import cuda_portable_facts
        device = cuda_portable_facts(local["hardware_evidence"])
        if device is None or vram_budget_mib > device["minimum_dedicated_vram_mib"]:
            raise PortablePackError("qualified_preparation_plan_or_budget_invalid")

    cancel = [None]
    deadline = time.monotonic() + 180

    def current():
        return (not (cancel[0] is not None and cancel[0].is_set())
                and time.monotonic() < deadline and datetime.now(timezone.utc) < expiry
                and load_operational_mode(state) == mode)

    if not current():
        raise PortablePackError("qualified_preparation_authority_lost")
    if backend == "cuda":
        _cuda_admission(scheduler, local, current, vram_budget_mib)
    staged = stage_local_qualified_stock_recipe(
        state, role, expected_plan_sha256=expected_plan_sha256, artifact_store_root=artifact_store_root,
        model_root=model_root, runtime_root=runtime_root, staging_authorized=True,
        downloads_authorized=downloads_authorized, artifact_paths=artifact_paths, trusted_public_keys=trusted_public_keys,
        selection_policy=selection_policy,
    )
    digest = staged["stage_receipt_sha256"]
    # Staging may take longer than the smoke budget. Start that budget only now.
    deadline = time.monotonic() + 180
    try:
        if not current():
            raise PortablePackError("qualified_preparation_authority_lost")
        raw = _read_evidence(state, "stage", digest)
        stage = parse_stage_receipt(raw, expected_sha256=digest)
        roots = {"model": set(), "runtime": set()}
        for member in stage.members:
            path = Path(member.destination)
            base = model_root if member.kind == "model" else runtime_root if member.kind == "runtime" else None
            if (base is None or path.resolve(strict=True) != path or not path.is_relative_to(base)
                    or not path.is_file()):
                raise PortablePackError("qualified_preparation_stage_path_invalid")
            roots[member.kind].add(path.parent)
        if any(len(paths) != 1 for paths in roots.values()):
            raise PortablePackError("qualified_preparation_stage_path_invalid")

        def run(_payload, *, cancel_event):
            cancel[0] = cancel_event
            if not current():
                raise PortablePackError("qualified_preparation_authority_lost")
            if role == "preprocessing":
                from .recipe_preprocessing_smoke import run_staged_preprocessing_smoke
                gpu_options = {}
                if backend == "cuda":
                    admission = _cuda_admission(scheduler, local, current, vram_budget_mib)
                    gpu_options = {"gpu_identity": admission.gpu_identity, "gpu_limit_mib": vram_budget_mib}
                return run_staged_preprocessing_smoke(
                    state, **gpu_options, expected_plan_sha256=expected_plan_sha256, stage_receipt_sha256=digest,
                    model_root=next(iter(roots["model"])), runtime_root=next(iter(roots["runtime"])),
                    memory_limit_mib=memory_limit_mib, scheduler=scheduler, authority_current=current,
                    smoke_authorized=True, trusted_public_keys=trusted_public_keys, selection_policy=selection_policy,
                )
            cpu = gpu = None
            if backend == "cpu":
                cpu = CpuStockSmokeAdmission(scheduler=scheduler, profile_id=plan["profile_id"],
                    manifest_sha256=plan["manifest_sha256"], required_memory_bytes=memory_limit_mib * 1024**2,
                    cpu_threads=threads, authority_current=current)
            else:
                gpu = _cuda_admission(scheduler, local, current, vram_budget_mib)
            return run_staged_stock_smoke(
                state, role, expected_plan_sha256=expected_plan_sha256, stage_receipt_sha256=digest,
                model_root=next(iter(roots["model"])), runtime_root=next(iter(roots["runtime"])),
                authority_current=current, smoke_authorized=True, trusted_public_keys=trusted_public_keys,
                selection_policy=selection_policy, cpu_admission=cpu, gpu_admission=gpu,
            )

        smoke = services._invoke_cancellable_request(services._ACTIVE_DELEGATES, run, {}, connection=connection)
        expected_status = "pending_runtime_verification" if role == "preprocessing" else "native_smoke_passed"
        if not isinstance(smoke, dict) or smoke.get("status") != expected_status:
            raise PortablePackError("qualified_preparation_smoke_unconfirmed")
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return {"success": False, "status": "staged_smoke_unconfirmed", "stage_receipt_sha256": digest,
                "plan_sha256": expected_plan_sha256, "do_not_retry": True, "activation_authorized": False}
    prepared = {**staged, **smoke, "status": expected_status, "smoke_performed": True,
                "activation_authorized": False, "runtime_active": False}
    if not settings_write_authorized:
        return {"success": True, **prepared}
    started = False
    try:
        from .config import runtime_override_revision
        from .recipe_preprocessing_activation import preview_preprocessing_activation, apply_preprocessing_activation
        inputs = {"expected_plan_sha256": expected_plan_sha256,
                  **({"device": "cuda"} if backend == "cuda" else {}),
                  "install_receipt_sha256": smoke["install_receipt_sha256"],
                  "memory_limit_mib": memory_limit_mib, "trusted_public_keys": trusted_public_keys,
                  **({"selection_policy": selection_policy} if selection_policy is not None else {})}
        if not current() or runtime_override_revision(config_path) != expected_config_revision:
            raise PortablePackError("qualified_preparation_config_changed")
        projection = preview_preprocessing_activation(config_path, state, **inputs)
        if (projection["config_revision"] != expected_config_revision or not current()
                or runtime_override_revision(config_path) != expected_config_revision):
            raise PortablePackError("qualified_preparation_config_changed")
        started = True
        receipt = apply_preprocessing_activation(
            config_path, state, **inputs, expected_projection_sha256=projection["projection_sha256"],
            settings_write_authorized=True, authority_current=current,
        )
        return {"success": True, **prepared, "status": "settings_pending_activation", "settings_receipt": receipt}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return {"success": False, **prepared, "status": "settings_unconfirmed" if started else "settings_not_applied",
                "do_not_retry": started, "activation_authorized": False, "runtime_active": False}
