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
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or headers.get("X-LocalAI-Client") != "desktop"
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("qualified_staging_local_operator_required", 403)
    from .selected_stock_packs import RECIPE_MANIFESTS

    supported_roles = {manifest.role for manifest in RECIPE_MANIFESTS.values()}
    required = {"action", "confirm", "run_id", "valid_until", "role", "expected_plan_sha256",
                "artifact_store_root", "model_root", "runtime_root", "authorize_downloads"}
    if (type(payload) is not dict or not required <= set(payload)
            or set(payload) - required - {"artifact_paths", "selection_policy"}
            or payload.get("action") != "stage_qualified_stock_recipe" or payload.get("confirm") is not True
            or type(payload.get("authorize_downloads")) is not bool
            or type(payload.get("role")) is not str or payload["role"] not in supported_roles
            or type(payload.get("expected_plan_sha256")) is not str
            or not _SHA.fullmatch(payload["expected_plan_sha256"])):
        return _hold("qualified_staging_request_invalid", 400)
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
        jobs = app.async_jobs
        token = jobs.try_begin_exclusive_resource_release()
        if type(token) is not str or not _RUN.fullmatch(token):
            return _hold("qualified_staging_resource_busy")
        if jobs.register_resource_release_worker(token, threading.current_thread()) is not True:
            return _hold("qualified_staging_resource_busy")
        if jobs.inference_actions_active() is not False or load_operational_mode(state) != mode:
            return _hold("qualified_staging_resource_busy")
        keys = app.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
        from .recipe_stock_staging import stage_local_qualified_stock_recipe

        # Complete transactional writes even if the client disconnects.
        dispatched = True
        result = stage_local_qualified_stock_recipe(
            state, payload["role"], expected_plan_sha256=payload["expected_plan_sha256"],
            artifact_store_root=paths[0], model_root=paths[1], runtime_root=paths[2],
            staging_authorized=True, downloads_authorized=payload["authorize_downloads"],
            artifact_paths=payload.get("artifact_paths"), selection_policy=payload.get("selection_policy"),
            trusted_public_keys=tuple(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else (),
        )
        return {"success": True, **result}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("qualified_staging_unconfirmed", 503, uncertain=dispatched)
    finally:
        if type(token) is str and _RUN.fullmatch(token) and jobs is not None:
            jobs.end_resource_release(token)
