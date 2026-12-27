import pytest

from local_ai_hub.ollama_subagents import OllamaSubagentCatalog


@pytest.mark.parametrize(("requested", "installed"), [
    ("model", "model:latest"),
    ("model:latest", "model"),
    ("registry:5000/team/model", "registry:5000/team/model:latest"),
])
def test_profile_uses_installed_latest_alias_without_fallback(requested, installed):
    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "models": {"fast_code": "fallback"},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": requested},
        }},
    })
    profile = catalog.resolve("qwen-explorer", {installed, "fallback"})
    assert profile.model == installed
    assert profile.declared_model == requested
    assert not profile.model_fallback
    assert not profile.model_fallback_reason


def test_profile_fallback_resolves_default_alias_without_equating_other_tags():
    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "resilience": {"model_fallbacks": {"model:custom": ["fallback"]}},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": "model:custom"},
        }},
    })
    profile = catalog.resolve("qwen-explorer", {"model:latest", "fallback:latest"})
    assert profile.model == "fallback:latest"
    assert profile.model_fallback
    assert profile.model_fallback_reason == "declared_model_unavailable"


@pytest.mark.parametrize("config", [
    {"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}},
    {"ollama": {"enabled": True}, "llama_cpp": {"managed_with_ollama": True, "mode": "on", "backend": "cuda", "managed_model_logical": "model:latest"}},
])
def test_non_ollama_and_mixed_routes_keep_exact_model_identity(config):
    catalog = OllamaSubagentCatalog({
        **config,
        "models": {"fast_code": "fallback"},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": "model"},
        }},
    })
    profile = catalog.resolve("qwen-explorer", {"model:latest"})
    assert profile.model == "model"
    assert profile.model_fallback_reason == "declared_model_unavailable_no_fallback"


def test_mixed_route_resolves_unrelated_ollama_alias():
    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "llama_cpp": {"managed_with_ollama": True, "managed_model_logical": "llama"},
        "models": {"fast_code": "fallback"},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": "model"},
        }},
    })
    profile = catalog.resolve("qwen-explorer", {"model:latest"})
    assert profile.model == "model:latest"
    assert not profile.model_fallback


def test_mixed_managed_profile_is_dispatched_to_its_own_provider():
    from types import SimpleNamespace
    from local_ai_hub.tool_agent import ToolAwareLocalAgent

    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "llama_cpp": {"managed_with_ollama": True, "mode": "on", "backend": "cuda",
                      "managed_model_logical": "managed"},
        "models": {"fast_code": "fallback"},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": "managed"},
        }},
    })
    agent = object.__new__(ToolAwareLocalAgent)
    agent.profile_catalog = catalog
    inventory_calls = []
    agent.services = SimpleNamespace(runtime=SimpleNamespace(installed_models=lambda: inventory_calls.append(True) or ["fallback"]))
    calls = []

    def run(model, *args, **kwargs):
        calls.append(model)
        return {"success": True, "text": "synthetic"}

    agent.run = run
    result = agent.run_profile("qwen-explorer", "inspect", "synthetic-root")
    assert calls == ["managed"]
    assert inventory_calls == []
    assert result["success"] is True
    assert not result["model_fallback"]


def test_missing_profile_can_use_explicit_managed_fallback_without_ollama_listing():
    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "llama_cpp": {"managed_with_ollama": True, "mode": "on", "backend": "cuda",
                      "managed_model_logical": "managed"},
        "resilience": {"model_fallbacks": {"missing": ["managed"]}},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": "missing"},
        }},
    })
    profile = catalog.resolve("qwen-explorer", {"other"})
    assert profile.model == "managed"
    assert profile.model_fallback
    assert profile.model_fallback_reason == "declared_model_unavailable"
def test_explicit_override_works_with_empty_profile_model():
    from types import SimpleNamespace
    from local_ai_hub.ollama_subagents import OllamaSubagentCatalog

    catalog = OllamaSubagentCatalog({"ollama_subagents": {"profiles": {"qwen-explorer": {"model": ""}}}})
    runtime = SimpleNamespace(installed_models=lambda: ["explicit"])
    profile, _ = catalog.resolve_for_runtime("qwen-explorer", runtime, model_override="explicit")
    assert profile.model == "explicit" and not profile.model_fallback

def test_profile_default_uses_primary_before_legacy_fast():
    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True}, "models": {"primary": "primary", "fast_code": "legacy"},
        "ollama_subagents": {"enabled": True, "profiles": {"qwen-explorer": {}}},
    })
    assert catalog.resolve("qwen-explorer").model == "primary"
