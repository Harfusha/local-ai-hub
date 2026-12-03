from __future__ import annotations

from pathlib import Path
import pytest

from local_ai_hub.config import (
    ConfigError,
    deep_merge,
    get_feature,
    get_table,
    load_config,
    runtime_override_path,
    validate_config,
)
from local_ai_hub.hardware import choose_profile, profile_overrides
from local_ai_hub.autotune import RuntimeTuner
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import (
    CAPABILITY_REGISTRY,
    capability_profile_available,
    operation_tool_input_schema,
)
from local_ai_hub.model_capability_matrix import (
    CODE_GENERATION_ACTIONS,
    SEMANTIC_TOOL_ACTIONS,
)


def test_deep_merge_non_dict_base() -> None:
    # Non-dict base should gracefully initialize to empty dict
    res = deep_merge(None, {"key": "value"})  # type: ignore[arg-type]
    assert res == {"key": "value"}
    res2 = deep_merge(123, {"a": 1})  # type: ignore[arg-type]
    assert res2 == {"a": 1}


def test_problem_reviewer_config_accepts_unique_raw_ed25519_keys_and_rejects_invalid_keys() -> None:
    import base64

    key = base64.b64encode(bytes(range(32))).decode("ascii")
    validate_config({"local_ai_hub": {"config_schema_version": 1}, "agent_state": {"problem_reviewers": {"reviewer-1": key}}})
    with pytest.raises(ConfigError, match="unique"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "agent_state": {"problem_reviewers": {
            "reviewer-1": key, "reviewer-2": key,
        }}})
    with pytest.raises(ConfigError, match="base64"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "agent_state": {"problem_reviewers": {"reviewer-1": "not-base64"}}})

def test_validate_config_non_dict_and_features() -> None:
    # Non-dict data root must raise ConfigError
    with pytest.raises(ConfigError, match="configuration root must be a TOML table"):
        validate_config(None)  # type: ignore[arg-type]

    # Non-dict features section must raise ConfigError
    with pytest.raises(ConfigError, match=r"\[features\] must be a TOML table"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "features": "not_a_table"})


def test_config_null_byte_handling() -> None:
    # Embedded null byte in path should raise ConfigError
    with pytest.raises(ConfigError, match="invalid configuration path: embedded null byte"):
        load_config("bad\0path.toml")

    with pytest.raises(ConfigError, match="invalid configuration path: embedded null byte"):
        runtime_override_path("bad\0path.toml")

    # Embedded null byte in allowed_roots
    with pytest.raises(ConfigError, match="security.allowed_roots"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "security": {"allowed_roots": ["C:\\valid\\root", "bad\0path"]}})


def test_config_get_table_and_get_feature_helpers() -> None:
    # get_table helper returns dict or empty dict
    assert get_table({"models": {"fast": "3b"}}, "models") == {"fast": "3b"}
    assert get_table({"models": None}, "models") == {}
    assert get_table({"models": "string"}, "models") == {}
    assert get_table(None, "models") == {}

    # get_feature helper returns boolean or default
    assert get_feature({"features": {"rag": False}}, "rag") is False
    assert get_feature({"features": {"rag": True}}, "rag") is True
    assert get_feature({"features": None}, "rag", default=True) is True
    assert get_feature({"features": {"rag": "not_bool"}}, "rag", default=True) is True
    assert get_feature(None, "rag", default=False) is False


def test_hardware_profile_overrides_null_handling() -> None:
    # profile_overrides with None ram or gpus should not crash with AttributeError
    res = profile_overrides("integrated", {"ram": None, "gpus": None})
    assert isinstance(res, dict)

    # choose_profile with malformed elements and negative ram
    profile = choose_profile([None, "not_a_dict", {"vram_mb": "invalid"}], -5.0)  # type: ignore[list-item]
    assert profile in {"cpu", "low", "balanced", "high", "max", "integrated"}


def test_high_and_max_keep_capability_parity_and_distinct_capacity_budgets() -> None:
    def available_capabilities(profile: str) -> dict[str, tuple[tuple[str, str], ...]]:
        return {
            name: tuple(definition["operations"])
            for name, definition in CAPABILITY_REGISTRY.items()
            if capability_profile_available(profile, definition["minimum_profile"])
        }

    high_capabilities = available_capabilities("high")
    max_capabilities = available_capabilities("max")
    assert high_capabilities == max_capabilities

    high_features = profile_overrides("high")["features"]
    max_features = profile_overrides("max")["features"]
    feature_gates = {definition["feature_gate"] for definition in CAPABILITY_REGISTRY.values()
                     if definition.get("feature_gate")}
    assert {gate: high_features.get(gate) for gate in feature_gates} == {
        gate: max_features.get(gate) for gate in feature_gates
    }

    high = profile_overrides("high")
    maximum = profile_overrides("max")
    assert high["preprocessing"]["exclusive"] == {
        "max_projects": 12, "cpu_workers": 32, "model_parallel": 12,
    }
    assert maximum["preprocessing"]["exclusive"] == {
        "max_projects": 16, "cpu_workers": 48, "model_parallel": 16,
    }
    assert high["background_gpu"] == {"parallel": 8, "file_batch_size": 8, "module_batch_size": 6}
    assert maximum["background_gpu"] == {"parallel": 12, "file_batch_size": 12, "module_batch_size": 8}
    assert high["cpu_retrieval"] == {"embedding_batch_size": 20, "reranker_batch_size": 6}
    assert maximum["cpu_retrieval"] == {"embedding_batch_size": 32, "reranker_batch_size": 8}


def test_high_and_max_expose_same_advanced_action_enums_with_same_qualification_fixture() -> None:
    def qualified_feature_set(profile: str) -> FeatureSet:
        overrides = profile_overrides(profile)
        models = overrides["models"]
        features = {
            **overrides["features"],
            "repo": True,
            "tasks": True,
            "local_models": True,
            "rag": True,
            "work_orchestrator": True,
            "bounded_local_work": True,
            "local_automation": True,
        }
        semantic_routes = [
            {"action": kind}
            for actions in SEMANTIC_TOOL_ACTIONS.values()
            for kind in actions.values()
        ]
        manifest = {
            "tasks": {
                "classify": {"state": "green", "routes": [{"model": "fixture-model"}]},
                "extract": {"state": "green", "routes": [{"model": "fixture-model"}]},
                "summarize": {"state": "green", "routes": [{"model": "fixture-model"}]},
            },
            "capabilities": {
                "semantic_analysis": {"state": "green", "routes": semantic_routes},
                "code_generation": {"state": "green", "routes": [
                    {"action": action} for action in CODE_GENERATION_ACTIONS
                ]},
                "vision": {"state": "green", "routes": [{"model": models["vision"]}]},
            },
        }
        # This synthetic projection fixture exercises enum filtering only; it is
        # not qualification evidence for any installed model or host.
        return FeatureSet.from_config({
            "hardware": {"profile": profile},
            "_hardware": {"profile": profile},
            "features": features,
            "models": models,
            "commands": {"enabled": True},
            "coord": {"enabled": True},
            "work_orchestrator": {"enabled": True},
            "_assist_manifest": manifest,
        })

    tools = ("local_ai_task", "local_ai_repo", "local_ai_work")
    exposed = {}
    for profile in ("high", "max"):
        features = qualified_feature_set(profile)
        exposed[profile] = {
            tool: tuple(operation_tool_input_schema(tool, features)["properties"]["action"]["enum"])
            for tool in tools
        }

    assert exposed["high"] == exposed["max"]
    assert {"assist", "delegate", "explore", "reason", "review", "second_opinion", "vision",
            "complete_code", "scaffold", "speculative_draft", "automation"} <= set(exposed["high"]["local_ai_task"])
    assert {"delegate", "solve", "generate_tests"} <= set(
        exposed["high"]["local_ai_repo"]
    )
    assert {"submit", "continue"} <= set(exposed["high"]["local_ai_work"])


def test_autotune_bool_guard_and_null_bytes(tmp_path: Path) -> None:
    # Malformed state_dir with null byte
    with pytest.raises(ValueError):
        RuntimeTuner({"server": {"state_dir": "bad\0dir"}})
    tuner = RuntimeTuner({"server": {"state_dir": str(tmp_path)}})
    assert tuner.enabled is True

    # Observe with boolean in numeric fields
    tuner.observe("test-model", {"eval_count": True, "load_duration_ns": False}, 100.0)
    profile = tuner.get_model_profile("test-model")
    assert profile is None
    tuner.observe("test-model", {"eval_count": 0, "eval_duration_ns": 0}, 100.0)
    assert tuner.get_model_profile("test-model")["tps"] == 0.0
