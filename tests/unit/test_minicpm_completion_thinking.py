import pytest

from local_ai_hub.model_policy import ModelExecutionPolicy


MODEL = "minicpm5:15b-a2.5b-q4-k-m"


def _policy():
    return ModelExecutionPolicy({
        "models": {"fast_code": MODEL},
        "model_execution": {"fast": {"thinking": True}, "smart": {"thinking": True}},
    })


def test_minicpm_completion_disables_thinking_by_default():
    policy = _policy()
    profile = policy.profile(MODEL, role="complete_code", output_tokens=64)
    payload, _ = policy.apply_payload(
        MODEL, {"prompt": "complete", "options": {"num_predict": 64}},
        role="complete_code", output_tokens=64,
    )
    assert profile.think is False
    assert payload["think"] is False


def test_minicpm_explicit_thinking_and_other_roles_are_preserved():
    policy = _policy()
    payload, _ = policy.apply_payload(
        MODEL, {"prompt": "complete", "think": True, "options": {"num_predict": 64}},
        role="complete_code", output_tokens=64,
    )
    ordinary, _ = policy.apply_payload(
        MODEL, {"prompt": "explain", "options": {"num_predict": 64}},
        role="reasoning", output_tokens=1024,
    )
    assert payload["think"] is True
    assert ordinary["think"] is True


@pytest.mark.parametrize("role", ["complete_code", "classify"])
def test_explicit_effort_is_preserved_for_bounded_roles(role):
    profile = _policy().profile(MODEL, role=role, output_tokens=64, requested_reasoning_effort="high")
    assert profile.think is True
