"""Local, journaled operator access to qualified preprocessing settings."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from typing import Any

from .recipe_preprocessing_http import _hold


def handle_preprocessing_settings(handler: Any, payload: Any) -> dict:
    from . import http_server as services
    from .state_paths import configured_state_dir
    from .recipe_preprocessing_activation import (
        apply_preprocessing_activation, preview_preprocessing_activation, rollback_preprocessing_activation,
    )

    headers = handler.headers
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or headers.get("X-LocalAI-Client") != "desktop"
            or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("recipe_cpu_local_operator_required", 403)
    if (type(payload) is not dict or set(payload) != {
            "action", "confirm", "run_id", "valid_until", "settings_action", "settings_request"}
            or payload["action"] not in {"qualified_cpu_preprocessing_settings", "qualified_cuda_preprocessing_settings"}
            or payload["confirm"] is not True):
        return _hold("recipe_cpu_explicit_confirmation_required", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("recipe_cpu_durable_request_required", 400)
    started = False
    try:
        now = datetime.now(timezone.utc)
        expiry = datetime.fromisoformat(payload["valid_until"].replace("Z", "+00:00"))
        if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
            return _hold("recipe_cpu_expiry_invalid", 400)
        action, request = payload["settings_action"], payload["settings_request"]
        fields = {"expected_plan_sha256", "install_receipt_sha256", "memory_limit_mib"}
        if (type(request) is not dict or len(json.dumps(request, allow_nan=False).encode()) > 65536
                or action not in ("preview", "apply", "rollback")):
            return _hold("recipe_cpu_settings_request_invalid", 400)
        if action == "rollback":
            if set(request) != {"receipt"} or type(request["receipt"]) is not dict:
                return _hold("recipe_cpu_settings_request_invalid", 400)
        else:
            required = fields | ({"expected_projection_sha256"} if action == "apply" else set())
            if (not required <= set(request) or set(request) - required - {"selection_policy"}
                    or ("selection_policy" in request and type(request["selection_policy"]) is not dict)
                    or type(request["memory_limit_mib"]) is not int
                    or not 512 <= request["memory_limit_mib"] <= 65536
                    or any(type(request[k]) is not str or re.fullmatch(r"[a-f0-9]{64}", request[k]) is None
                           for k in required - {"memory_limit_mib"})):
                return _hold("recipe_cpu_settings_request_invalid", 400)
        app = services.APP
        if app is None or type(app.config.get("_config_path")) is not str:
            return _hold("recipe_cpu_owner_unavailable")
        config_path = Path(app.config["_config_path"])
        state = configured_state_dir(app.config, create=False)
        keys = app.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
        trusted = tuple(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else ()
        device = "cuda" if payload["action"] == "qualified_cuda_preprocessing_settings" else "cpu"
        if action == "preview":
            result = preview_preprocessing_activation(config_path, state, **request, trusted_public_keys=trusted, device=device)
        elif action == "apply":
            started = True
            result = apply_preprocessing_activation(config_path, state, **request, trusted_public_keys=trusted,
                                                     settings_write_authorized=True, device=device)
        else:
            started = True
            result = rollback_preprocessing_activation(config_path, request["receipt"], settings_write_authorized=True)
        if action in ("apply", "rollback"):
            worker = getattr(app, "background_gpu", None)
            if worker is not None:
                worker.request_qualified_cpu_reload()
        return {"success": True, **result}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("recipe_cpu_settings_unconfirmed", 503, uncertain=started)
