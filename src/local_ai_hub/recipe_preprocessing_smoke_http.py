"""Local desktop-only, cancellable entry point for staged CPU smoke."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import threading
import time
from typing import Any

from .recipe_preprocessing_http import _hold, _stage_from_request
from .recipe_stock_installation import _read_evidence


def handle_staged_preprocessing_smoke(handler: Any, payload: Any) -> dict:
    from . import http_server as services
    from .operational_mode import load_operational_mode
    from .state_paths import configured_state_dir

    headers = handler.headers
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or headers.get("X-LocalAI-Client") != "desktop"
            or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("recipe_cpu_local_operator_required", 403)
    required = {"action", "confirm", "run_id", "valid_until", "expected_plan_sha256",
                "stage_receipt_sha256", "memory_limit_mib"}
    cuda = type(payload) is dict and payload.get("action") == "smoke_staged_cuda_preprocessing"
    if cuda:
        required |= {"gpu_identity", "gpu_limit_mib"}
    if (type(payload) is not dict or not required <= set(payload) or set(payload) - required - {"selection_policy"}
            or ("selection_policy" in payload and type(payload["selection_policy"]) is not dict)
            or payload.get("confirm") is not True
            or payload.get("action") not in {"smoke_staged_cpu_preprocessing", "smoke_staged_cuda_preprocessing"}):
        return _hold("recipe_cpu_explicit_confirmation_required", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("recipe_cpu_durable_request_required", 400)
    token = jobs = None
    dispatched = False
    try:
        now = datetime.now(timezone.utc)
        expiry = datetime.fromisoformat(payload["valid_until"].replace("Z", "+00:00"))
        if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
            return _hold("recipe_cpu_expiry_invalid", 400)
        if (any(type(payload[k]) is not str or re.fullmatch(r"[a-f0-9]{64}", payload[k]) is None
                for k in ("expected_plan_sha256", "stage_receipt_sha256"))
                or type(payload["memory_limit_mib"]) is not int or not 512 <= payload["memory_limit_mib"] <= 32768):
            return _hold("recipe_cpu_limits_invalid", 400)
        if cuda and (type(payload["gpu_identity"]) is not str
                     or re.fullmatch(r"[a-f0-9]{64}", payload["gpu_identity"]) is None
                     or type(payload["gpu_limit_mib"]) is not int or not 1 <= payload["gpu_limit_mib"] <= 32768):
            return _hold("recipe_cuda_limits_invalid", 400)
        app = services.APP
        if app is None:
            return _hold("recipe_cpu_owner_unavailable")
        state = configured_state_dir(app.config, create=False)
        snapshot = load_operational_mode(state)
        if snapshot.degraded or snapshot.mode not in ("active", "preprocessing"):
            return _hold("recipe_cpu_mode_unavailable")
        jobs, scheduler = app.async_jobs, app.scheduler
        token = jobs.try_begin_exclusive_resource_release()
        if type(token) is not str or re.fullmatch(r"[a-f0-9]{32}", token) is None:
            return _hold("recipe_cpu_resource_busy")
        if jobs.register_resource_release_worker(token, threading.current_thread()) is not True:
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
            from .recipe_preprocessing_smoke import run_staged_preprocessing_smoke

            deadline = time.monotonic() + 180
            def current():
                return (not cancel_event.is_set() and time.monotonic() < deadline
                        and datetime.now(timezone.utc) < expiry
                        and load_operational_mode(state) == snapshot)
            if not current():
                return _hold("recipe_cpu_cancelled")
            raw = _read_evidence(state, "stage", payload["stage_receipt_sha256"])
            if cuda:
                from .selected_pack_installer import parse_stage_receipt
                from .recipe_cuda_preprocessing_owner import _PROFILES
                from .recipe_discovery_alternatives import _configured_model_root
                profile = parse_stage_receipt(raw, expected_sha256=payload["stage_receipt_sha256"]).profile_id
                model_root = _configured_model_root(app.config)
                if profile not in _PROFILES or model_root is None:
                    return _hold("recipe_cuda_stage_invalid", 400)
            else:
                profile, model_root = "gemma-cpu-short-4k", Path("C:/AI/models")
            stage = _stage_from_request(base64.b64encode(raw).decode("ascii"),
                                        payload["stage_receipt_sha256"], state, model_root, profile)
            roots = {kind: {Path(m.destination).parent for m in stage.members if m.kind == kind}
                     for kind in ("model", "runtime")}
            keys = app.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
            dispatched = True
            result = run_staged_preprocessing_smoke(state, expected_plan_sha256=payload["expected_plan_sha256"],
                stage_receipt_sha256=payload["stage_receipt_sha256"], model_root=next(iter(roots["model"])),
                runtime_root=next(iter(roots["runtime"])), memory_limit_mib=payload["memory_limit_mib"],
                scheduler=scheduler, authority_current=current, smoke_authorized=True,
                **({k: payload[k] for k in ("gpu_identity", "gpu_limit_mib")} if cuda else {}),
                **({"selection_policy": payload["selection_policy"]} if "selection_policy" in payload else {}),
                trusted_public_keys=tuple(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else ())
            return {"success": True, **result}

        return services._invoke_cancellable_request(services._ACTIVE_DELEGATES, run, {}, connection=handler.connection)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("recipe_cpu_smoke_unconfirmed", 503, uncertain=dispatched)
    finally:
        if type(token) is str and re.fullmatch(r"[a-f0-9]{32}", token) and jobs is not None:
            jobs.end_resource_release(token)
