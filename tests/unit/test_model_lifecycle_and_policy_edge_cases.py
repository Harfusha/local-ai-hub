from __future__ import annotations

import threading
import pytest

from local_ai_hub.hardware import profile_overrides
from local_ai_hub.model_lifecycle import (
    acquire_locks,
    active_cuda_model_count,
    is_cuda_model_registered,
    load_model,
    release_model,
    uses_torch_cuda,
)
from local_ai_hub.model_policy import ExecutionProfile, ModelExecutionPolicy


class _DummyOwner:
    pass


def test_model_lifecycle_locks_cuda_detection_and_weakref_safety() -> None:
    lock_a = threading.Lock()
    lock_b = threading.Lock()

    for timeout in (float("nan"), float("inf"), -5.0, True):
        with pytest.raises(ValueError):
            with acquire_locks((lock_a, lock_b), timeout):
                pytest.fail("invalid timeout acquired locks")
    with acquire_locks((lock_a, lock_b, lock_a), 1.0) as ok:
        assert ok is True
    assert uses_torch_cuda("torch\x00", "CUDA:0\x00") is False
    assert uses_torch_cuda("sentence-transformers", "cuda") is True
    assert uses_torch_cuda(True, "cuda") is False  # type: ignore[arg-type]
    assert uses_torch_cuda("torch", False) is False  # type: ignore[arg-type]

    owner = _DummyOwner()
    assert is_cuda_model_registered(owner) is False
    model = load_model(owner, uses_cuda=True, factory=lambda: "loaded")
    assert model == "loaded"
    assert is_cuda_model_registered(owner) is True
    assert active_cuda_model_count() >= 1
    release_model(owner, used_cuda=True)
    assert is_cuda_model_registered(owner) is False

    # Non-weakrefable owner (dict) must not raise TypeError
    non_weak_owner = {"name": "dict-owner"}
    assert is_cuda_model_registered(non_weak_owner) is False
    with pytest.raises(TypeError):
        load_model(non_weak_owner, uses_cuda=True, factory=lambda: pytest.fail("untrackable owner loaded"))
    assert release_model(non_weak_owner, used_cuda=True) is False


def test_execution_profile_helpers_and_policy_nan_inf_bool_resilience() -> None:
    prof = ExecutionProfile(
        tier="  smart\x00 ",
        num_ctx=16384,
        max_ctx=32768,
        parallel_limit=2,
        think=True,
        prompt_budget_tokens=12000,
    )
    assert prof.tier == "smart"
    assert prof.is_smart_tier() is True
    assert prof.is_background_tier() is False
    assert prof.has_context_headroom() is True
    serialized = prof.to_dict()
    assert {key: serialized[key] for key in prof.cache_scope()} == prof.cache_scope()
    assert serialized["context_adjustment"]["changed"] is False
    assert serialized["context_adjustment"]["effective_num_ctx"] == prof.num_ctx

    policy = ModelExecutionPolicy(
        {
            "models": {
                "fast_code": "qwen2.5-coder:7b",
                "heavy_code": "qwen3.5:9b",
            },
            "model_execution": {
                "smart": {
                    "context_tokens": float("nan"),
                    "large_context_tokens": float("inf"),
                    "max_context_tokens": None,
                    "parallel": False,
                    "context_reserve_tokens": "bad",
                    "thinking_roles": "reasoning",
                }
            },
        }
    )

    p = policy.profile(
        "qwen3.5:9b",
        role="reasoning",
        requested_ctx=float("nan"),  # type: ignore[arg-type]
        input_tokens=float("nan"),  # type: ignore[arg-type]
        output_tokens=float("inf"),  # type: ignore[arg-type]
        vram_free_mb=True,  # type: ignore[arg-type]
    )
    assert p.tier == "smart"
    assert p.num_ctx >= 4096
    assert p.parallel_limit == 1
    assert p.think is True

    # vram_free_mb=True (boolean) must not be treated as 1 MB free VRAM
    clean_payload, applied_prof = policy.apply_payload(
        "qwen3.5:9b",
        {
            "options": {
                "num_ctx": float("nan"),
                "temperature": float("nan"),
            }
        },
        role="reasoning",
        vram_free_mb=True,  # type: ignore[arg-type]
        host_memory_free_mb=8192,
    )
    assert "keep_alive" not in clean_payload
    assert clean_payload["options"]["num_ctx"] == applied_prof.num_ctx
    assert "temperature" not in clean_payload["options"]


def test_unknown_vram_caps_large_smart_context() -> None:
    policy = ModelExecutionPolicy(
        {
            "models": {"heavy_code": "qwen3.5:9b"},
            "model_execution": {
                "smart": {
                    "context_tokens": 65536,
                    "large_context_tokens": 65536,
                    "max_context_tokens": 65536,
                    "context_reserve_tokens": 2048,
                    "parallel": 1,
                }
            },
        }
    )

    profile = policy.profile(
        "qwen3.5:9b",
        role="reasoning",
        requested_ctx=65536,
        input_tokens=1024,
        output_tokens=512,
        vram_free_mb=None,
    )

    assert profile.num_ctx <= 16384


def test_unknown_runtime_model_context_cannot_expand_opencode_to_128k() -> None:
    policy = ModelExecutionPolicy(
        {
            "models": {"opencode": "gemma4:12b-128k"},
            "model_execution": {
                "opencode": {
                    "context_tokens": 65536,
                    "large_context_tokens": 131072,
                    "max_context_tokens": 131072,
                    "context_reserve_tokens": 4096,
                    "parallel": 1,
                }
            },
        }
    )

    profile = policy.profile(
        "gemma4:12b-128k",
        role="opencode",
        input_tokens=60000,
        output_tokens=1024,
        vram_free_mb=14000,
    )

    assert profile.num_ctx <= 65536


def test_configured_runtime_context_does_not_bypass_unverified_kv_capacity() -> None:
    policy = ModelExecutionPolicy(
        {
            "models": {"opencode": "gemma4:12b-128k"},
            "model_execution": {
                "opencode": {
                    "context_tokens": 65536,
                    "large_context_tokens": 131072,
                    "max_context_tokens": 131072,
                    "context_reserve_tokens": 4096,
                    "parallel": 1,
                }
            },
            "llama_cpp": {
                "mode": "on",
                "models": {"gemma4:12b-128k": {"context_length": 131072}},
            },
        }
    )

    profile = policy.profile(
        "gemma4:12b-128k",
        role="opencode",
        input_tokens=60000,
        output_tokens=1024,
        vram_free_mb=14000,
    )

    assert profile.num_ctx <= 65536


def test_execution_policy_respects_configured_llama_runtime_context() -> None:
    policy = ModelExecutionPolicy(
        {
            "models": {"background_code": "qwen2.5-coder:1.5b"},
            "model_execution": {
                "background": {
                    "context_tokens": 8192,
                    "large_context_tokens": 16384,
                    "max_context_tokens": 16384,
                    "background_context_tokens": 8192,
                    "max_prompt_tokens": 12000,
                    "context_reserve_tokens": 2048,
                }
            },
            "llama_cpp": {
                "mode": "on",
                "models": {"qwen2.5-coder:1.5b": {"context_length": 4096}},
            },
        }
    )

    profile = policy.profile(
        "qwen2.5-coder:1.5b", role="background", output_tokens=512, background=True
    )
    payload, applied = policy.apply_payload(
        "qwen2.5-coder:1.5b", {}, role="background", output_tokens=512, background=True
    )

    assert profile.num_ctx == 4096
    assert profile.max_ctx == 4096
    assert profile.prompt_budget_tokens + 512 + 2048 <= 4096
    assert payload["options"]["num_ctx"] == applied.num_ctx == 4096


def test_execution_policy_ignores_llama_context_when_runtime_is_off() -> None:
    policy = ModelExecutionPolicy(
        {
            "models": {"background_code": "qwen2.5-coder:1.5b"},
            "model_execution": {"background": {"context_tokens": 8192}},
            "llama_cpp": {
                "mode": "off",
                "models": {"qwen2.5-coder:1.5b": {"context_length": 4096}},
            },
        }
    )

    assert policy.profile("qwen2.5-coder:1.5b", role="background", background=True).num_ctx == 8192


def test_project_medium_profile_remaps_default_general_model() -> None:
    balanced_models = profile_overrides("balanced")["models"]
    medium_models = profile_overrides("medium")["models"]
    policy = ModelExecutionPolicy(
        {"models": balanced_models, "_hardware": {"profile": "balanced"}}
    )

    model, payload = policy.apply_project_settings(
        balanced_models["general"],
        {"model": balanced_models["general"]},
        settings={"model_profile": "medium"},
        role="general",
    )

    assert model == medium_models["general"]
    assert payload["model"] == medium_models["general"]


@pytest.mark.parametrize(
    ("configured_model", "selected_model"),
    (
        ("operator-configured:latest", "operator-configured:latest"),
        (None, "operator-selected:latest"),
    ),
)
def test_project_profile_preserves_explicit_model_overrides(
    configured_model: str | None, selected_model: str
) -> None:
    models = dict(profile_overrides("balanced")["models"])
    if configured_model is not None:
        models["general"] = configured_model
    policy = ModelExecutionPolicy(
        {"models": models, "_hardware": {"profile": "balanced"}}
    )

    model, payload = policy.apply_project_settings(
        selected_model,
        {"model": selected_model},
        settings={"model_profile": "medium"},
        role="general",
    )

    assert model == selected_model
    assert payload["model"] == selected_model


def test_small_model_size_parser_rejects_multidigit_parameter_counts() -> None:
    is_small = ModelExecutionPolicy._is_small_model

    for model in ("model:0.5b", "model:1b", "model:1.5b", "model:2b", "model:3b"):
        assert is_small(model), model

    for model in ("model:13b", "model:23b", "model:33b", "model:130b"):
        assert not is_small(model), model


def test_multidigit_model_size_uses_large_model_vram_admission() -> None:
    policy = ModelExecutionPolicy(
        {
            "model_execution": {
                "smart": {
                    "context_tokens": 65536,
                    "large_context_tokens": 65536,
                    "max_context_tokens": 65536,
                    "context_reserve_tokens": 2048,
                    "parallel": 1,
                }
            }
        }
    )

    small = policy.profile("model:3b", role="reasoning", vram_free_mb=6144)
    large = policy.profile("model:13b", role="reasoning", vram_free_mb=6144)

    assert small.num_ctx == 32768
    assert large.num_ctx == 8192

    small_payload, _ = policy.apply_payload("model:3b", {}, vram_free_mb=6144, host_memory_free_mb=8192)
    large_payload, _ = policy.apply_payload("model:13b", {}, vram_free_mb=6144, host_memory_free_mb=8192)
    assert "keep_alive" not in small_payload
    assert "keep_alive" not in large_payload


def test_model_mapping_does_not_override_task_strategy() -> None:
    policy = ModelExecutionPolicy(
        {
            "models": {"fast_code": "fast-model", "general": "fast-model"},
            "model_execution": {
                "fast": {"context_tokens": 8192, "large_context_tokens": 8192, "max_context_tokens": 8192},
                "generic": {"context_tokens": 16384, "large_context_tokens": 16384, "max_context_tokens": 16384},
            },
        }
    )

    assert policy.profile("fast-model").num_ctx == 16384
    assert policy.profile("fast-model", task_strategy="fast").num_ctx == 8192
    assert policy.profile("fast-model", task_strategy="generic").num_ctx == 16384
