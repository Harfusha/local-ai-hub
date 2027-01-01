"""Local journaled stock smoke with CPU or verified CUDA admission."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import threading
import time
from typing import Any

from .recipe_preprocessing_http import _hold
from .recipe_stock_installation import _read_evidence, plan_local_qualified_stock_installation
from .selected_pack_installer import selected_stock_recipe_candidates

_MODEL_BASE = Path("C:/AI/models")


def _cuda_admission(scheduler: Any, local: dict, current: Any, budget_mib: int) -> Any:
    """Bind the one physical CUDA device to the scheduler's fresh capacity sample."""
    from .recipe_gpu_smoke_admission import GpuStockSmokeAdmission
    from .scheduler import (_gpu_capacity_bytes, _gpu_telemetry_freshness_reason,
                            _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS)

    plan = local["plan"]
    rows = local["hardware_evidence"].get("static_inventory", {}).get("accelerators", {}).get("gpus")
    match = local.get("accelerator_compatibility", {}).get(plan["profile_id"], {})
    if (type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict
            or rows[0].get("inventory_index") != 0 or rows[0].get("vendor") != "nvidia"
            or rows[0].get("backend") != "cuda" or rows[0].get("integrated") is not False
            or rows[0].get("shared_memory") is not False or match.get("status") != "compatible"
            or match.get("inventory_index") != 0):
        raise ValueError("stock_smoke_cuda_inventory_unverified")
    sample = scheduler._resource_status()
    identity = sample.get("capacity_gpu_identity")
    if (sample.get("available") is not True or sample.get("vendor") != "nvidia"
            or type(sample.get("capacity_gpu_index")) is not int or sample["capacity_gpu_index"] != 0
            or type(identity) is not str or re.fullmatch(r"[a-f0-9]{64}", identity) is None
            or type(sample.get("sample_timestamp")) not in (int, float)
            or not 0 <= time.time() - sample["sample_timestamp"] <= _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS
            or _gpu_telemetry_freshness_reason(sample) is not None
            or _gpu_capacity_bytes(sample) is None):
        raise ValueError("stock_smoke_cuda_sample_unverified")
    return GpuStockSmokeAdmission(scheduler=scheduler, profile_id=plan["profile_id"],
        manifest_sha256=plan["manifest_sha256"], gpu_identity=identity,
        requested_bytes=budget_mib * 1024**2, authority_current=current)


def handle_staged_stock_smoke(handler: Any, payload: Any) -> dict:
    from . import http_server as services
    from .operational_mode import load_operational_mode
    from .state_paths import configured_state_dir

    headers = handler.headers
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or headers.get("X-LocalAI-Client") != "desktop"
            or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("stock_smoke_local_operator_required", 403)
    required = {"action", "confirm", "run_id", "valid_until", "role", "expected_plan_sha256",
                "stage_receipt_sha256", "memory_limit_mib"}
    if (type(payload) is not dict or not required <= set(payload) or set(payload) - required - {"selection_policy", "vram_budget_mib"}
            or payload.get("action") != "smoke_staged_stock_recipe" or payload.get("confirm") is not True
            or payload.get("role") not in ("embedding", "vision")
            or ("selection_policy" in payload and type(payload["selection_policy"]) is not dict)):
        return _hold("stock_smoke_request_invalid", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("stock_smoke_durable_request_required", 400)
    token = jobs = None
    dispatched = False
    try:
        expiry = datetime.fromisoformat(payload["valid_until"].replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if (expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15)
                or any(type(payload[k]) is not str or re.fullmatch(r"[a-f0-9]{64}", payload[k]) is None
                       for k in ("expected_plan_sha256", "stage_receipt_sha256"))
                or type(payload["memory_limit_mib"]) is not int or not 512 <= payload["memory_limit_mib"] <= 32768
                or ("vram_budget_mib" in payload and (type(payload["vram_budget_mib"]) is not int
                    or not 512 <= payload["vram_budget_mib"] <= 131072))):
            return _hold("stock_smoke_limits_invalid", 400)
        app = services.APP
        if app is None:
            return _hold("stock_smoke_owner_unavailable")
        state = configured_state_dir(app.config, create=False)
        mode = load_operational_mode(state)
        if mode.degraded or mode.mode not in ("active", "preprocessing"):
            return _hold("stock_smoke_mode_unavailable")
        jobs, scheduler = app.async_jobs, app.scheduler
        token = jobs.try_begin_exclusive_resource_release()
        if type(token) is not str or re.fullmatch(r"[a-f0-9]{32}", token) is None:
            return _hold("stock_smoke_resource_busy")
        if jobs.register_resource_release_worker(token, threading.current_thread()) is not True:
            return _hold("stock_smoke_resource_busy")
        status, stats = scheduler.status(), jobs.stats()
        counts = stats.get("counts") if type(stats) is dict else None
        if (jobs.inference_actions_active() is not False or type(status) is not dict
                or any(type(status.get(k)) is not int or status[k] != 0
                       for k in ("inflight", "queued", "pending_jobs_total"))
                or status.get("switching") is not False or status.get("background_gpu_lease") is not False
                or status.get("gpu_admission_state") != "available"
                or type(status.get("background_cpu")) is not dict or status["background_cpu"].get("active_leases") != 0
                or type(counts) is not dict or stats.get("counts_truncated") is not False
                or any(counts.get(k, 0) != 0 for k in ("queued", "running"))
                or services._ACTIVE_DELEGATES.active_count() != 0):
            return _hold("stock_smoke_resource_busy")
        keys = app.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
        keys = tuple(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else ()

        def run(_payload, *, cancel_event):
            nonlocal dispatched
            from .recipe_cpu_smoke_admission import CpuStockSmokeAdmission
            from .recipe_staged_stock_smoke import run_staged_stock_smoke

            deadline = time.monotonic() + 180
            def current():
                return (not cancel_event.is_set() and time.monotonic() < deadline
                        and datetime.now(timezone.utc) < expiry and load_operational_mode(state) == mode)

            if not current():
                return _hold("stock_smoke_cancelled")
            policy = payload.get("selection_policy")
            role = payload["role"]
            local = plan_local_qualified_stock_installation(state, role, trusted_public_keys=keys,
                **({"selection_policy": policy} if policy is not None else {}))
            plan = local["plan"]
            ram = local["hardware_evidence"]["static_capabilities"]["installed_physical_ram_bytes"]
            candidates = [c for c in selected_stock_recipe_candidates(role)
                          if c["source_profile_id"] == plan["profile_id"]]
            backend = plan["actual_capability"].get("backend")
            budget = payload.get("vram_budget_mib")
            if (plan["plan_sha256"] != payload["expected_plan_sha256"] or len(candidates) != 1
                    or backend not in ("cpu", "cuda") or (backend == "cpu" and (role != "embedding" or budget is not None))
                    or (backend == "cuda" and budget is None)
                    or type(ram) is not int or payload["memory_limit_mib"] * 1024**2 > ram):
                return _hold("stock_smoke_plan_or_resource_invalid", 409)
            threads = candidates[0]["recipe"].get("threads")
            if type(threads) is not int or threads <= 0:
                return _hold("stock_smoke_threads_invalid", 400)
            raw = _read_evidence(state, "stage", payload["stage_receipt_sha256"])
            from .selected_pack_installer import parse_stage_receipt
            stage = parse_stage_receipt(raw, expected_sha256=payload["stage_receipt_sha256"])
            if stage.profile_id != plan["profile_id"] or stage.manifest_sha256 != plan["manifest_sha256"]:
                return _hold("stock_smoke_stage_mismatch", 409)
            allowed = {"model": _MODEL_BASE, "runtime": state / "runtime"}
            roots = {"model": set(), "runtime": set()}
            for member in stage.members:
                path = Path(member.destination)
                base = allowed.get(member.kind)
                if (base is None or not base.is_absolute() or base.resolve(strict=True) != base
                        or not path.is_absolute() or path.resolve(strict=True) != path
                        or not path.is_relative_to(base) or not path.is_file()):
                    return _hold("stock_smoke_roots_invalid", 400)
                roots[member.kind].add(path.parent)
            if any(len(root) != 1 for root in roots.values()):
                return _hold("stock_smoke_roots_invalid", 400)
            cpu_gate = gpu_gate = None
            if backend == "cpu":
                cpu_gate = CpuStockSmokeAdmission(scheduler=scheduler, profile_id=plan["profile_id"],
                    manifest_sha256=plan["manifest_sha256"], required_memory_bytes=payload["memory_limit_mib"] * 1024**2,
                    cpu_threads=threads, authority_current=current)
            else:
                gpu_gate = _cuda_admission(scheduler, local, current, budget)
            dispatched = True
            result = run_staged_stock_smoke(state, role, expected_plan_sha256=payload["expected_plan_sha256"],
                stage_receipt_sha256=payload["stage_receipt_sha256"], model_root=next(iter(roots["model"])),
                runtime_root=next(iter(roots["runtime"])), authority_current=current, smoke_authorized=True,
                trusted_public_keys=keys, selection_policy=policy, cpu_admission=cpu_gate, gpu_admission=gpu_gate)
            return {"success": True, **result}

        return services._invoke_cancellable_request(services._ACTIVE_DELEGATES, run, {}, connection=handler.connection)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("stock_smoke_unconfirmed", 503, uncertain=dispatched)
    finally:
        if type(token) is str and re.fullmatch(r"[a-f0-9]{32}", token) and jobs is not None:
            jobs.end_resource_release(token)
