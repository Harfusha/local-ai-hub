"""Desktop-local, journaled staging for pinned model release bundles."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any

from .recipe_preprocessing_http import _hold

_RUN = re.compile(r"[a-f0-9]{32}\Z")
_SHA = re.compile(r"[a-f0-9]{64}\Z")


def handle_model_release_bundle_staging(handler: Any, payload: Any) -> dict:
    headers = handler.headers
    client = headers.get("X-LocalAI-Client")
    if (getattr(handler, "_authorization_actor", None) != "local" or not handler._loopback_client()
            or client not in ("desktop", "setup")
            or any(headers.get(key) for key in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
        return _hold("model_bundle_staging_local_operator_required", 403)

    required = {"action", "confirm", "run_id", "valid_until", "manifest_path", "manifest_sha256",
                "source_locations", "artifact_store_root"}
    if (type(payload) is not dict or set(payload) != required
            or payload.get("action") != "stage_model_release_bundle" or payload.get("confirm") is not True):
        return _hold("model_bundle_staging_request_invalid", 400)
    run_id = payload["run_id"]
    if (type(run_id) is not str or not _RUN.fullmatch(run_id)
            or headers.get("X-LocalAI-Request-ID") != run_id
            or getattr(handler, "_journal_request_id", None) != run_id
            or getattr(handler, "_journal_finished", True) is not False):
        return _hold("model_bundle_staging_durable_request_required", 400)
    try:
        expiry = datetime.fromisoformat(payload["valid_until"])
        now = datetime.now(timezone.utc)
        if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
            return _hold("model_bundle_staging_expiry_invalid", 400)
    except (AttributeError, TypeError, ValueError):
        return _hold("model_bundle_staging_expiry_invalid", 400)

    if (type(payload["manifest_path"]) is not str or not payload["manifest_path"]
            or "\x00" in payload["manifest_path"]
            or type(payload["artifact_store_root"]) is not str or not payload["artifact_store_root"]
            or "\x00" in payload["artifact_store_root"]
            or type(payload["manifest_sha256"]) is not str or not _SHA.fullmatch(payload["manifest_sha256"])
            or type(payload["source_locations"]) is not dict or len(payload["source_locations"]) > 64
            or any(type(name) is not str or type(path) is not str or not path or "\x00" in path
                   for name, path in payload["source_locations"].items())):
        return _hold("model_bundle_staging_request_invalid", 400)

    try:
        from .model_release_bundle_staging import stage_model_release_bundle_from_paths

        return stage_model_release_bundle_from_paths(
            manifest_path=payload["manifest_path"], manifest_sha256=payload["manifest_sha256"],
            source_locations=payload["source_locations"], artifact_store_root=payload["artifact_store_root"],
            staging_authorized=True,
        )
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        return _hold(str(exc) or "model_bundle_stage_failed", 400)
