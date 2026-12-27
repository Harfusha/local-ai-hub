from urllib.parse import urlsplit

from local_ai_hub import client as client_module, mcp_server
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
from local_ai_hub.scheduler import AffinityScheduler
from tests.scheduler_fixture_support import fresh_gpu_resource
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_model_fallback_scope import _service


def test_admission_diagnostics_survive_http_and_mcp(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    from tests.test_mcp_execution_budget_contract import installed_features
    monkeypatch.setattr(mcp_server, "FEATURES", installed_features())
    service, dispatches = _service("small:1.5b", "fallback:local")
    attempts = []

    def prepare(model, **_kwargs):
        attempts.append(model)
        raise ModelPreparationAdmissionRejected({
            "state": "rejected", "reason": "basalt_model_pack_missing", "operation_not_started": True,
            "vram_budget_bytes": 16384, "vram_available_bytes": 8192, "vram_required_bytes": 12288,
        })

    service.runtime.prepare_model = prepare
    service.runtime.loaded_models = lambda: []
    service.runtime.loaded_model_details = lambda: []
    service.runtime.resource_status = fresh_gpu_resource
    service.scheduler = AffinityScheduler(service.runtime, {
        "scheduler": {"max_parallel": 1, "max_queue": 8, "max_loaded_models": 1},
        "preprocessing": {"idle_grace_seconds": 0, "model_switch_idle_seconds": 0},
        "models": {}, "model_execution": {},
    })
    monkeypatch.setattr(app.services, "assist", service.assist)
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
        "server": {"port": urlsplit(base_url).port},
    })
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        result = mcp_server.local_ai_task(
            action="assist", task_kind="classify", purpose="log_level", language="en",
            text="ERROR disk full", labels=["ERROR", "INFO"], model="small:1.5b", max_tokens=128,
        )
        assert result["success"] is False, result
        assert result.get("operation_not_started") is True, result
        assert result["last_admission_reason"] == "basalt_model_pack_missing", result
        assert result["last_admission_vram_budget_bytes"] == 16384, result
        assert result["last_admission_vram_available_bytes"] == 8192, result
        assert result["last_admission_vram_required_bytes"] == 12288, result
        assert attempts == ["small:1.5b"] and dispatches == []
    finally:
        client.close()
        service.scheduler.close()
