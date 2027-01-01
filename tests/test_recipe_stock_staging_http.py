from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from local_ai_hub.recipe_stock_staging_http import handle_qualified_stock_staging


def request(tmp_path):
    run = "a" * 32
    handler = SimpleNamespace(
        headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Request-ID": run},
        _authorization_actor="local", _loopback_client=lambda: True,
        _journal_request_id=run, _journal_finished=False,
    )
    payload = {
        "action": "stage_qualified_stock_recipe", "confirm": True, "run_id": run,
        "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        "role": "embedding", "expected_plan_sha256": "b" * 64,
        "artifact_store_root": str(tmp_path / "store"), "model_root": str(tmp_path / "models"),
        "runtime_root": str(tmp_path / "runtime"), "authorize_downloads": False,
    }
    return handler, payload


def test_staging_roles_follow_recipe_manifests(tmp_path, monkeypatch):
    from dataclasses import replace
    from local_ai_hub import selected_stock_packs as stock, http_server

    original = stock.RECIPE_MANIFESTS["gemma-cpu-short-4k"]
    added = replace(original, profile_id="test-role-profile", role="test-role")
    monkeypatch.setitem(stock.RECIPE_MANIFESTS, added.profile_id, added)
    handler, payload = request(tmp_path)
    monkeypatch.setattr(http_server, "APP", None)
    result = handle_qualified_stock_staging(handler, {**payload, "role": "test-role"})
    assert result["error_code"] == "qualified_staging_owner_unavailable"
    assert result["operation_not_started"]
    assert handle_qualified_stock_staging(handler, {**payload, "role": []})["status_code"] == 400


def test_staging_rejects_nonlocal_and_unjournaled_requests(tmp_path):
    handler, payload = request(tmp_path)
    handler.headers["Origin"] = "https://example.org"
    assert handle_qualified_stock_staging(handler, payload)["status_code"] == 403
    del handler.headers["Origin"]
    handler._journal_finished = True
    assert handle_qualified_stock_staging(handler, payload)["status_code"] == 400
    handler._journal_finished = False
    assert handle_qualified_stock_staging(handler, {**payload, "confirm": False})["status_code"] == 400
    assert handle_qualified_stock_staging(handler, {
        **payload, "valid_until": "2000-01-01T00:00:00+00:00",
    })["status_code"] == 400


@pytest.mark.parametrize("fail", [False, True])
def test_staging_dispatches_once_and_releases_owner(tmp_path, monkeypatch, fail):
    from local_ai_hub import http_server, operational_mode, recipe_stock_staging, state_paths

    handler, payload = request(tmp_path)
    events = []
    jobs = SimpleNamespace(
        try_begin_exclusive_resource_release=lambda: "c" * 32,
        register_resource_release_worker=lambda *_: True,
        inference_actions_active=lambda: False,
        end_resource_release=lambda token: events.append(("release", token)),
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _: SimpleNamespace(mode="active", degraded=False))

    def stage(state, role, **kwargs):
        events.append(("stage", kwargs))
        if fail:
            raise OSError("write outcome unknown")
        return {"status": "staged_pending_smoke", "stage_receipt_sha256": "d" * 64}

    monkeypatch.setattr(recipe_stock_staging, "stage_local_qualified_stock_recipe", stage)
    result = handle_qualified_stock_staging(handler, payload)
    assert len(events) == 2 and events[-1] == ("release", "c" * 32)
    assert events[0][1]["downloads_authorized"] is False
    assert events[0][1]["staging_authorized"] is True
    if fail:
        assert result["outcome_unknown"] is True
    else:
        assert result["success"] is True and result["status"] == "staged_pending_smoke"
