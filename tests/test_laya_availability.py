from types import SimpleNamespace

from local_ai_hub.services import LocalAIServices
from local_ai_hub.service_delegation import ServiceDelegationMixin


def test_typed_decision_surface_does_not_require_a_neural_checkpoint():
    service = SimpleNamespace(config={"laya": {"enabled": True}},
                              laya_decision_evaluator=lambda *a, **k: None)
    assert LocalAIServices.laya_advisory_available(service)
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
