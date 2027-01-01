"""Local operator-only entry point for bounded CPU and CUDA recipe comparisons."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
import re
import time
from pathlib import Path
from typing import Any

_SHA = re.compile(r"[a-f0-9]{64}\Z")
_RUN = re.compile(r"[a-f0-9]{32}\Z")


def _hold(code: str, status: int = 409, *, uncertain: bool = False) -> dict:
    return {"success": False, "error_code": code, "status_code": status, "terminal": True,
            "retryable": False, "activation_authorized": False,
            **({"outcome_unknown": True} if uncertain else {"operation_not_started": True})}


def _stage_from_request(encoded: Any, digest: Any, state_dir: Path, model_base: Path,
                        profile_id: str = "gemma-cpu-short-4k") -> Any:
    from .selected_pack_installer import compose_portable_stock_pack, parse_stage_receipt

    if (type(encoded) is not str or not 1 <= len(encoded) <= 350000
            or type(digest) is not str or not _SHA.fullmatch(digest)):
        raise ValueError("recipe_cpu_stage_reference_invalid")
    raw = base64.b64decode(encoded, validate=True)
    stage = parse_stage_receipt(raw, expected_sha256=digest)
    pack = compose_portable_stock_pack(profile_id)
    if (stage.profile_id != pack.profile_id or stage.manifest_sha256 != pack.manifest_sha256
            or stage.capability_id != pack.capability_id):
        raise ValueError("recipe_cpu_stage_manifest_mismatch")
    roots = {"model": model_base, "runtime": state_dir / "runtime"}
    parents = {"model": set(), "runtime": set()}
    for member in stage.members:
        path = Path(member.destination)
        root = roots.get(member.kind)
        if (root is None or not root.is_absolute() or root.resolve(strict=True) != root
                or not path.is_absolute() or path.resolve(strict=True) != path
                or not path.is_relative_to(root) or not path.is_file()):
            raise ValueError("recipe_cpu_stage_path_invalid")
        parents[member.kind].add(path.parent)
    if any(len(paths) != 1 for paths in parents.values()):
        raise ValueError("recipe_cpu_stage_roots_invalid")
    return stage


def handle_cpu_preprocessing_request(handler: Any, payload: Any) -> dict:
    """Run only with local operator confirmation, durable journal and live slot."""
    from . import http_server as services
    from .operational_mode import load_operational_mode
    from .state_paths import configured_state_dir

    headers = handler.headers
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or headers.get("X-LocalAI-Client") != "desktop"
            or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("recipe_cpu_local_operator_required", 403)
    required = {"action", "confirm", "run_id", "valid_until", "comparison_id", "hardware_sha256",
                "memory_limit_mib", "arms", "cases", "output_schema", "stage_receipt_b64", "stage_receipt_sha256"}
    campaign_fields = {"campaign_id", "repetitions"}
    embedding = type(payload) is dict and payload.get("action") == "evaluate_cpu_embedding_recipes"
    cuda = type(payload) is dict and payload.get("action") == "evaluate_cuda_preprocessing_recipes"
    if cuda:
        required |= {"gpu_identity", "gpu_limit_mib"}
    if embedding:
        required = (required - {"cases", "output_schema"}) | {"dataset_json", "quality_floor"}
    allowed = (required, required | campaign_fields)
    if (type(payload) is not dict or set(payload) not in allowed
            or payload.get("action") not in ("evaluate_cpu_preprocessing_recipes", "evaluate_cpu_embedding_recipes",
                                             "evaluate_cuda_preprocessing_recipes")
            or payload.get("confirm") is not True):
        return _hold("recipe_cpu_explicit_confirmation_required", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or not _RUN.fullmatch(run_id)
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("recipe_cpu_durable_request_required", 400)
    token = None
    dispatched = False
    jobs = None
    try:
        now = datetime.now(timezone.utc)
        expiry = datetime.fromisoformat(payload["valid_until"].replace("Z", "+00:00"))
        if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
            return _hold("recipe_cpu_expiry_invalid", 400)
        if cuda and (type(payload["gpu_identity"]) is not str or not _SHA.fullmatch(payload["gpu_identity"])
                     or type(payload["gpu_limit_mib"]) is not int or not 1 <= payload["gpu_limit_mib"] <= 32768):
            return _hold("recipe_cuda_limits_invalid", 400)
        if (type(payload["memory_limit_mib"]) is not int or not 1 <= payload["memory_limit_mib"] <= 32768
                or (not embedding and (type(payload["cases"]) is not list or not 1 <= len(payload["cases"]) <= 8))
                or (embedding and (type(payload["dataset_json"]) is not str or not payload["dataset_json"]))
                or type(payload["arms"]) is not dict or set(payload["arms"]) != {"baseline", "candidate"}):
            return _hold("recipe_cpu_limits_invalid", 400)
        if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 2_000_000:
            return _hold("recipe_cpu_request_too_large", 400)
        from .preprocessing_paired_benchmark import validate_grounded_cases
        from .recipe_preprocessing_benchmark import preprocessing_comparison_identity
        from .recipe_stock_command import resolve_stock_recipe_profile
        from .selected_pack_installer import selected_stock_recipe_candidates
        role = "embedding" if embedding else "preprocessing"
        profile = "nomic-notebook-cpu-batch8-t4" if embedding else "gemma-cpu-short-4k"
        if cuda:
            from .recipe_cuda_preprocessing_owner import _PROFILES
            baseline = payload["arms"].get("baseline")
            profile = baseline.get("candidate_id") if type(baseline) is dict else None
            if type(profile) is not str or profile not in _PROFILES:
                return _hold("recipe_cuda_profile_invalid", 400)
        candidates = [c for c in selected_stock_recipe_candidates(role) if c["id"] == profile]
        if len(candidates) != 1:
            return _hold("recipe_cpu_catalog_unavailable")
        arms = {}
        for name, value in payload["arms"].items():
            if (type(value) is not dict or set(value) != {"candidate_id", "spec"}
                    or value["candidate_id"] != candidates[0]["id"] or type(value["spec"]) is not dict):
                return _hold("recipe_cpu_arm_invalid", 400)
            arms[name] = {"candidate": candidates[0], "spec": value["spec"]}
        if not embedding:
            validate_grounded_cases(payload["cases"], payload["output_schema"])
        if arms["baseline"]["spec"].get("config") != candidates[0]["recipe"]:
            return _hold("recipe_cpu_baseline_required", 400)
        from .recipe_candidate_store import canonical_experiment_identity
        for arm in arms.values():
            spec = arm["spec"]
            if type(spec.get("seed")) is not int or not 0 <= spec["seed"] <= 2**31 - 1:
                return _hold("recipe_cpu_seed_invalid", 400)
            identity = canonical_experiment_identity(arm["candidate"], spec)
            resolve_stock_recipe_profile(arm["candidate"], spec, identity, authorized_experiment_id=identity)
        if embedding:
            from .recipe_embedding_benchmark import embedding_comparison_identity
            inputs = {"dataset_raw": payload["dataset_json"].encode("utf-8"),
                      "hardware_sha256": payload["hardware_sha256"], "quality_floor": payload["quality_floor"]}
            comparison = embedding_comparison_identity(arms, **inputs)
        else:
            inputs = {k: payload[k] for k in ("cases", "output_schema", "hardware_sha256")}
            comparison = preprocessing_comparison_identity(arms, **inputs)
        if comparison != payload["comparison_id"]:
            return _hold("recipe_cpu_comparison_mismatch", 400)
        if "campaign_id" in payload:
            if embedding:
                from .recipe_embedding_benchmark import embedding_campaign_identity
                campaign = embedding_campaign_identity(arms, repetitions=payload["repetitions"], **inputs)
            else:
                from .recipe_preprocessing_campaign import preprocessing_campaign_identity
                campaign = preprocessing_campaign_identity(arms, repetitions=payload["repetitions"], **inputs)
            if campaign != payload["campaign_id"]:
                return _hold("recipe_cpu_campaign_mismatch", 400)
        app = services.APP
        if app is None:
            return _hold("recipe_cpu_owner_unavailable")
        state = configured_state_dir(app.config, create=False)
        snapshot = load_operational_mode(state)
        if snapshot.degraded or snapshot.mode not in ("active", "preprocessing"):
            return _hold("recipe_cpu_mode_unavailable")
        jobs, scheduler = app.async_jobs, app.scheduler
        token = jobs.try_begin_exclusive_resource_release()
        if type(token) is not str or not _RUN.fullmatch(token):
            return _hold("recipe_cpu_resource_busy")
        if jobs.register_resource_release_worker(token, __import__("threading").current_thread()) is not True:
            return _hold("recipe_cpu_resource_busy")
        status, stats = scheduler.status(), jobs.stats()
        counts = stats.get("counts") if type(stats) is dict else None
        if (jobs.inference_actions_active() is not False or type(status) is not dict
                or any(type(status.get(k)) is not int or status[k] != 0
                       for k in ("inflight", "queued", "pending_jobs_total"))
                or status.get("switching") is not False or status.get("background_gpu_lease") is not False
                or status.get("gpu_admission_state") != "available"
                or type(status.get("background_cpu")) is not dict
                or status["background_cpu"].get("active_leases") != 0
                or type(counts) is not dict or stats.get("counts_truncated") is not False
                or any(counts.get(k, 0) != 0 for k in ("queued", "running"))
                or services._ACTIVE_DELEGATES.active_count() != 0):
            return _hold("recipe_cpu_resource_busy")
        def run(_payload, *, cancel_event):
            nonlocal dispatched
            from .hardware import detect_hardware
            from .model_capability_matrix import host_fingerprint
            from .recipe_candidate_store import canonical_experiment_identity
            from .recipe_cpu_preprocessing_owner import CpuPreprocessingOwner
            from .recipe_preprocessing_recording import run_recorded_preprocessing_comparison

            if cancel_event.is_set():
                return _hold("recipe_cpu_cancelled")
            hardware = detect_hardware("auto", include_openvino=False)
            if not payload["hardware_sha256"] or host_fingerprint(hardware) != payload["hardware_sha256"]:
                return _hold("recipe_cpu_hardware_changed")
            from .recipe_discovery_alternatives import _configured_model_root
            model_root = _configured_model_root(app.config) if cuda else Path("C:/AI/models")
            if model_root is None:
                return _hold("recipe_cuda_model_root_unconfigured")
            stage_args = (payload["stage_receipt_b64"], payload["stage_receipt_sha256"], Path(state), model_root)
            stage = _stage_from_request(*stage_args, profile) if embedding or cuda else _stage_from_request(*stage_args)
            ids = {canonical_experiment_identity(a["candidate"], a["spec"]) for a in arms.values()}
            deadline = time.monotonic() + 600
            last_mode_check = [0.0, snapshot]
            def current():
                now_mono = time.monotonic()
                if cancel_event.is_set() or now_mono >= deadline or datetime.now(timezone.utc) >= expiry:
                    return False
                if now_mono - last_mode_check[0] >= 0.25:
                    last_mode_check[:] = [now_mono, load_operational_mode(state)]
                mode = last_mode_check[1]
                return mode == snapshot and not mode.degraded
            if embedding:
                from .recipe_cpu_embedding_owner import run_cpu_embedding_comparison
                from .recipe_candidate_store import RecipeCandidateStore
                if current() is not True:
                    return _hold("recipe_cpu_cancelled")
                dispatched = True
                if "campaign_id" in payload:
                    from .recipe_cpu_embedding_owner import CpuEmbeddingOwner
                    from .recipe_embedding_benchmark import run_cpu_embedding_campaign
                    owner = CpuEmbeddingOwner(scheduler=scheduler, stages={i: stage for i in ids},
                        authorized_ids=frozenset(ids), hardware_sha256=payload["hardware_sha256"],
                        memory_limit_mib=payload["memory_limit_mib"], authority_current=current)
                    result = run_cpu_embedding_campaign(state, owner, arms, **inputs,
                        repetitions=payload["repetitions"], authorized_campaign_id=payload["campaign_id"])
                else:
                    result = run_cpu_embedding_comparison(
                        scheduler=scheduler, stages={i: stage for i in ids}, authority_current=current,
                        memory_limit_mib=payload["memory_limit_mib"], store=RecipeCandidateStore(state),
                        arms=arms, **inputs, authorized_comparison_id=comparison,
                    )
            elif cuda:
                from .recipe_cuda_preprocessing_owner import CudaPreprocessingOwner
                owner = CudaPreprocessingOwner(
                    scheduler=scheduler, stages={i: stage for i in ids}, authorized_ids=frozenset(ids),
                    hardware_sha256=payload["hardware_sha256"], memory_limit_mib=payload["memory_limit_mib"],
                    gpu_identity=payload["gpu_identity"], gpu_limit_bytes=payload["gpu_limit_mib"] * 1024**2,
                    authority_current=current,
                )
                dispatched = True
                if "campaign_id" in payload:
                    from .recipe_preprocessing_campaign import run_preprocessing_campaign
                    result = run_preprocessing_campaign(
                        state, owner, arms, **inputs, repetitions=payload["repetitions"],
                        authorized_campaign_id=payload["campaign_id"],
                    )
                else:
                    result = run_recorded_preprocessing_comparison(
                        state, owner, arms, **inputs, authorized_comparison_id=comparison,
                    )
            elif "campaign_id" in payload:
                owner = CpuPreprocessingOwner(
                    scheduler=scheduler, stages={i: stage for i in ids}, authorized_ids=frozenset(ids),
                    hardware_sha256=payload["hardware_sha256"], memory_limit_mib=payload["memory_limit_mib"],
                    authority_current=current,
                )
                dispatched = True
                from .recipe_preprocessing_campaign import run_preprocessing_campaign
                result = run_preprocessing_campaign(
                    state, owner, arms, **inputs, repetitions=payload["repetitions"],
                    authorized_campaign_id=payload["campaign_id"],
                )
            else:
                owner = CpuPreprocessingOwner(
                    scheduler=scheduler, stages={i: stage for i in ids}, authorized_ids=frozenset(ids),
                    hardware_sha256=payload["hardware_sha256"], memory_limit_mib=payload["memory_limit_mib"],
                    authority_current=current,
                )
                dispatched = True
                result = run_recorded_preprocessing_comparison(
                    state, owner, arms, **inputs, authorized_comparison_id=comparison,
                )
            return {"success": result.get("status") == "observed_unreviewed",
                    "comparison": result, "activation_authorized": False}
        return services._invoke_cancellable_request(services._ACTIVE_DELEGATES, run, {}, connection=handler.connection)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("recipe_cpu_operation_unconfirmed", 503, uncertain=dispatched)
    finally:
        if type(token) is str and _RUN.fullmatch(token) and jobs is not None:
            jobs.end_resource_release(token)
