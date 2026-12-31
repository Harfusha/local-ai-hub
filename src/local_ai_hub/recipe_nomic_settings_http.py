"""Local journaled settings operations for the owned Nomic CPU projection."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Any

from .recipe_preprocessing_http import _hold


def handle_nomic_settings(handler: Any, payload: Any) -> dict:
    from . import http_server as services
    from .recipe_stock_activation import rollback_qualified_nomic_cpu_config
    from .recipe_stock_activation_evidence import apply_owned_nomic_cpu_config
    from .state_paths import configured_state_dir

    headers = handler.headers
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or headers.get("X-LocalAI-Client") != "desktop"
            or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"
            or any(headers.get(k) for k in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("nomic_cpu_local_operator_required", 403)
    if (type(payload) is not dict or set(payload) != {
            "action", "confirm", "run_id", "valid_until", "settings_action", "settings_request"}
            or payload["action"] != "qualified_nomic_cpu_settings" or payload["confirm"] is not True):
        return _hold("nomic_cpu_confirmation_required", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("nomic_cpu_durable_request_required", 400)
    started = False
    try:
        now = datetime.now(timezone.utc)
        expiry = datetime.fromisoformat(payload["valid_until"].replace("Z", "+00:00"))
        if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
            return _hold("nomic_cpu_request_expired", 400)
        action, request = payload["settings_action"], payload["settings_request"]
        if type(request) is not dict:
            return _hold("nomic_cpu_request_invalid", 400)
        sha = lambda value: type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None
        if action == "apply":
            if (set(request) != {"qualified_version", "install_receipt_sha256", "expected_plan_sha256",
                                 "url", "expected_projection_sha256", "verify_local_files"}
                    or request["verify_local_files"] is not True
                    or not all(sha(request[k]) for k in ("qualified_version", "install_receipt_sha256",
                                                          "expected_plan_sha256", "expected_projection_sha256"))
                    or type(request["url"]) is not str or len(request["url"]) > 256):
                return _hold("nomic_cpu_request_invalid", 400)
        elif action == "rollback":
            if (set(request) != {"receipt", "expected_receipt_sha256"} or type(request["receipt"]) is not dict
                    or not sha(request["expected_receipt_sha256"])):
                return _hold("nomic_cpu_request_invalid", 400)
        else:
            return _hold("nomic_cpu_request_invalid", 400)
        app = services.APP
        if app is None or type(app.config.get("_config_path")) is not str:
            return _hold("nomic_cpu_owner_unavailable")
        path = Path(app.config["_config_path"])
        if action == "apply":
            state = configured_state_dir(app.config, create=False)
            keys = app.config.get("recipe_discovery", {}).get("trusted_public_keys", [])
            trusted = tuple(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else ()
            inputs = {k: v for k, v in request.items() if k != "verify_local_files"}
            started = True
            result = apply_owned_nomic_cpu_config(path, state, **inputs, trusted_public_keys=trusted,
                                                 settings_write_authorized=True)
        else:
            started = True
            revision = rollback_qualified_nomic_cpu_config(path, request["receipt"],
                expected_receipt_sha256=request["expected_receipt_sha256"], rollback_authorized=True)
            result = {"status": "settings_restored", "config_revision": revision, "runtime_active": False}
        return {"success": True, **result}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
        return _hold("nomic_cpu_settings_unconfirmed", 503, uncertain=started)
