from local_ai_hub.features import FeatureSet


def test_missing_green_evaluation_manifest_does_not_disable_configured_model_routes():
    features = FeatureSet({
        "features": {"tasks": True, "local_models": True, "repo": True},
        "ollama": {"enabled": True},
        "models": {"fast_code": "test-text-model"},
        "_assist_manifest": {
            "capabilities": {
                "semantic_analysis": {"state": "grey", "routes": []},
            },
            "tasks": {
                "summarize": {"state": "grey", "routes": []},
            },
        },
    })

    assert features.semantic_qualified_actions == ()
    assert features.repository_search_summary_qualified is False
    assert features.model_task_available("classify") is True
    assert features.operation_enabled("local_ai_task", "reason") is True
    assert features.operation_enabled("local_ai_repo", "review_diff") is True
