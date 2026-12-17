from types import SimpleNamespace

from local_ai_hub.services import LocalAIServices
from local_ai_hub.service_delegation import ServiceDelegationMixin
from local_ai_hub.trained_models import TRAINED_MODEL_FILES


def test_laya_availability_accepts_unpinned_local_and_known_hf(tmp_path):
    service = SimpleNamespace(config={"laya": {"enabled": True, "runtime": {}}},
                              laya_decision_evaluator=lambda *a, **k: None)
    runtime = service.config["laya"]["runtime"]
    runtime["checkpoint_path"] = str(tmp_path)
    assert LocalAIServices.laya_advisory_available(service)
    runtime["revision"] = "different"
    assert not LocalAIServices.laya_advisory_available(service)
    runtime.clear()
    runtime["hf_repo_id"] = next(iter(TRAINED_MODEL_FILES))
    assert LocalAIServices.laya_advisory_available(service)
    runtime["hf_revision"] = "invalid"
    assert not LocalAIServices.laya_advisory_available(service)
    runtime.pop("hf_revision")
    service.laya_decision_evaluator = None
    assert not LocalAIServices.laya_advisory_available(service)


def test_disabled_laya_does_not_collect_context_or_probe_routes(tmp_path):
    def unexpected(*args, **kwargs):
        raise AssertionError("disabled advisory must not probe")
    service = SimpleNamespace(laya_advisory_available=lambda: False,
                              _available_laya_model_route_options=unexpected,
                              evaluate_laya_advisory=unexpected, _hybrid_context=unexpected)
    assert ServiceDelegationMixin._request_laya_model_route(
        service, {"root": str(tmp_path)}, {"task_type": "code"}, "task", ""
    ) is None
