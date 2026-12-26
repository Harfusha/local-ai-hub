from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.prompt_contracts import build_prompt


def test_configured_vision_specialist_has_visual_scope():
    model = "qwen3.5:9b-nvfp4-vision"
    summary = ModelExecutionPolicy({"models": {"vision": model}}).summary()["models"]
    assert len(summary) == 1
    assert summary[0]["capability_tier"] == "vision"
    prompt = build_prompt(operation="vision", model=model, task="Inspect the supplied screenshot.")
    assert "visual_review" in prompt.capability.can
    assert "apply_changes" in prompt.capability.cannot
    assert "source_only_reasoning" in prompt.capability.cannot
