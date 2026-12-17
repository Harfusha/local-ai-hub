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
