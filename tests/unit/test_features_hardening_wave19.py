import pytest
from local_ai_hub.features import FeatureSet, rollout_feature_enabled


def test_rollout_feature_enabled_hardening():
    assert not rollout_feature_enabled(True, "enriched_search")
    assert not rollout_feature_enabled(None, "enriched_search")
    assert not rollout_feature_enabled({"features": {"enriched_search": True}}, True)
    assert not rollout_feature_enabled({"features": {"enriched_search": True}}, 123)
    assert not rollout_feature_enabled({"features": {"enriched_search": 1}}, "enriched_search")
    assert rollout_feature_enabled({"features": {"enriched_search": True}}, "enriched_search")


def test_featureset_profiles_and_models_hardening():
    # The canonical TOML shape is a profile table; list expansion is not supported.
    cfg_profiles = {
        "ollama_subagents": {
            "profiles": {"agent-a": {}, "agent-b": {}, "qwen-drafter": {"enabled": False}}
        }
    }
    fs_profiles = FeatureSet(cfg_profiles)
    # Configured advisory profiles join enabled built-ins; explicit false opts out.
    assert fs_profiles.subagent_profiles == ("qwen-explorer", "qwen-critic", "agent-a", "agent-b")

    fs_list = FeatureSet({"ollama_subagents": {"profiles": ["agent-a", "agent-b"]}})
    assert fs_list.subagent_profiles == ("qwen-explorer", "qwen-drafter", "qwen-critic")

    # profiles as boolean or invalid type should fall back cleanly
    cfg_bool = {
        "ollama_subagents": {
            "profiles": True
        }
    }
    fs_bool = FeatureSet(cfg_bool)
    assert "qwen-explorer" in fs_bool.subagent_profiles

    # Explicit None in models should not produce literal string "None"
    cfg_none_models = {
        "models": {
            "fast_code": None,
            "heavy_code": None,
            "reasoning": None,
            "background_code": None,
            "embedding": None,
            "reranker": None,
        }
    }
    fs_models = FeatureSet(cfg_none_models)
    assert fs_models.fast_model != "None"
    assert fs_models.smart_model != "None"
    assert fs_models.reasoning_model != "None"
    assert fs_models.background_model != "None"
    assert fs_models.embedding_model != "None"
    assert fs_models.reranker_model != "None"

    fs_malformed_model = FeatureSet({"models": {"fast_code": 123}})
    # An explicit invalid selection must not silently select another model.
    assert fs_malformed_model.fast_model == ""
    assert FeatureSet({}).fast_model == ""

    fs_malformed_profile = FeatureSet({"ollama_subagents": {"profiles": {1: {}}}})
    assert "1" not in fs_malformed_profile.subagent_profiles


@pytest.mark.parametrize("value", ["false", 0, None, []])
def test_preprocessing_feature_gate_requires_boolean_true(value):
    # Malformed direct config must not turn an explicit opt-out into indexing.
    assert FeatureSet({"features": {"preprocessing": value}}).preprocessing is False
    assert FeatureSet({"preprocessing": {"enabled": value}}).preprocessing is False
    assert FeatureSet({}).preprocessing is True


@pytest.mark.parametrize("value", ["false", 1, None, []])
def test_primary_tool_flags_require_boolean_true(value):
    names = ("status", "repo", "coord", "artifacts", "rag")
    features = FeatureSet({"features": dict.fromkeys(names, value)})
    assert all(getattr(features, name) is False for name in names)
    assert not FeatureSet({"artifacts": {"enabled": value}}).artifacts


@pytest.mark.parametrize("value", ["false", 1, None, []])
def test_model_flags_require_boolean_true(value):
    features = FeatureSet({"features": {"local_models": value}, "transcription": {"enabled": value}})
    assert not features.task_tools_enabled
    assert not features.embedding_retrieval_enabled
    assert not features.transcription_enabled
    assert not FeatureSet({"features": {"reranker": value}}).reranking_enabled
