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


def test_primary_alone_exposes_text_without_inventing_background():
    features = FeatureSet({"models": {"primary": "chosen"}, "ollama": {"enabled": True}})
    assert features.tasks
    assert features.fast_model == features.reasoning_model == features.general_model == "chosen"
    assert features.background_model == ""


def test_missing_implicit_route_uses_configured_role_without_dispatch():
    from types import SimpleNamespace

    service = ServiceGenerationMixin()
    service.config = {}
    service.router = ModelRouter({"models": {"reasoning": "configured-reasoner"}})
    seen = []

    def profile(model, **kwargs):
        seen.append(model)
        raise ValueError("fixture stops before dispatch")

    service.model_policy = SimpleNamespace(profile=profile, resolve_task_strategy=lambda *_a, **_kw: "smart")
    result = service._generate("", "fixture", "", 16, 0.0, source="reason", priority=1)
    assert seen == ["configured-reasoner"]
    assert result["operation_not_started"]
    seen.clear()
    result = service._generate("", "fixture", "", 16, 0.0, source="reason", priority=1,
                               allow_model_fallback=False)
    assert result["error_code"] == "model_unavailable"
    assert not seen


def test_implicit_generation_honors_role_before_primary():
    from types import SimpleNamespace

    service = ServiceGenerationMixin()
    service.config = {}
    service.router = ModelRouter({"models": {"primary": "general-primary", "reasoning": "reasoner",
                                           "heavy_code": "reviewer", "fast_code": "fast"}})
    seen = []

    def profile(model, **kwargs):
        seen.append(model)
        raise ValueError("fixture stops before dispatch")

    service.model_policy = SimpleNamespace(profile=profile, resolve_task_strategy=lambda *_a, **_kw: "smart")
    for source in ("reason", "review", "code"):
        assert service._generate("", "fixture", "", 16, 0.0, source=source, priority=1)["operation_not_started"]
    assert seen == ["reasoner", "reviewer", "fast"]


def test_preprocessing_does_not_inherit_background_role():
    from local_ai_hub.preprocess_controls import PreprocessControlsMixin

    controls = PreprocessControlsMixin()
    controls.config = {"models": {"background_code": "background"}}
    assert controls._configured_preprocessing_model() == ""
    controls.config["preprocessing"] = {"model": "stock-preprocessor"}
    assert controls._configured_preprocessing_model() == "stock-preprocessor"


def test_specialized_implicit_routes_do_not_use_foreground_model():
    from types import SimpleNamespace

    service = ServiceGenerationMixin()
    service.config = {"models": {"context_relevance_model": "relevance"},
                      "preprocessing": {"model": "prepared"}}
    service.router = ModelRouter({"models": {"primary": "foreground"}})
    seen = []

    def profile(model, **kwargs):
        seen.append(model)
        raise ValueError("fixture stops before dispatch")

    service.model_policy = SimpleNamespace(profile=profile, resolve_task_strategy=lambda *_a, **_kw: "smart")
    for source in ("context-relevance", "preprocess:fixture"):
        result = service._generate("", "fixture", "", 16, 0.0, source=source, priority=1)
        assert result["operation_not_started"]
    assert seen == ["relevance", "prepared"]

    service.config = {"models": {"background_code": "configured-background"}}
    result = service._generate("", "fixture", "", 16, 0.0, source="preprocess:fixture", priority=1)
    assert result["error_code"] == "model_unavailable"

    service.config = {}
    for source in ("context-relevance", "preprocess:fixture"):
        result = service._generate("", "fixture", "", 16, 0.0, source=source, priority=1)
        assert result["error_code"] == "model_unavailable"
    assert seen == ["relevance", "prepared"]
