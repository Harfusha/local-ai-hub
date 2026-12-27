from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
from local_ai_hub.scheduler import AffinityScheduler
from tests.scheduler_fixture_support import fresh_gpu_resource
from tests.test_model_fallback_scope import _service


def test_explicit_missing_pack_preserves_desktop_summary_fields():
    service, dispatches = _service("primary:local", "fallback:local")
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
    try:
        result = service._generate("primary:local", "Review supplied source.", "", 64, 0.0,
                                   source="review", route={"model_override": True}, priority=5, use_cache=False)
        assert result["success"] is False
        assert result["error_code"] == result["last_admission_reason"] == "basalt_model_pack_missing"
        assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
        assert result["last_admission_vram_budget_bytes"] == 16384
        assert result["last_admission_vram_available_bytes"] == 8192
        assert result["last_admission_vram_required_bytes"] == 12288
        from local_ai_hub.http_server import _api_result_http_response
        status, body = _api_result_http_response(result)
        assert status >= 400
        assert body["last_admission_vram_budget_bytes"] == 16384
        assert body["last_admission_vram_available_bytes"] == 8192
        assert body["last_admission_vram_required_bytes"] == 12288
        assert attempts == ["primary:local"] and dispatches == []
    finally:
        service.scheduler.close()
