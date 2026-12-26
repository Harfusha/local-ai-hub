from types import SimpleNamespace

from local_ai_hub.services import LocalAIServices


def test_residency_does_not_replace_selected_model_by_default():
    service = SimpleNamespace(config={"models": {"fast_code": "small", "heavy_code": "large"}})
    route = {"task_type": "code", "model": "small", "complexity_score": 0}
    assert LocalAIServices._resident_optimize(service, route, "auto", "auto") is route
