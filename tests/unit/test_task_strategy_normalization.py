from local_ai_hub.model_policy import ModelExecutionPolicy


def test_strategy_aliases_do_not_select_an_unconfigured_execution_tier():
    policy = ModelExecutionPolicy({"models": {"primary": "same-model"}})
    assert policy.resolve_task_strategy("same-model", task_strategy="heavy_code") == "smart"
    assert policy.resolve_task_strategy("same-model", task_strategy="fast_code") == "fast"
    assert policy.resolve_task_strategy("same-model", task_strategy="unknown", role="vision") == "vision"
    assert policy.resolve_task_strategy("same-model", task_strategy="unknown") == "generic"
