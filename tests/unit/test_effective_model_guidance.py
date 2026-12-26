from local_ai_hub.generator import _model_capability_guidance


def test_guidance_reports_effective_primary_and_distinct_modalities():
    text = _model_capability_guidance({"models": {
        "primary": "current", "fast_code": "retired", "reasoning": "old-reasoner",
        "vision": "vision-model", "background_code": "background-model",
    }})
    assert text.count("`current`") == 1
    assert "fast_code" in text and "reasoning" in text
    assert "`retired`" not in text and "`old-reasoner`" not in text
    assert "`vision-model`" in text and "`background-model`" in text
    assert "Task strategy is independent of model identity" in text
