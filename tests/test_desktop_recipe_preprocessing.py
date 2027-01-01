import hashlib
import json
from types import SimpleNamespace

import pytest

from tools import desktop_dispatch_recipe_preprocessing as m


def request_file(root):
    data = {"comparison_id": "a" * 64, "hardware_sha256": "b" * 64, "memory_limit_mib": 8192,
            "arms": {}, "cases": [], "output_schema": {}, "stage_receipt_b64": "AA==",
            "stage_receipt_sha256": "c" * 64}
    path = root / "request.json"
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return {"action": "evaluate_cpu_preprocessing_recipes", "confirmed": True,
            "request_path": str(path), "request_sha256": hashlib.sha256(raw).hexdigest()}


def test_cuda_request_requires_explicit_device_and_budget(tmp_path):
    args = request_file(tmp_path)
    path = tmp_path / "request.json"
    data = json.loads(path.read_text())
    args["action"] = "evaluate_cuda_preprocessing_recipes"
    with pytest.raises(ValueError):
        m.prepare_request(args, root=tmp_path)
    data.update(gpu_identity="d" * 64, gpu_limit_mib=8192)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    args["request_sha256"] = hashlib.sha256(raw).hexdigest()
    payload = m.prepare_request(args, root=tmp_path)
    assert payload["action"] == args["action"] and payload["gpu_limit_mib"] == 8192
    assert payload["confirm"] is True


def test_embedding_request_requires_its_own_fields(tmp_path):
    data = {"comparison_id": "a" * 64, "hardware_sha256": "b" * 64, "memory_limit_mib": 8192,
            "arms": {}, "dataset_json": "{}", "quality_floor": 0.9, "stage_receipt_b64": "AA==",
            "stage_receipt_sha256": "c" * 64}
    path = tmp_path / "embedding.json"
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    args = {"action": "evaluate_cpu_embedding_recipes", "confirmed": True, "request_path": str(path),
            "request_sha256": hashlib.sha256(raw).hexdigest()}
    payload = m.prepare_request(args, root=tmp_path)
    assert payload["action"] == args["action"] and payload["confirm"] is True
    desktop_args = {**args, "action": "evaluate_cpu_preprocessing_recipes", "comparison_kind": "embedding"}
    assert m.prepare_request(desktop_args, root=tmp_path)["action"] == "evaluate_cpu_embedding_recipes"
    data.update(campaign_id="d" * 64, repetitions=3)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    campaign_args = {**desktop_args, "request_sha256": hashlib.sha256(raw).hexdigest()}
    with pytest.raises(ValueError, match="repeated campaign"):
        m.prepare_request(campaign_args, root=tmp_path)
    assert m.prepare_request({**campaign_args, "campaign_confirmed": True}, root=tmp_path)["repetitions"] == 3
    with pytest.raises(ValueError):
        m.prepare_request({**campaign_args, "campaign_confirmed": False}, root=tmp_path)
    with pytest.raises(ValueError):
        m.prepare_request({**desktop_args, "comparison_kind": "unknown"}, root=tmp_path)
    with pytest.raises(ValueError):
        m.prepare_request({**desktop_args, "action": "smoke_staged_cpu_preprocessing"}, root=tmp_path)
    with pytest.raises(ValueError):
        m.prepare_request({**args, "action": "evaluate_cpu_preprocessing_recipes"}, root=tmp_path)


def test_request_requires_confirmation_and_exact_file(tmp_path):
    args = request_file(tmp_path)
    payload = m.prepare_request(args, root=tmp_path)
    assert payload["confirm"] and len(payload["run_id"]) == 32
    with pytest.raises(ValueError):
        m.prepare_request({**args, "confirmed": False}, root=tmp_path)
    with pytest.raises(ValueError):
        m.prepare_request({**args, "request_sha256": "0" * 64}, root=tmp_path)
    with pytest.raises(ValueError):
        m.prepare_request(args, root=tmp_path / "missing")


def test_settings_action_must_match_reviewed_file(tmp_path):
    data = {"settings_action": "apply", "settings_request": {"expected_projection_sha256": "a" * 64}}
    raw = json.dumps(data).encode()
    path = tmp_path / "settings.json"
    path.write_bytes(raw)
    args = {"action": "apply_qualified_cpu_preprocessing_settings", "confirmed": True,
            "request_path": str(path), "request_sha256": hashlib.sha256(raw).hexdigest()}
    payload = m.prepare_request(args, root=tmp_path)
    assert payload["action"] == "qualified_cpu_preprocessing_settings"
    assert payload["settings_action"] == "apply"
    with pytest.raises(ValueError, match="does not match"):
        m.prepare_request({**args, "action": "preview_qualified_cpu_preprocessing_settings"}, root=tmp_path)


def test_desktop_routes_explicit_smoke_confirmation(monkeypatch):
    from tools.desktop_dispatch_models import dispatch_models

    monkeypatch.setattr(m, "dispatch_recipe_preprocessing", lambda control, args: (control, args))
    args = {"action": "smoke_staged_cpu_preprocessing", "confirmed": True,
            "request_path": "request.json", "request_sha256": "a" * 64}
    assert dispatch_models(None, "control", "model_manage", args) == ("control", args)
    with pytest.raises(ValueError):
        dispatch_models(None, "control", "model_manage", {**args, "confirmed": False})


@pytest.mark.parametrize(("action", "settings_action"), [
    ("preview_qualified_cuda_preprocessing_settings", "preview"),
    ("apply_qualified_cuda_preprocessing_settings", "apply"),
    ("rollback_qualified_cuda_preprocessing_settings", "rollback"),
])
def test_cuda_settings_desktop_gateway_preserves_explicit_action(tmp_path, monkeypatch, action, settings_action):
    from tools.desktop_dispatch_models import dispatch_models

    raw = json.dumps({"settings_action": settings_action, "settings_request": {}}).encode()
    path = tmp_path / "settings.json"
    path.write_bytes(raw)
    args = {"action": action, "confirmed": True, "request_path": str(path),
            "request_sha256": hashlib.sha256(raw).hexdigest()}
    monkeypatch.setattr(m, "dispatch_recipe_preprocessing", lambda control, request: m.prepare_request(request, root=tmp_path))
    payload = dispatch_models(None, "control", "model_manage", args)
    assert payload["action"] == "qualified_cuda_preprocessing_settings"
    assert payload["settings_action"] == settings_action and payload["confirm"] is True
    with pytest.raises(ValueError):
        dispatch_models(None, "control", "model_manage", {**args, "confirmed": False})


def test_cuda_smoke_desktop_requires_gpu_budget(tmp_path):
    path = tmp_path / "smoke.json"
    data = {"expected_plan_sha256": "a" * 64, "stage_receipt_sha256": "b" * 64, "memory_limit_mib": 4096}
    def write_request():
        raw = json.dumps(data).encode()
        path.write_bytes(raw)
        return {"action": "smoke_staged_cuda_preprocessing", "confirmed": True, "request_path": str(path),
                "request_sha256": hashlib.sha256(raw).hexdigest()}
    with pytest.raises(ValueError):
        m.prepare_request(write_request(), root=tmp_path)
    data.update(gpu_identity="c" * 64, gpu_limit_mib=3072)
    payload = m.prepare_request(write_request(), root=tmp_path)
    assert payload["action"] == "smoke_staged_cuda_preprocessing" and payload["gpu_limit_mib"] == 3072


def test_smoke_request_requires_its_own_pinned_fields(tmp_path):
    data = {"expected_plan_sha256": "a" * 64, "stage_receipt_sha256": "b" * 64, "memory_limit_mib": 4096}
    raw = json.dumps(data).encode()
    path = tmp_path / "smoke.json"
    path.write_bytes(raw)
    args = {"action": "smoke_staged_cpu_preprocessing", "confirmed": True,
            "request_path": str(path), "request_sha256": hashlib.sha256(raw).hexdigest()}
    payload = m.prepare_request(args, root=tmp_path)
    assert payload["action"] == args["action"] and payload["confirm"] is True
    assert payload["expected_plan_sha256"] == data["expected_plan_sha256"]
    with pytest.raises(ValueError):
        m.prepare_request({**args, "action": "evaluate_cpu_preprocessing_recipes"}, root=tmp_path)


def test_transport_uncertainty_never_retries(monkeypatch, tmp_path):
    args = request_file(tmp_path)
    prepare = m.prepare_request
    monkeypatch.setattr(m, "prepare_request", lambda args, **kw: prepare(args, root=tmp_path))
    events = []
    client = SimpleNamespace(_online=lambda **kw: True, _http_port=1234, agent="test",
                             close=lambda: events.append("client_closed"))
    class Connection:
        def __init__(self, *a, **kw):
            pass
        def request(self, method, path, body, headers):
            events.append("sent")
            assert headers["X-LocalAI-Cancel-On-Disconnect"] == "1"
            raise OSError("disconnected")
        def close(self):
            events.append("connection_closed")
    monkeypatch.setattr(m.http.client, "HTTPConnection", Connection)
    result = m.dispatch_recipe_preprocessing(SimpleNamespace(_client=lambda: client), args)
    assert result["outcome_unknown"] and result["do_not_retry"]
    assert events == ["sent", "connection_closed", "client_closed"]
