from types import SimpleNamespace

import pytest

from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.services import LocalAIServices, configured_model_fallback_limit
from local_ai_hub.preprocess_controls import PreprocessControlsMixin


def test_roles_do_not_authorize_model_substitution():
    service = SimpleNamespace(config={"models": {"heavy_code": "heavy", "reasoning": "reason",
                                                "fast_code": "fast", "general": "general"}})
    assert LocalAIServices._fallback_models(service, "heavy") == []


@pytest.mark.parametrize("limit,expected", [(1, ""), (0, "basalt:fixture"), (True, "basalt:fixture"),
                                            ("1", "basalt:fixture"), (None, "basalt:fixture")])
def test_warm_preprocessing_uses_the_shared_fallback_limit(monkeypatch, limit, expected):
    from local_ai_hub import basalt_routes

    monkeypatch.setattr(basalt_routes, "configured_basalt_model_ids", lambda *_args, **_kwargs: {"basalt:fixture"})
    controls = PreprocessControlsMixin()
    controls.cfg = {"model": "primary", "draft_model": "draft", "cascade_enabled": True,
                    "compact_semantic": True, "warm_basalt_model": "basalt:fixture"}
    controls.config = {"preprocessing": controls.cfg, "resilience": {"max_model_fallbacks": limit}}
    assert controls._warm_file_card_model() == expected


@pytest.mark.parametrize("limit,expected", [(1, True), (0, False), (16, False), (True, False), ("1", False)])
def test_subagent_uses_shared_fallback_limit(limit, expected):
    from local_ai_hub.ollama_subagents import OllamaSubagentCatalog

    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "ollama_subagents": {"enabled": True, "profiles": {"qwen-explorer": {"model": "missing"}}},
        "resilience": {"max_model_fallbacks": limit, "model_fallbacks": {"missing": ["backup"]}},
    })
    assert catalog.resolve("qwen-explorer", {"backup"}).model_fallback is expected


def test_invalid_candidates_do_not_consume_subagent_fallback_limit(monkeypatch):
    from local_ai_hub.ollama_subagents import OllamaSubagentCatalog

    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    catalog = OllamaSubagentCatalog({
        "ollama": {"enabled": True},
        "ollama_subagents": {"enabled": True, "profiles": {"qwen-explorer": {"model": "missing"}}},
        "resilience": {"max_model_fallbacks": 1,
                       "model_fallbacks": {"missing": ["missing", " backup", "qwen2.5-coder:3b", "backup"]}},
    })
    assert catalog.resolve("qwen-explorer", {"backup"}).model == "backup"


def test_explicit_fallbacks_are_ordered_bounded_and_deduplicated():
    service = SimpleNamespace(config={"models": {"primary": "heavy"}, "resilience": {
        "max_model_fallbacks": 2, "model_fallbacks": {"heavy": ["heavy", " fast", "fast", "fast", "other", "last"]}}})
    assert LocalAIServices._fallback_models(service, "heavy") == ["fast", "other"]


@pytest.mark.parametrize("resilience,expected", [
    ({}, 2),
    ({"model_fallback_enabled": True, "max_model_fallbacks": 3}, 3),
    ({"model_fallback_enabled": False, "max_model_fallbacks": 3}, 0),
    ({"model_fallback_enabled": "false", "max_model_fallbacks": 3}, 0),
    ({"model_fallback_enabled": 1, "max_model_fallbacks": 3}, 0),
    ({"model_fallback_enabled": True, "max_model_fallbacks": True}, 0),
    ({"model_fallback_enabled": True, "max_model_fallbacks": "2"}, 0),
    ({"model_fallback_enabled": True, "max_model_fallbacks": 16}, 0),
])
def test_shared_fallback_limit_is_strict_for_preprocessing_and_generation(resilience, expected):
    assert configured_model_fallback_limit({"resilience": resilience}) == expected


def test_preprocessing_and_disabled_fallback_remain_separate():
    service = SimpleNamespace(config={
        "models": {"heavy_code": "heavy", "fast_code": "fast"},
        "preprocessing": {"model": "prep", "draft_model": "draft"},
        "resilience": {"max_model_fallbacks": 1},
    })
    assert LocalAIServices._fallback_models(service, "prep") == []
    assert LocalAIServices._fallback_models(service, "draft") == ["prep"]
    service.config["resilience"]["model_fallback_enabled"] = False
    assert LocalAIServices._fallback_models(service, "heavy") == []


@pytest.mark.parametrize("invalid_value", ["false", "true", 0, 1, None, []])
def test_malformed_fallback_switch_does_not_dispatch_another_model(invalid_value):
    service = SimpleNamespace(config={
        "resilience": {
            "model_fallback_enabled": invalid_value,
            "model_fallbacks": {"heavy": ["backup"]},
        },
    })
    assert LocalAIServices._fallback_models(service, "heavy") == []


@pytest.mark.parametrize("value", ["false", 0, 1, None, []])
def test_config_rejects_non_boolean_fallback_switch(value):
    with pytest.raises(ConfigError, match="model_fallback_enabled must be a boolean"):
        validate_config({
            "local_ai_hub": {"config_schema_version": 1},
            "resilience": {"model_fallback_enabled": value},
        })


@pytest.mark.parametrize("value", ["false", 0, 1, None, []])
@pytest.mark.parametrize("section,key", [("ollama", "enabled"), ("llama_cpp", "fallback_to_ollama")])
def test_config_rejects_non_boolean_provider_route_switches(section, key, value):
    with pytest.raises(ConfigError, match=f"{section}.{key} must be a boolean"):
        validate_config({
            "local_ai_hub": {"config_schema_version": 1},
            section: {key: value},
        })


@pytest.mark.parametrize("value", [-1, 16, True, 1.5, "2", None])
def test_config_rejects_invalid_fallback_count(value):
    with pytest.raises(ConfigError, match="max_model_fallbacks must be an integer"):
        validate_config({
            "local_ai_hub": {"config_schema_version": 1},
            "resilience": {"max_model_fallbacks": value},
        })


@pytest.mark.parametrize("value", ["backup", {"heavy": "backup"}, {"heavy": [" bad"]}])
def test_config_rejects_malformed_fallback_mapping(value):
    with pytest.raises(ConfigError, match="model_fallbacks"):
        validate_config({
            "local_ai_hub": {"config_schema_version": 1},
            "resilience": {"model_fallbacks": value},
        })


def test_config_accepts_bounded_explicit_fallback_mapping():
    validate_config({
        "local_ai_hub": {"config_schema_version": 1},
        "resilience": {
            "model_fallback_enabled": True,
            "max_model_fallbacks": 0,
            "model_fallbacks": {"heavy": ["backup"]},
        },
    })


def test_preprocessing_draft_fallback_respects_retirement(monkeypatch):
    service = SimpleNamespace(config={"preprocessing": {"model": "retired", "draft_model": "draft"}})
    monkeypatch.setattr("local_ai_hub.model_retirement.is_retired_model_on_host", lambda model: model == "retired")
    assert LocalAIServices._fallback_models(service, "draft") == []
