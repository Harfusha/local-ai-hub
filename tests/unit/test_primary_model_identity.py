from local_ai_hub.router import ModelRouter, benchmark_models
from local_ai_hub.agent_routing import RoutingEngine, RouteRequest


def test_primary_is_shared_by_foreground_strategies_but_not_auxiliary_routes():
    config = {"models": {"primary": "chosen", "fast_code": "old-fast", "heavy_code": "old-heavy",
                         "reasoning": "old-reasoning", "general": "old-general", "opencode": "old-code",
                         "background_code": "background", "draft_code": "draft",
                         "context_relevance_model": "relevance"}}
    config["models"].update({role: "chosen" for role in ("fast_code", "heavy_code", "reasoning", "general", "opencode")})
    router = ModelRouter(config)
    for role in ("primary", "fast_code", "heavy_code", "reasoning", "general", "opencode"):
        assert router.model_for_role(role) == "chosen"
    assert router.model_for_role("background_code") == "background"
    assert router.model_for_role("draft_code") == "draft"
    assert router.model_for_role("context_relevance_model") == "relevance"
    assert benchmark_models(config) == ["chosen"]


def test_agent_routing_uses_primary_identity():
    engine = RoutingEngine({"models": {"primary": "chosen"}})
    assert engine.select(RouteRequest(needs_model=True)).target == "chosen"


def test_explicit_foreground_role_remains_an_override():
    router = ModelRouter({"models": {"primary": "chosen", "fast_code": "explicit"}})
    assert router.model_for_role("fast_code") == "explicit"
    assert router.model_for_role("reasoning") == "chosen"
