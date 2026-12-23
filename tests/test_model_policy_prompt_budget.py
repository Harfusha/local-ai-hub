from local_ai_hub.model_policy import ModelExecutionPolicy
import pytest


def test_small_feasible_prompt_budget_is_reported_without_inflating_context():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 4096, "large_context_tokens": 4096,
        "max_context_tokens": 4096, "context_reserve_tokens": 2048,
    }}})
    profile = policy.profile("fixture", role="fast", input_tokens=100, output_tokens=1500)
    assert profile.num_ctx == 4096
    assert profile.prompt_budget_tokens == 548
    with pytest.raises(ValueError, match="context cannot fit"):
        policy.profile("fixture", role="fast", input_tokens=100, output_tokens=2048)


def test_configured_prompt_cap_is_respected():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 4096, "large_context_tokens": 4096,
        "max_context_tokens": 4096, "max_prompt_tokens": 200,
    }}})
    assert policy.profile("fixture", role="fast").prompt_budget_tokens == 200


def test_context_adjustment_reports_resource_reason_without_changing_cache_scope():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768,
    }}})

    profile = policy.profile("larger-model", role="fast", vram_free_mb=1024)
    observed = profile.to_dict()["context_adjustment"]

    assert profile.num_ctx == 8192
    assert observed == {
        "pre_resource_num_ctx": 32768,
        "effective_num_ctx": 8192,
        "changed": True,
        "reasons": ["vram_headroom"],
        "vram_free_mb": 1024,
        "context_budget_factor": 1.0,
    }
    assert "context_adjustment" not in profile.cache_scope()


def test_context_adjustment_distinguishes_unknown_vram_and_budget_factor():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768,
    }}})

    unknown = policy.profile("larger-model", role="fast").to_dict()["context_adjustment"]
    battery_limited = policy.profile(
        "larger-model", role="fast", vram_free_mb=16384, context_budget_factor=0.5,
    ).to_dict()["context_adjustment"]

    assert unknown["reasons"] == ["vram_telemetry_unknown"] and unknown["vram_free_mb"] is None
    assert unknown["effective_num_ctx"] == 16384
    assert battery_limited["reasons"] == ["context_budget_factor"]
    assert battery_limited["effective_num_ctx"] == 16384


def test_cpu_route_ignores_unknown_or_zero_gpu_headroom():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768,
    }}})

    profile = policy.profile(
        "cpu-fixture", role="fast", vram_free_mb=0, resource_device="cpu",
        input_tokens=20000, output_tokens=1024,
    )
    adjustment = profile.to_dict()["context_adjustment"]

    assert profile.num_ctx == 32768
    assert profile.prompt_budget_tokens >= 20000
    assert adjustment["reasons"] == []
    assert adjustment["vram_free_mb"] is None
