import pytest

from local_ai_hub.router import ModelRouter


@pytest.mark.parametrize("task_type", ["code", "review", "reasoning", "general", "extract"])
def test_explicit_foreground_roles_override_primary_default(task_type):
    router = ModelRouter({"models": {"primary": "main", "fast_code": "draft",
                                     "heavy_code": "other", "reasoning": "reasoner"}})
    for depth in ("fast", "heavy"):
        route = router.classify("Inspect this task", task_type=task_type, complexity=depth)
        expected = {"code": "draft", "review": "other", "reasoning": "reasoner",
                    "general": "main", "extract": "main"}
        assert route["model"] == expected[task_type]
        assert router.apply_model_override(route, "draft")["model"] == "draft"


def test_explicit_role_lookup_remains_available():
    router = ModelRouter({"models": {"primary": "main", "draft_code": "draft"}})
    assert router.model_for_role("draft_code") == "draft"


@pytest.mark.parametrize("task_type", ["code", "review", "reasoning", "general", "extract"])
def test_primary_supplies_unconfigured_foreground_roles(task_type):
    router = ModelRouter({"models": {"primary": "main"}})
    assert router.classify("Inspect this task", task_type=task_type)["model"] == "main"


def test_direct_generation_uses_primary_and_respects_project_role():
    from local_ai_hub.model_policy import ModelExecutionPolicy
    from tests.test_model_fallback_scope import _service

    service, calls = _service("main", "other", fail_requested=False)
    service.config["models"]["primary"] = "main"
    service.router = ModelRouter(service.config)
    service.model_policy = ModelExecutionPolicy(service.config)
    result = service._generate("", "Inspect source.", "", 64, 0.0, source="review", priority=1, use_cache=False)
    assert result["success"] and calls == ["main"]
    calls.clear()
    result = service._generate("", "Inspect source.", "", 64, 0.0, source="review",
                               project_role="reasoning", priority=1, use_cache=False)
    assert result["success"] and calls == ["other"]
