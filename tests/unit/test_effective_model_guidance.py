from local_ai_hub.generator import _model_capability_guidance


def test_guidance_reports_effective_primary_and_distinct_modalities():
    text = _model_capability_guidance({"models": {
        "primary": "current", "fast_code": "retired", "reasoning": "old-reasoner",
        "vision": "vision-model", "background_code": "background-model",
        "draft_code": "draft-model", "context_relevance_model": "background-model",
    }})
    assert "fast_code" in text and "reasoning" in text
    assert "`retired`" in text and "`old-reasoner`" in text
    assert "`draft-model`" in text and "context_relevance_model" in text
    assert "`vision-model`" in text and "`background-model`" in text
    assert "Task strategy is independent of model identity" in text
