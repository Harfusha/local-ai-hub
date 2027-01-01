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


def test_staging_rejects_embedded_authorization_and_unknown_role(tmp_path):
    for changes in ({"authorize_downloads": True}, {"role": "unknown"}, {"expected_plan_sha256": "bad"}):
        with pytest.raises(ValueError):
            staging.prepare_request(request_file(tmp_path, **changes), root=tmp_path)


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
