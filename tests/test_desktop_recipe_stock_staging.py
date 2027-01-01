import hashlib
import json

import pytest

from tools import desktop_dispatch_recipe_staging as staging


def request_file(root, **changes):
    data = {"role": "embedding", "expected_plan_sha256": "a" * 64,
            "artifact_store_root": str(root / "store"), "model_root": str(root / "models"),
            "runtime_root": str(root / "runtime")}
    data.update(changes)
    path = root / "request.json"
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return {"confirmed": True, "downloads_confirmed": False, "request_path": str(path),
            "request_sha256": hashlib.sha256(raw).hexdigest()}


def test_staging_request_binds_confirmation_and_digest(tmp_path):
    args = request_file(tmp_path)
    payload = staging.prepare_request(args, root=tmp_path)
    assert payload["action"] == "stage_qualified_stock_recipe"
    assert payload["authorize_downloads"] is False
    assert len(payload["run_id"]) == 32
    assert staging.prepare_request({**args, "downloads_confirmed": True}, root=tmp_path)["authorize_downloads"]
    for override in ({"confirmed": False}, {"request_sha256": "b" * 64}, {"downloads_confirmed": 1}):
        with pytest.raises(ValueError):
            staging.prepare_request({**args, **override}, root=tmp_path)
    with pytest.raises(ValueError):
        staging.prepare_request(args, root=tmp_path / "elsewhere")


def test_combined_preparation_requires_explicit_smoke_and_budget(tmp_path):
    args = request_file(tmp_path)
    prepared = staging.prepare_request({**args, "smoke_confirmed": True, "memory_limit_mib": 1024}, root=tmp_path)
    assert prepared["action"] == "prepare_qualified_stock_recipe" and prepared["authorize_smoke"] is True
    assert prepared["authorize_downloads"] is False
    for extra in ({"smoke_confirmed": True}, {"memory_limit_mib": 1024},
                  {"smoke_confirmed": True, "memory_limit_mib": True},
                  {"smoke_confirmed": False, "vram_budget_mib": 1024}):
        with pytest.raises(ValueError):
            staging.prepare_request({**args, **extra}, root=tmp_path)
    preprocessing = staging.prepare_request({**request_file(tmp_path, role="preprocessing"),
                                            "smoke_confirmed": True, "memory_limit_mib": 1024}, root=tmp_path)
    assert preprocessing["action"] == "prepare_qualified_stock_recipe" and preprocessing["authorize_smoke"]


def test_settings_write_requires_explicit_revision_and_preprocessing(tmp_path):
    args = {**request_file(tmp_path, role="preprocessing"), "smoke_confirmed": True,
            "memory_limit_mib": 1024, "settings_confirmed": True, "expected_config_revision": "b" * 64}
    payload = staging.prepare_request(args, root=tmp_path)
    assert payload["authorize_settings_write"] is True and payload["expected_config_revision"] == "b" * 64
    for changes in ({"settings_confirmed": False}, {"expected_config_revision": "bad"},
                    {"smoke_confirmed": False}):
        with pytest.raises(ValueError):
            staging.prepare_request({**args, **changes}, root=tmp_path)
    args = {**args, **request_file(tmp_path, role="embedding")}
    with pytest.raises(ValueError):
        staging.prepare_request(args, root=tmp_path)


def test_staging_rejects_embedded_authorization_and_unknown_role(tmp_path):
    for changes in ({"authorize_downloads": True}, {"role": "unknown"}, {"expected_plan_sha256": "bad"}):
        with pytest.raises(ValueError):
            staging.prepare_request(request_file(tmp_path, **changes), root=tmp_path)


def test_desktop_model_manage_routes_stock_preparation(monkeypatch):
    from tools import desktop_dispatch_models as models
    from tools import desktop_dispatch_recipe_staging as staging

    calls = []
    monkeypatch.setattr(staging, "dispatch_recipe_staging",
                        lambda control, args: calls.append((control, args)) or {"success": True})
    args = {"action": "prepare_qualified_stock_recipe", "confirmed": True,
            "downloads_confirmed": False, "smoke_confirmed": True, "memory_limit_mib": 1024}
    assert models.dispatch_models(None, "control", "model_manage", args)["success"]
    assert calls == [("control", {key: value for key, value in args.items() if key != "action"})]
    with pytest.raises(ValueError, match="confirmation"):
        models.dispatch_models(None, "control", "model_manage", {**args, "confirmed": False})


def test_staging_dispatch_never_retries_uncertain_request(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(staging, "prepare_request", lambda *a, **k: {"run_id": "a" * 32})
    def send(control, payload):
        calls.append(payload)
        return {"success": False, "outcome_unknown": True, "do_not_retry": True,
                "error_code": "recipe_cpu_transport_unconfirmed"}
    monkeypatch.setattr(staging, "send_recipe_request", send)
    result = staging.dispatch_recipe_staging(None, {})
    assert len(calls) == 1 and result["outcome_unknown"] and result["do_not_retry"]
    assert result["error_code"] == "recipe_staging_transport_unconfirmed"
