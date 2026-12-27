import pytest

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import set_operational_mode


@pytest.fixture(autouse=True)
def disable_accounting_recording(monkeypatch):
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)


@pytest.fixture(autouse=True)
def configured_local_inference_profile(monkeypatch):
    # The operating mode is an independent gate. A configured text route must
    # exist before testing deferral; the provider transport remains mocked.
    features = FeatureSet({
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high", "inventory_deferred": True},
        "ollama": {"enabled": True},
        "models": {"primary": "fixture:configured-text"},
        "automation": {"enabled": True},
    })
    assert features.complex_text_enabled and features.bounded_work_enabled
    assert {"delegate", "reason", "status"}.issubset(features.supported_task_actions())
    monkeypatch.setattr(mcp_server, "FEATURES", features)


def test_gaming_defers_mcp_inference_with_bounded_retry(tmp_path, monkeypatch):
    set_operational_mode(tmp_path, "gaming")
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: calls.append(args))

    result = mcp_server.local_ai_task(action="delegate", task="summarize")

    assert result["success"] is False
    assert result["terminal"] is False
    assert result["retryable"] is True
    assert result["operation_not_started"] is True
    assert result["outcome_unknown"] is False
    assert 0 < result["retry_after_seconds"] <= 10
    assert calls == []


def test_gaming_allows_cheap_artifact_read(tmp_path, monkeypatch):
    set_operational_mode(tmp_path, "gaming")
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: calls.append(args) or {"success": True, "artifacts": []})

    result = mcp_server.local_ai_artifact(action="list")

    assert result["success"] is True
    assert calls and calls[0][0] == "/api/artifact/list"


def test_maintenance_blocks_heavy_work_but_preserves_existing_job_status(tmp_path, monkeypatch):
    set_operational_mode(tmp_path, "maintenance")
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    calls = []

    def post(path, payload, **kwargs):
        # A previously queued accounting flush may arrive during this test.
        if path == "/api/telemetry/tool-accounting":
            return {"success": True}
        calls.append((path, payload))
        return {"success": True, "state": "completed", "job_id": payload["job_id"]}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)

    blocked = mcp_server.local_ai_task(action="reason", problem="do work")
    status = mcp_server.local_ai_task(action="status", job_id="existing-job")

    assert blocked["success"] is False
    assert blocked["terminal"] is False
    assert blocked["retryable"] is True
    assert blocked["operation_not_started"] is True
    assert blocked["outcome_unknown"] is False
    assert status["success"] is True
    assert status["state"] == "completed"
    assert calls == [("/api/async-jobs", {"action": "status", "job_id": "existing-job"})]


def test_unconfigured_text_route_is_terminal_in_active_mode(tmp_path, monkeypatch):
    set_operational_mode(tmp_path, "active")
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    features = FeatureSet({"hardware": {"profile": "high"}, "_hardware": {"profile": "high", "inventory_deferred": True}, "ollama": {"enabled": True}, "models": {}})
    assert not features.complex_text_enabled
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: calls.append(args))
    result = mcp_server.local_ai_task(action="reason", problem="do work")
    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert calls == []
