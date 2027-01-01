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


def test_bundle_stage_route_uses_current_config_and_existing_stage_owner(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import (
        http_server, model_release_bundle, model_release_bundle_staging,
        model_release_bundle_stock_adapter, operational_mode, state_paths,
    )

    handler, payload = request(tmp_path)
    payload.update(
        action="stage_bundle_qualified_stock_recipe", role="preprocessing",
        bundle_manifest_path=str(tmp_path / "bundle.json"),
        bundle_manifest_sha256="c" * 64, bundle_preset_id="preprocess-preset",
    )
    route = {
        "model_filename": "preprocess.gguf", "model_sha256": "a" * 64,
        "context_length": 2048,
    }
    app_config = {
        "recipe_discovery": {"trusted_public_keys": []},
        "preprocessing": {"model": "model-1"},
        "llama_cpp": {"mode": "on", "models": {"model-1": route}},
    }

    class Jobs:
        def try_begin_exclusive_resource_release(self):
            return "d" * 32

        def register_resource_release_worker(self, token, worker):
            return token == "d" * 32

        def inference_actions_active(self):
            return False

        def end_resource_release(self, token):
            return None

    app = SimpleNamespace(config=app_config, async_jobs=Jobs())
    preset = SimpleNamespace(preset_id="preprocess-preset", model="model-1", role="preprocessing")
    bundle = model_release_bundle.ModelReleaseBundle("c" * 64, "test-release", (), (), (preset,))
    mode = SimpleNamespace(degraded=False, mode="active")
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda config, create=False: tmp_path / "state")
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda state: mode)
    monkeypatch.setattr(model_release_bundle_staging, "load_local_model_release_bundle", lambda **kwargs: bundle)
    monkeypatch.setattr(model_release_bundle, "current_hardware_fingerprint", lambda config: "e" * 64)
    called = {}

    def stage(*args, **kwargs):
        called.update(kwargs)
        return {"stage_receipt": {"stage_id": "stage-1"}, "activation_allowed": False}

    monkeypatch.setattr(model_release_bundle_stock_adapter, "stage_bound_preprocessing_bundle", stage)
    result = handle_qualified_stock_staging(handler, payload)

    assert result["success"] is True, result
    assert result["activation_allowed"] is False
    assert called["current_route"] is route
    assert called["hardware_fingerprint"] == "e" * 64
    assert called["expected_plan_sha256"] == payload["expected_plan_sha256"]


def test_preparation_requires_separate_smoke_consent_and_idle_resources(tmp_path, monkeypatch):
    from pathlib import Path
    from local_ai_hub import http_server, operational_mode, state_paths

    handler, payload = request(tmp_path)
    payload.update(action="prepare_qualified_stock_recipe", authorize_smoke=True, memory_limit_mib=1024,
                   model_root="C:/AI/models", runtime_root=str(tmp_path / "runtime"))
    assert handle_qualified_stock_staging(handler, {**payload, "authorize_smoke": False})["status_code"] == 400
    assert handle_qualified_stock_staging(handler, {**payload, "authorize_settings_write": True,
                                                    "expected_config_revision": "b" * 64})["status_code"] == 400
    assert handle_qualified_stock_staging(handler, {**payload, "memory_limit_mib": True})["status_code"] == 400
    releases = []
    jobs = SimpleNamespace(try_begin_exclusive_resource_release=lambda: "c" * 32,
                           register_resource_release_worker=lambda *a: True,
                           end_resource_release=lambda token: releases.append(token),
                           inference_actions_active=lambda: False,
                           stats=lambda: {"counts": {}, "counts_truncated": False})
    scheduler = SimpleNamespace(status=lambda: {"inflight": 1})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    result = handle_qualified_stock_staging(handler, payload)
    assert result["error_code"] == "qualified_staging_resource_busy" and releases == ["c" * 32]


def test_setup_client_cannot_prepare_without_exact_intent(tmp_path, monkeypatch):
    from local_ai_hub import http_server, operational_mode, state_paths

    handler, payload = request(tmp_path)
    handler.headers["X-LocalAI-Client"] = "setup"
    payload.update(action="prepare_qualified_stock_recipe", role="preprocessing", authorize_smoke=True,
                   memory_limit_mib=1024, authorize_settings_write=True, expected_config_revision="c" * 64,
                   runtime_root=str(tmp_path / "runtime"))
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={
        "recipe_discovery": {"prepare_on_setup": True, "setup_memory_limit_mib": 1024}}))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _: SimpleNamespace(mode="active", degraded=False))
    result = handle_qualified_stock_staging(handler, payload)
    assert result["status_code"] == 403
    assert result["error_code"] == "qualified_setup_preparation_not_authorized"
    assert not (tmp_path / "recipe-setup-intents").exists()


def test_setup_embedding_smoke_requires_role_intent_and_cannot_write_settings(tmp_path, monkeypatch):
    from local_ai_hub import http_server, operational_mode, state_paths, recipe_stock_setup

    handler, payload = request(tmp_path)
    handler.headers["X-LocalAI-Client"] = "setup"
    payload.update(action="prepare_qualified_stock_recipe", role="embedding", authorize_smoke=True,
                   memory_limit_mib=1024, runtime_root=str(tmp_path / "runtime"))
    jobs = SimpleNamespace(try_begin_exclusive_resource_release=lambda: "c" * 32,
                           register_resource_release_worker=lambda *a: True,
                           end_resource_release=lambda token: None, inference_actions_active=lambda: False,
                           stats=lambda: {"counts": {}, "counts_truncated": False})
    scheduler = SimpleNamespace(status=lambda: {"inflight": 1})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    claims = []
    monkeypatch.setattr(recipe_stock_setup, "claim_setup_preparation",
                        lambda state, config, body: claims.append(body["role"]) or True)
    assert handle_qualified_stock_staging(handler, payload)["error_code"] == "qualified_staging_resource_busy"
    assert claims == ["embedding"]
    result = handle_qualified_stock_staging(handler, {**payload, "authorize_settings_write": True,
                                                     "expected_config_revision": "a" * 64})
    assert result["status_code"] == 400 and claims == ["embedding"]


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
