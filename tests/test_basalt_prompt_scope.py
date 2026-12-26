from local_ai_hub.basalt_distribution import STQ3_REFERENCE
from local_ai_hub.prompt_contracts import build_prompt, capability_for


def test_pinned_basalt_prompt_scope_does_not_imply_runtime_admission():
    model = STQ3_REFERENCE["logical_model"]
    capability = capability_for(model)
    assert capability.model == model and capability.tier == "heavy"
    assert "cross_file_reasoning" in capability.can
    assert "apply_changes" in capability.cannot
    prompt = build_prompt(operation="review", model=model, task="Review the supplied change.")
    assert prompt.capability == capability
    assert capability_for(model.replace("stq3", "stq4")).tier == "unknown"
