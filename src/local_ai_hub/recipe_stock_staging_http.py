"""Desktop-local, journaled staging of an exact qualified stock plan."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import threading
from typing import Any

from .recipe_preprocessing_http import _hold

_RUN = re.compile(r"[a-f0-9]{32}\Z")
_SHA = re.compile(r"[a-f0-9]{64}\Z")


def handle_qualified_stock_staging(handler: Any, payload: Any) -> dict:
    from . import http_server as services
    from .operational_mode import load_operational_mode
    from .state_paths import configured_state_dir

    headers = handler.headers
    client = headers.get("X-LocalAI-Client")
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or client not in ("desktop", "setup")
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("qualified_staging_local_operator_required", 403)
    from .selected_stock_packs import RECIPE_MANIFESTS

    supported_roles = {manifest.role for manifest in RECIPE_MANIFESTS.values()}
    bundle_preparing = type(payload) is dict and payload.get("action") == "prepare_bundle_qualified_stock_recipe"
    preparing = type(payload) is dict and payload.get("action") in {
        "prepare_qualified_stock_recipe", "prepare_bundle_qualified_stock_recipe",
    }
    bundle_staging = type(payload) is dict and payload.get("action") in {
        "stage_bundle_qualified_stock_recipe", "prepare_bundle_qualified_stock_recipe",
    }
    required = {"action", "confirm", "run_id", "valid_until", "role", "expected_plan_sha256",
                "artifact_store_root", "model_root", "runtime_root", "authorize_downloads"}
    if preparing:
        required |= {"authorize_smoke", "memory_limit_mib"}
    if bundle_staging:
        required |= {"bundle_manifest_path", "bundle_manifest_sha256", "bundle_preset_id"}
    optional = {"artifact_paths", "selection_policy"} | (
        {"vram_budget_mib", "authorize_settings_write", "expected_config_revision"} if preparing else set())
    if (type(payload) is not dict or not required <= set(payload)
            or set(payload) - required - optional
            or payload.get("action") not in ("stage_qualified_stock_recipe", "prepare_qualified_stock_recipe",
                                               "stage_bundle_qualified_stock_recipe",
                                               "prepare_bundle_qualified_stock_recipe")
            or (preparing and payload.get("authorize_smoke") is not True)
            or payload.get("confirm") is not True
            or type(payload.get("authorize_downloads")) is not bool
            or type(payload.get("role")) is not str or payload["role"] not in supported_roles
            or type(payload.get("expected_plan_sha256")) is not str
            or not _SHA.fullmatch(payload["expected_plan_sha256"])):
        return _hold("qualified_staging_request_invalid", 400)
    if bundle_staging and (payload["role"] != "preprocessing"
            or type(payload.get("bundle_manifest_path")) is not str
            or not Path(payload["bundle_manifest_path"]).is_absolute()
            or type(payload.get("bundle_manifest_sha256")) is not str
            or not _SHA.fullmatch(payload["bundle_manifest_sha256"])
            or type(payload.get("bundle_preset_id")) is not str
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+/-]{0,159}", payload["bundle_preset_id"]) is None):
        return _hold("qualified_bundle_request_invalid", 400)
    if preparing and (payload["role"] not in ("embedding", "vision", "preprocessing")
            or type(payload["memory_limit_mib"]) is not int or not 512 <= payload["memory_limit_mib"] <= 32768
            or ("vram_budget_mib" in payload and (type(payload["vram_budget_mib"]) is not int
                or not 512 <= payload["vram_budget_mib"] <= 131072))):
        return _hold("qualified_preparation_request_invalid", 400)
    configure = preparing and payload.get("authorize_settings_write") is True
    if preparing and (
            ("authorize_settings_write" in payload and type(payload["authorize_settings_write"]) is not bool)
            or (configure and (payload["role"] != "preprocessing"
                or type(payload.get("expected_config_revision")) is not str
                or not _SHA.fullmatch(payload["expected_config_revision"])))
            or (not configure and "expected_config_revision" in payload)):
        return _hold("qualified_preparation_settings_invalid", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or not _RUN.fullmatch(run_id)
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("qualified_staging_durable_request_required", 400)
    token = jobs = None
    dispatched = False
    try:
        expiry = datetime.fromisoformat(payload["valid_until"])
        now = datetime.now(timezone.utc)
        if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
            return _hold("qualified_staging_expiry_invalid", 400)
        paths = []
        for key in ("artifact_store_root", "model_root", "runtime_root"):
            value = payload[key]
            if type(value) is not str or not value or "\x00" in value or not Path(value).is_absolute():
                return _hold("qualified_staging_paths_invalid", 400)
            paths.append(Path(value))
        if ("selection_policy" in payload and type(payload["selection_policy"]) is not dict
                or "artifact_paths" in payload and type(payload["artifact_paths"]) is not dict):
            return _hold("qualified_staging_request_invalid", 400)
        app = services.APP
        if app is None:
            return _hold("qualified_staging_owner_unavailable")
        state = configured_state_dir(app.config, create=False)
        mode = load_operational_mode(state)
        if mode.degraded or mode.mode not in ("active", "preprocessing"):
            return _hold("qualified_staging_mode_unavailable")
        if client == "setup":
            from .recipe_stock_setup import claim_setup_preparation
            if (not preparing or (payload["role"] == "preprocessing" and not configure)
                    or (payload["role"] != "preprocessing" and configure)
                    or payload["authorize_downloads"] is not False
                    or not claim_setup_preparation(state, app.config, payload)):
                return _hold("qualified_setup_preparation_not_authorized", 403)
        if preparing and (paths[2] != state / "runtime"
                          or (client == "desktop" and paths[1] != Path("C:/AI/models"))):
            return _hold("qualified_preparation_request_invalid", 400)
        jobs = app.async_jobs
        token = jobs.try_begin_exclusive_resource_release()
        if type(token) is not str or not _RUN.fullmatch(token):
            return _hold("qualified_staging_resource_busy")
        if jobs.register_resource_release_worker(token, threading.current_thread()) is not True:
            return _hold("qualified_staging_resource_busy")
        if jobs.inference_actions_active() is not False or load_operational_mode(state) != mode:
            return _hold("qualified_staging_resource_busy")
        configured_keys = app.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
        keys = tuple(k for k in configured_keys if isinstance(k, str)) if isinstance(configured_keys, (list, tuple)) else ()
        if preparing:
            status, stats = app.scheduler.status(), jobs.stats()
            counts = stats.get("counts") if type(stats) is dict else None
            if (type(status) is not dict or any(type(status.get(k)) is not int or status[k] != 0
                    for k in ("inflight", "queued", "pending_jobs_total"))
                    or status.get("switching") is not False or status.get("background_gpu_lease") is not False
                    or status.get("gpu_admission_state") != "available"
                    or type(status.get("background_cpu")) is not dict
                    or status["background_cpu"].get("active_leases") != 0
                    or type(counts) is not dict or stats.get("counts_truncated") is not False
                    or any(counts.get(k, 0) != 0 for k in ("queued", "running"))
                    or services._ACTIVE_DELEGATES.active_count() != 0):
                return _hold("qualified_staging_resource_busy")
            from .recipe_stock_installation import plan_local_qualified_stock_installation
            from .recipe_stock_preparation import prepare_qualified_stock_recipe
            policy = payload.get("selection_policy")
            local = plan_local_qualified_stock_installation(state, payload["role"], trusted_public_keys=keys,
                **({"selection_policy": policy} if policy is not None else {}))
            if local["plan"]["plan_sha256"] != payload["expected_plan_sha256"]:
                return _hold("qualified_install_plan_changed")
            bundle_binding = None
            if bundle_preparing:
                from dataclasses import asdict
                from .model_release_bundle import current_hardware_fingerprint
                from .model_release_bundle_staging import load_local_model_release_bundle
                from .model_release_bundle_stock_adapter import (
                    bind_bundle_preset_to_stock_plan, current_preprocessing_bundle_route,
                )
                from .selected_pack_installer import compose_portable_stock_pack

                release_bundle = load_local_model_release_bundle(
                    manifest_path=payload["bundle_manifest_path"],
                    manifest_sha256=payload["bundle_manifest_sha256"],
                )
                preset, current_route = current_preprocessing_bundle_route(
                    app.config, release_bundle, payload["bundle_preset_id"],
                )
                stock_pack = compose_portable_stock_pack(local["plan"].get("profile_id"))
                bundle_binding = bind_bundle_preset_to_stock_plan(
                    release_bundle, preset_id=preset.preset_id,
                    hardware_fingerprint=current_hardware_fingerprint(app.config),
                    current_route=current_route, stock_plan=local["plan"], stock_pack=stock_pack,
                )
            config_path = app.config.get("_config_path") if configure else None
            if configure and type(config_path) is not str:
                return _hold("qualified_preparation_config_unavailable")
            dispatched = True
            prepared = prepare_qualified_stock_recipe(
                state, payload["role"], local=local, expected_plan_sha256=payload["expected_plan_sha256"],
                artifact_store_root=paths[0], model_root=paths[1], runtime_root=paths[2],
                staging_authorized=payload["confirm"], smoke_authorized=payload["authorize_smoke"],
                downloads_authorized=payload["authorize_downloads"], memory_limit_mib=payload["memory_limit_mib"],
                vram_budget_mib=payload.get("vram_budget_mib"), trusted_public_keys=keys,
                selection_policy=policy, artifact_paths=payload.get("artifact_paths"), scheduler=app.scheduler, mode=mode, expiry=expiry,
                connection=handler.connection, settings_write_authorized=configure,
                config_path=Path(config_path) if configure else None,
                expected_config_revision=payload.get("expected_config_revision"),
            )
            if bundle_binding is not None:
                return {**prepared, "bundle_binding": asdict(bundle_binding)}
            return prepared
        if bundle_staging:
            from .model_release_bundle import current_hardware_fingerprint
            from .model_release_bundle_staging import load_local_model_release_bundle
            from .model_release_bundle_stock_adapter import (
                current_preprocessing_bundle_route, stage_bound_preprocessing_bundle,
            )

            bundle = load_local_model_release_bundle(
                manifest_path=payload["bundle_manifest_path"],
                manifest_sha256=payload["bundle_manifest_sha256"],
            )
            config = app.config
            preset, current_route = current_preprocessing_bundle_route(
                config, bundle, payload["bundle_preset_id"],
            )
            # Complete transactional writes even if the client disconnects.
            dispatched = True
            result = stage_bound_preprocessing_bundle(
                bundle, preset_id=preset.preset_id,
                hardware_fingerprint=current_hardware_fingerprint(config), current_route=current_route,
                expected_plan_sha256=payload["expected_plan_sha256"],
                state=state, artifact_store_root=paths[0], model_root=paths[1], runtime_root=paths[2],
                staging_authorized=True, downloads_authorized=payload["authorize_downloads"],
                artifact_paths=payload.get("artifact_paths"), trusted_public_keys=keys,
                selection_policy=payload.get("selection_policy"),
            )
            return {"success": True, **result}

        from .recipe_stock_staging import stage_local_qualified_stock_recipe

        # Complete transactional writes even if the client disconnects.
        dispatched = True
        result = stage_local_qualified_stock_recipe(
            state, payload["role"], expected_plan_sha256=payload["expected_plan_sha256"],
            artifact_store_root=paths[0], model_root=paths[1], runtime_root=paths[2],
            staging_authorized=True, downloads_authorized=payload["authorize_downloads"],
            artifact_paths=payload.get("artifact_paths"), selection_policy=payload.get("selection_policy"),
            trusted_public_keys=keys,
        )
        return {"success": True, **result}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("qualified_staging_unconfirmed", 503, uncertain=dispatched)
    finally:
        if type(token) is str and _RUN.fullmatch(token) and jobs is not None:
            jobs.end_resource_release(token)
