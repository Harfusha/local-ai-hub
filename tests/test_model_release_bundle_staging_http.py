from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from local_ai_hub.model_release_bundle_staging_http import handle_model_release_bundle_staging


def request():
    run = "a" * 32
    handler = SimpleNamespace(
        headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Request-ID": run},
        _authorization_actor="local", _loopback_client=lambda: True,
        _journal_request_id=run, _journal_finished=False,
    )
    payload = {
        "action": "stage_model_release_bundle", "confirm": True, "run_id": run,
        "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        "manifest_path": "C:/AI/models/releases/manifest.json", "manifest_sha256": "b" * 64,
        "source_locations": {"model.bin": "C:/AI/models/releases/model.bin"},
        "artifact_store_root": "C:/AI/models/cas",
    }
    return handler, payload


def test_staging_requires_local_confirmed_journaled_request():
    handler, payload = request()
    handler.headers["Origin"] = "https://example.org"
    assert handle_model_release_bundle_staging(handler, payload)["status_code"] == 403
    del handler.headers["Origin"]
    handler._journal_finished = True
    assert handle_model_release_bundle_staging(handler, payload)["status_code"] == 400
    handler._journal_finished = False
    assert handle_model_release_bundle_staging(handler, {**payload, "confirm": False})["status_code"] == 400


def test_staging_rejects_bad_expiry_and_unknown_fields():
    handler, payload = request()
    expired = {**payload, "valid_until": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}
    assert handle_model_release_bundle_staging(handler, expired)["error_code"] == "model_bundle_staging_expiry_invalid"
    assert handle_model_release_bundle_staging(handler, {**payload, "authorize_downloads": True})["status_code"] == 400


def test_staging_calls_local_cas_helper_without_qualification_or_activation(monkeypatch):
    from local_ai_hub import model_release_bundle_staging

    handler, payload = request()
    calls = []
    result = {
        "status": "content_verified_pending_local_qualification", "qualification_verified": False,
        "activation_allowed": False,
    }
    monkeypatch.setattr(model_release_bundle_staging, "stage_model_release_bundle_from_paths",
                        lambda **kwargs: calls.append(kwargs) or result)
    assert handle_model_release_bundle_staging(handler, payload) is result
    assert calls == [{
        "manifest_path": payload["manifest_path"], "manifest_sha256": payload["manifest_sha256"],
        "source_locations": payload["source_locations"], "artifact_store_root": payload["artifact_store_root"],
        "staging_authorized": True,
    }]
