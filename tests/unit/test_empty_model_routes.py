from local_ai_hub.features import FeatureSet
from local_ai_hub.router import ModelRouter
from local_ai_hub.service_generation import ServiceGenerationMixin


def test_explicit_empty_model_config_does_not_invent_a_model():
    router = ModelRouter({"models": {}})
    assert router.model_for_role("reasoning") == ""
    assert router.classify("Explain the result")["model"] == ""


def test_available_configured_role_is_still_used():
    router = ModelRouter({"models": {"reasoning": "configured-reasoner"}})
    assert router.model_for_role("fast_code") == "configured-reasoner"


def test_empty_route_fails_before_generation_or_resource_admission():
    service = ServiceGenerationMixin()
    service.config = {}
    result = service._generate("", "fixture", "", 16, 0.0, source="reason", priority=1)
    assert result["error_code"] == "model_unavailable"
    assert result["operation_not_started"] is True


def test_feature_status_uses_configured_text_roles():
    assert not FeatureSet({"models": {}}).has_any_model()
    features = FeatureSet({"models": {"reasoning": "configured-reasoner"}})
    assert features.has_any_model()
    assert "configured-reasoner" in features.cheapest_path_hint()


def test_missing_implicit_route_uses_configured_role_without_dispatch():
    from types import SimpleNamespace

    service = ServiceGenerationMixin()
    service.config = {}
    service.router = ModelRouter({"models": {"reasoning": "configured-reasoner"}})
    seen = []

    def profile(model, **kwargs):
        seen.append(model)
        raise ValueError("fixture stops before dispatch")

    service.model_policy = SimpleNamespace(profile=profile)
    result = service._generate("", "fixture", "", 16, 0.0, source="reason", priority=1)
    assert seen == ["configured-reasoner"]
    assert result["operation_not_started"]
    seen.clear()
    result = service._generate("", "fixture", "", 16, 0.0, source="reason", priority=1,
                               allow_model_fallback=False)
    assert result["error_code"] == "model_unavailable"
    assert not seen
